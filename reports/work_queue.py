from datetime import datetime, timedelta

from django.db.models import Q, QuerySet
from django.http import QueryDict
from django.utils import timezone

from . import resolution_verify
from .constants import STATES
from .models import Profile, Report
from .permissions import staff_scope

ESCALATION_HOURS = 48


def filter_reports(reports: QuerySet[Report], filters: QueryDict) -> QuerySet[Report]:
    category = filters.get("category")
    status = filters.get("status")
    priority = filters.get("priority")
    query = (filters.get("q") or "").strip()[:100]
    state = filters.get("state")
    if category in dict(Report.CATEGORIES):
        reports = reports.filter(category=category)
    if status in dict(Report.STATUS):
        reports = reports.filter(status=status)
    if priority in dict(Report.PRIORITY):
        reports = reports.filter(priority=priority)
    if query:
        reports = reports.filter(
            Q(title__icontains=query) | Q(description__icontains=query) | Q(address__icontains=query)
        )
    if state in dict(STATES):
        reports = reports.filter(state=state)
    if filters.get("verification") == "unverified":
        reports = (
            reports.filter(status__in=("resolved", "confirmed"))
            .alias(_latest_verdict=resolution_verify.latest_verdict_subquery())
            .filter(_latest_verdict="suspicious")
        )
    if filters.get("safety") == "critical":
        reports = reports.filter(safety_critical=True)
    return reports


def attention_conditions(now: datetime) -> dict[str, Q]:
    return {
        "overdue": Q(sla_due__lt=now) & ~Q(status__in=("resolved", "confirmed")),
        "review": Q(needs_review=True) | Q(photo_check_status="pending"),
        "routing": ~Q(routing_issue=""),
        "unassigned": Q(assigned_to__isnull=True) & ~Q(status__in=("resolved", "confirmed")),
        "escalated": Q(
            priority__in=("high", "critical"),
            status__in=("reported", "acknowledged"),
            created_at__lt=now - timedelta(hours=ESCALATION_HOURS),
        ),
    }


def filtered_staff_reports(profile: Profile, filters: QueryDict) -> QuerySet[Report]:
    reports = filter_reports(staff_scope(profile), filters)
    attention = attention_conditions(timezone.now()).get(filters.get("attention"))
    return reports.filter(attention) if attention is not None else reports
