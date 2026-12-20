"""Report lifecycle rules.

Kept in one module so the web UI, bulk actions, and API cannot drift apart.
The transition table describes *states*, while ``allowed_transitions`` layers
the actor's role on top of it.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .constants import SLA_HOURS

STAFF_ROLES = {"officer", "admin", "superadmin"}

# Staff transitions. Citizens only confirm or reopen their own resolved report.
STAFF_TRANSITIONS = {
    "reported": {"acknowledged", "assigned", "progress", "resolved"},
    "acknowledged": {"assigned", "progress", "resolved"},
    "assigned": {"acknowledged", "progress", "resolved"},
    "progress": {"resolved"},
    "resolved": {"progress", "confirmed"},
    "confirmed": {"progress"},
    "reopened": {"acknowledged", "assigned", "progress", "resolved"},
}

CITIZEN_TRANSITIONS = {
    "resolved": {"confirmed", "reopened"},
    "confirmed": {"reopened"},
}


class InvalidTransition(ValueError):
    """Raised when a requested status change is not allowed for this actor."""


def sla_due_for(priority, base=None):
    """Return the SLA due datetime for a given priority, relative to *base*."""
    base = base or timezone.now()
    return base + timedelta(hours=SLA_HOURS.get(priority, 120))


def allowed_transitions(report, user, profile):
    """Return the set of status transitions allowed for *user* with *profile* on *report*."""
    if not user or not user.is_authenticated:
        return set()
    if report.citizen_id == user.id:
        return set(CITIZEN_TRANSITIONS.get(report.status, set()))
    if profile.role in STAFF_ROLES:
        if profile.role == "admin" and (not report.state or report.state != profile.state):
            return set()
        if profile.role == "officer" and report.assigned_to_id != user.id:
            return set()
        return set(STAFF_TRANSITIONS.get(report.status, set()))
    return set()


def transition_report(report, new_status, actor, profile, note=""):
    """Apply a validated transition and write its audit event atomically.

    The report row is locked for the whole check-and-write so two concurrent
    staff actions cannot both pass validation against the same old status.
    """
    from .models import Report, StatusEvent

    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        allowed = allowed_transitions(locked, actor, profile)
        if new_status not in allowed:
            raise InvalidTransition(
                f"Cannot change report #{locked.id} from {locked.get_status_display()} "
                f"to {new_status.replace('_', ' ')}."
            )

        old_status = locked.status
        locked.status = new_status
        if new_status == "resolved":
            # Keep the first resolution timestamp if a resolution was reopened
            # and later resolved again only when it was cleared by the reopen.
            locked.resolved_at = locked.resolved_at or timezone.now()
        elif new_status != "confirmed":
            locked.resolved_at = None
        if new_status in ("reopened", "reported"):
            locked.sla_due = sla_due_for(locked.priority)
        locked.save(update_fields=["status", "resolved_at", "sla_due", "updated_at"])
        StatusEvent.objects.create(
            report=locked,
            old_status=old_status,
            new_status=new_status,
            actor=actor,
            note=(note or "")[:255],
        )
        if new_status == "resolved":
            # Re-check the row after the surrounding transaction commits so a
            # resolution photo uploaded in the same request is included.
            from .resolution_verify import schedule_resolution_check

            report_pk = locked.pk
            transaction.on_commit(lambda: schedule_resolution_check(report_pk))
    # Keep the caller's in-memory instance in sync with the locked row.
    for field in ("status", "resolved_at", "sla_due", "updated_at"):
        setattr(report, field, getattr(locked, field))
    return report
