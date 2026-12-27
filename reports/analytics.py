from datetime import date, timedelta
from typing import Literal, TypedDict

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, QuerySet
from django.db.models.functions import TruncDate
from django.utils import timezone

from .constants import STATES
from .models import Report

TREND_WINDOW_DAYS = 30
LEGACY_STATE_CODES = {"TS": "TG"}


class ReportCount(TypedDict):
    key: str
    label: str
    count: int


class DailyReportCount(TypedDict):
    day: date
    count: int


class ServiceMetrics(TypedDict):
    total: int
    by_category: list[ReportCount]
    by_status: list[ReportCount]
    by_state: list[ReportCount]
    avg_resolution_hours: float | None
    trend: list[DailyReportCount]
    trend_peak: int


def _group_report_counts(
    reports: QuerySet[Report], field: Literal["category", "status"], labels: dict[str, str]
) -> list[ReportCount]:
    counts = reports.values(field).annotate(count=Count("id")).order_by("-count", field)
    return [
        {"key": row[field], "label": labels.get(row[field], row[field]), "count": row["count"]}
        for row in counts
    ]


def service_metrics(reports: QuerySet[Report], *, include_states: bool) -> ServiceMetrics:
    by_category = _group_report_counts(reports, "category", dict(Report.CATEGORIES))
    by_status = _group_report_counts(reports, "status", dict(Report.STATUS))
    by_state: list[ReportCount] = []
    if include_states:
        state_labels = dict(STATES)
        state_counts = {}
        for row in reports.values("state").annotate(count=Count("id")).order_by():
            state = LEGACY_STATE_CODES.get(row["state"], row["state"])
            state_counts[state] = state_counts.get(state, 0) + row["count"]
        by_state = [
            {"key": state, "label": state_labels.get(state, state or "Not recorded"), "count": count}
            for state, count in state_counts.items()
        ]
        by_state.sort(key=lambda row: (-row["count"], row["label"]))
    total = sum(row["count"] for row in by_category)
    resolved_reports = reports.filter(status__in=("resolved", "confirmed"), resolved_at__isnull=False)
    average_resolution = resolved_reports.annotate(
        duration=ExpressionWrapper(F("resolved_at") - F("created_at"), output_field=DurationField())
    ).aggregate(avg=Avg("duration"))["avg"]
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=TREND_WINDOW_DAYS - 1)
    daily_counts = dict(
        reports.filter(created_at__gte=since, created_at__lt=today + timedelta(days=1))
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
        .values_list("day", "count")
    )
    trend: list[DailyReportCount] = []
    if daily_counts:
        for offset in range(TREND_WINDOW_DAYS):
            day = (since + timedelta(days=offset)).date()
            trend.append({"day": day, "count": daily_counts.get(day, 0)})
    return {
        "total": total,
        "by_category": by_category,
        "by_status": by_status,
        "by_state": by_state,
        "avg_resolution_hours": (
            round(average_resolution / timedelta(hours=1), 1) if average_resolution is not None else None
        ),
        "trend": trend,
        "trend_peak": max(daily_counts.values(), default=0),
    }
