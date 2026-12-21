"""Central permission helpers — the server-side source of truth for role scope."""

from django.db.models import Q

from .roles import get_profile


def can_view_report(user, report):
    """Return True when the user owns the report or has staff scope access."""
    if not user.is_authenticated:
        return False
    if report.citizen_id == user.id:
        return True
    profile = get_profile(user)
    if profile.role == "superadmin":
        return True
    if profile.role == "admin":
        return bool(report.state) and report.state == profile.state
    if profile.role == "officer":
        if report.assigned_to_id == user.id:
            return True
        if not report.state or report.state != profile.state:
            return False
        return not profile.department or report.department == profile.department
    return False


def can_comment(user, report):
    """Only viewers of a report may comment on it."""
    return can_view_report(user, report)


def can_vote(user, report):
    """Any signed-in user may upvote a report."""
    return user.is_authenticated


def can_change_status(user, report):
    """Return True for staff allowed to move this report through the lifecycle."""
    if not user.is_authenticated:
        return False
    profile = get_profile(user)
    if profile.role == "superadmin":
        return True
    if profile.role == "admin":
        return bool(report.state) and report.state == profile.state
    if profile.role == "officer":
        return report.assigned_to_id == user.id
    return False


def can_assign(user, report):
    """Return True for superadmins and in-state admins who may assign officers."""
    if not user.is_authenticated:
        return False
    profile = get_profile(user)
    if profile.role == "superadmin":
        return True
    if profile.role == "admin":
        return bool(report.state) and report.state == profile.state
    return False


def is_eligible_officer(report, officer):
    """Assignment requires the same state, plus department when both exist."""
    from .roles import get_profile as profile_for

    if officer is None:
        return False
    profile = profile_for(officer)
    if profile.role != "officer":
        return False
    if not report.state or profile.state != report.state:
        return False
    if report.department and profile.department:
        return report.department == profile.department
    return True


def can_manage_assignments(user, report):
    """Alias for can_assign kept for existing callers."""
    return can_assign(user, report)


def can_view_ai_job(user, job):
    """Job owners see their jobs; staff see jobs inside their report scope."""
    if not user.is_authenticated:
        return False
    if job.user_id == user.id:
        return True
    profile = get_profile(user)
    if profile.role not in ("admin", "officer", "superadmin"):
        return False
    if job.report_id:
        return can_view_report(user, job.report)
    if profile.role in ("admin", "superadmin"):
        return True
    owner_profile = get_profile(job.user)
    return bool(profile.state and owner_profile.state == profile.state)


def staff_scope(profile):
    """Base queryset for every staff surface: dashboard, maps, CSV, analytics."""
    from .models import Report

    qs = Report.objects.all()
    if profile.role == "admin":
        qs = qs.filter(state=profile.state)
    elif profile.role == "officer":
        # Assigned work stays visible even if the routing changed later.
        if profile.department:
            qs = qs.filter(
                Q(state=profile.state, department=profile.department)
                | Q(assigned_to__profile__user=profile.user)
            )
        else:
            qs = qs.filter(
                Q(state=profile.state) | Q(assigned_to__profile__user=profile.user)
            )
    return qs


def is_staff_role(user):
    """Return True if the user has a staff role (admin, officer, or superadmin)."""
    if not user.is_authenticated:
        return False
    return get_profile(user).role in ("admin", "officer", "superadmin")


def can_handle_safety(user, report):
    """Staff in scope may acknowledge or downgrade a safety-critical report."""
    if not is_staff_role(user):
        return False
    return can_view_report(user, report)


def cluster_scope(profile):
    """Issue groups visible to staff, derived from the same report scope."""
    from .models import IssueCluster

    qs = IssueCluster.objects.all()
    if profile.role == "superadmin":
        return qs
    if profile.role not in ("admin", "officer"):
        return IssueCluster.objects.none()
    scope = staff_scope(profile)
    if profile.role == "admin":
        return qs.filter(state=profile.state)
    return qs.filter(
        Q(primary_report__in=scope)
        | Q(reports__in=scope)
        | Q(suggestions__report__in=scope, suggestions__status="pending")
    ).distinct()


def can_view_cluster(user, cluster):
    """Return True if the user has staff scope access to the given cluster."""
    if not is_staff_role(user):
        return False
    if cluster is None:
        return False
    return cluster_scope(get_profile(user)).filter(pk=cluster.pk).exists()


def can_manage_cluster(user, cluster):
    """Accepting, rejecting or editing a group requires staff scope access."""
    return can_view_cluster(user, cluster)
