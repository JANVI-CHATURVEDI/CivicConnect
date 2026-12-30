from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from reports import notifications
from reports.models import Profile, Report

STALE_HOURS = 48


class Command(BaseCommand):
    help = (
        "Emails a digest of high-priority reports still 'Reported' after "
        f"{STALE_HOURS} hours to the relevant state admin(s) and all "
        "superadmins. Intended to be run on a schedule (cron / Windows "
        "Task Scheduler) since this project has no background job runner."
    )

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=STALE_HOURS)
        stale = Report.objects.filter(
            priority__in=("high", "critical"), status__in=("reported", "acknowledged"), created_at__lt=cutoff
        )
        breached = Report.objects.filter(sla_due__lt=timezone.now()).exclude(
            status__in=("resolved", "confirmed")
        )
        unassigned = breached.filter(assigned_to__isnull=True)
        pending = unassigned.filter(
            Q(unassigned_escalated_sla__isnull=True) | ~Q(unassigned_escalated_sla=F("sla_due"))
        )
        escalated_unassigned = 0
        for pk in pending.values_list("pk", flat=True).iterator():
            with transaction.atomic():
                report = pending.select_for_update().filter(pk=pk).first()
                if report and notifications.notify_unassigned_overdue(report):
                    report.unassigned_escalated_sla = report.sla_due
                    report.save(update_fields=["unassigned_escalated_sla"])
                    escalated_unassigned += 1
        if escalated_unassigned:
            self.stdout.write(f"Escalated {escalated_unassigned} overdue unassigned report(s).")
        targets = (stale | breached).exclude(pk__in=unassigned.values("pk")).distinct()

        if not targets.exists():
            if not escalated_unassigned:
                self.stdout.write("No escalations to send.")
            return

        superadmin_emails = list(
            Profile.objects.filter(role="superadmin", user__is_active=True)
            .exclude(user__email="")
            .values_list("user__email", flat=True)
        )

        by_state = {}
        for report in targets:
            by_state.setdefault(report.state, []).append(report)

        for state, reports in by_state.items():
            admin_emails = list(
                Profile.objects.filter(role="admin", state=state, user__is_active=True)
                .exclude(user__email="")
                .values_list("user__email", flat=True)
            )
            recipients = sorted(set(admin_emails) | set(superadmin_emails))
            if not recipients:
                continue

            lines = [f"#{r.id} {r.title} — reported {r.created_at:%d %b %Y %H:%M}" for r in reports]
            send_mail(
                subject=f"[CivicConnect] {len(reports)} escalated report(s) need attention",
                message="\n".join(lines),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=recipients,
                fail_silently=True,
            )
            self.stdout.write(f"Sent digest for '{state or 'unspecified state'}' to {recipients}")
