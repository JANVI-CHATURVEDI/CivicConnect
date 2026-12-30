"""Public-safe report data and Civic Pulse metrics.

Rules:
* reporter identity, contact details, private notes and exact coordinates never leave this module;
* flagged/spam reports are excluded entirely;
* coordinates are rounded to three decimal places (roughly a city block) before release;
* all measures are counts over the filtered report set and are labelled as operational,
  not as proof of service quality.
"""

from datetime import timedelta
from statistics import median

from django.conf import settings
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from .constants import STATES
from .models import Report

PUBLIC_PERIODS = {
    "30d": ("Last 30 days", 30),
    "90d": ("Last 90 days", 90),
    "365d": ("Last 12 months", 365),
    "all": ("All time", None),
}


def public_reports():
    """Return the public-safe report queryset: no flagged or spam rows."""
    return Report.objects.filter(routing_issue="").exclude(needs_review=True).exclude(flag_reason="spam")


def period_start(period):
    """Return the cutoff datetime for a public period key, or None for all time."""
    if period not in PUBLIC_PERIODS or PUBLIC_PERIODS[period][1] is None:
        return None
    return timezone.now() - timedelta(days=PUBLIC_PERIODS[period][1])


def apply_public_filters(qs, state="", category="", status="", period="90d"):
    """Apply validated period, state, category and status filters to a public queryset."""
    since = period_start(period)
    if since:
        qs = qs.filter(created_at__gte=since)
    if state:
        qs = qs.filter(state=state)
    if category:
        qs = qs.filter(category=category)
    if status:
        qs = qs.filter(status=status)
    return qs


def summary_metrics(qs):
    """Return public-safe summary metrics for the given queryset.

    Includes total, resolved share, verified share, safety resolved within SLA,
    open/overdue counts, and median/avg resolution hours.
    """
    total = qs.count()
    resolved = qs.filter(status__in=("resolved", "confirmed")).count()
    now = timezone.now()
    open_qs = qs.exclude(status__in=("resolved", "confirmed"))
    open_count = open_qs.count()
    overdue = open_qs.filter(sla_due__lt=now).count()

    resolution_seconds = []
    for created, resolved_at in qs.filter(
        status__in=("resolved", "confirmed"), resolved_at__isnull=False
    ).values_list("created_at", "resolved_at")[:5000]:
        resolution_seconds.append(max(0, (resolved_at - created).total_seconds()))

    avg_hours = None
    if resolution_seconds:
        avg_hours = round(sum(resolution_seconds) / len(resolution_seconds) / 3600, 1)
    median_hours = round(median(resolution_seconds) / 3600, 1) if resolution_seconds else None

    from .resolution_verify import latest_verdict_subquery

    verified = (
        qs.filter(status__in=("resolved", "confirmed"))
        .alias(_latest_verdict=latest_verdict_subquery())
        .filter(_latest_verdict="verified")
        .count()
    )
    safety_resolved_within_sla = qs.filter(
        safety_critical=True,
        status__in=("resolved", "confirmed"),
        resolved_at__isnull=False,
        sla_due__isnull=False,
        resolved_at__lte=F("sla_due"),
    ).count()
    return {
        "total": total,
        "resolved": resolved,
        "resolved_share": round(100 * resolved / total) if total else None,
        "verified": verified,
        "verified_share": round(100 * verified / resolved) if resolved else None,
        "safety_resolved_within_sla": safety_resolved_within_sla,
        "open": open_count,
        "overdue": overdue,
        "overdue_share": round(100 * overdue / open_count) if open_count else None,
        "median_resolution_hours": median_hours,
        "avg_resolution_hours": avg_hours,
        "sample": total,
    }


def clean_public_filters(get, default_period="90d"):
    """Validate transparency filters once for the page and JSON endpoints."""
    filters = {
        "state": get.get("state", ""),
        "category": get.get("category", ""),
        "status": get.get("status", ""),
        "period": get.get("period", default_period),
    }
    if filters["state"] not in dict(STATES):
        filters["state"] = ""
    if filters["category"] not in dict(Report.CATEGORIES):
        filters["category"] = ""
    if filters["status"] not in dict(Report.STATUS):
        filters["status"] = ""
    if filters["period"] not in PUBLIC_PERIODS:
        filters["period"] = default_period
    return filters


def trend_series(qs, period="90d"):
    """Trend buckets aligned to the selected period.

    Short windows use daily (30d) or weekly (90d) buckets; year/all views use
    monthly buckets so the x-axis always matches the filter. Bucket boundaries
    use the current timezone to match TruncDate/TruncMonth on stored timestamps.
    """
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "30d":
        start = today - timedelta(days=29)
        rows = (
            qs.filter(created_at__gte=start)
            .annotate(bucket=TruncDate("created_at"))
            .values("bucket")
            .annotate(count=Count("id"))
            .order_by("bucket")
        )
        counts = {row["bucket"]: row["count"] for row in rows if row["bucket"]}
        out = []
        for offset in range(30):
            day = (start + timedelta(days=offset)).date()
            out.append(
                {
                    "label": day.strftime("%d %b"),
                    "key": day.isoformat(),
                    "count": counts.get(day, 0),
                }
            )
    elif period == "90d":
        start = today - timedelta(days=89)
        start_day = start.date()
        rows = (
            qs.filter(created_at__gte=start)
            .annotate(bucket=TruncDate("created_at"))
            .values("bucket")
            .annotate(count=Count("id"))
            .order_by("bucket")
        )
        counts = {}
        for row in rows:
            if not row["bucket"]:
                continue
            week_index = min(12, (row["bucket"] - start_day).days // 7)
            counts[week_index] = counts.get(week_index, 0) + row["count"]
        out = []
        for week_index in range(13):
            day = start_day + timedelta(days=7 * week_index)
            out.append(
                {
                    "label": day.strftime("%d %b"),
                    "key": f"week-{week_index}",
                    "count": counts.get(week_index, 0),
                }
            )
    else:
        months = 12
        month_start = today.replace(day=1)
        month_index = (month_start.month - 1) - (months - 1)
        start = month_start.replace(
            year=month_start.year + month_index // 12,
            month=month_index % 12 + 1,
        )
        rows = (
            qs.filter(created_at__gte=start)
            .annotate(month=TruncMonth("created_at"))
            .values("month")
            .annotate(count=Count("id"))
            .order_by("month")
        )
        counts = {row["month"].strftime("%Y-%m"): row["count"] for row in rows if row["month"]}
        out = []
        cursor = start
        for _ in range(months):
            key = cursor.strftime("%Y-%m")
            out.append({"label": cursor.strftime("%b"), "key": key, "count": counts.get(key, 0)})
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    peak = max((row["count"] for row in out), default=0)
    for row in out:
        row["share"] = round(100 * row["count"] / peak) if peak else 0
    return out


def category_breakdown(qs):
    """Return category breakdown counts and shares for the given queryset."""
    rows = qs.values("category").annotate(count=Count("id")).order_by("-count")
    labels = dict(Report.CATEGORIES)
    total = sum(row["count"] for row in rows)
    return [
        {
            "key": row["category"],
            "label": labels.get(row["category"], row["category"]),
            "count": row["count"],
            "share": round(100 * row["count"] / total) if total else 0,
        }
        for row in rows
    ]


def status_breakdown(qs):
    """Return status breakdown counts and shares for the given queryset."""
    rows = qs.values("status").annotate(count=Count("id")).order_by("status")
    labels = dict(Report.STATUS)
    total = sum(row["count"] for row in rows)
    return [
        {
            "key": row["status"],
            "label": labels.get(row["status"], row["status"]),
            "count": row["count"],
            "share": round(100 * row["count"] / total) if total else 0,
        }
        for row in rows
    ]


def _public_report_summary(report):
    """Return the public-safe summary fields shared by list surfaces."""
    return {
        "id": report.id,
        "title": report.public_title[:120],
        "category": report.category,
        "category_label": report.get_category_display(),
        "status": report.status,
        "status_label": report.get_status_display(),
        "state": report.get_state_display(),
        "created": report.created_at.strftime("%d %b %Y"),
    }


PUBLIC_REPORT_SUMMARY_FIELDS = ("id", "title", "category", "status", "state", "created_at")


def public_report_rows(qs, limit=12):
    reports = qs.only(*PUBLIC_REPORT_SUMMARY_FIELDS).order_by("-created_at", "-pk")
    return [_public_report_summary(report) for report in reports[:limit]]


PUBLIC_REPORT_SORTS = {
    "newest": ("Newest", ("-created_at", "-pk")),
    "oldest": ("Oldest", ("created_at", "pk")),
    "updated": ("Recently updated", ("-updated_at", "-pk")),
}
PUBLIC_REPORT_PAGE_SIZE = 12
PUBLIC_SEARCH_LIMIT = 120
CIVIC_PULSE_REPORT_LIMIT = 5


def public_filter_labels(filters):
    choices = {
        "state": dict(STATES),
        "category": dict(Report.CATEGORIES),
        "status": dict(Report.STATUS),
        "period": {key: label for key, (label, _) in PUBLIC_PERIODS.items()},
    }
    return [choices[field][value] for field, value in filters.items() if value]


def search_public_reports(qs, search):
    label_choices = (
        ("state", STATES),
        ("category", Report.CATEGORIES),
        ("status", Report.STATUS),
    )
    for word in search.split()[:10]:
        matches = Q(title__icontains=word)
        for field, choices in label_choices:
            matching_codes = [code for code, label in choices if word.casefold() in label.casefold()]
            if matching_codes:
                matches |= Q(**{f"{field}__in": matching_codes})
        qs = qs.filter(matches)
    return qs


def _public_reports_with_photos(reports, sort):
    ordering = PUBLIC_REPORT_SORTS[sort][1]
    return reports.only(
        *PUBLIC_REPORT_SUMMARY_FIELDS,
        "public_image",
        "public_image_status",
        "photo_check_status",
        "updated_at",
    ).order_by(*ordering)


def _public_report_cards(reports):
    return [
        {
            **_public_report_summary(report),
            "image": _approved_photo_url(report),
            "created_at": report.created_at,
            "updated_at": report.updated_at,
        }
        for report in reports
    ]


def latest_public_reports(reports):
    return _public_report_cards(_public_reports_with_photos(reports, "newest")[:CIVIC_PULSE_REPORT_LIMIT])


def public_report_page(qs, page_number, sort="newest"):
    paginator = Paginator(_public_reports_with_photos(qs, sort), PUBLIC_REPORT_PAGE_SIZE)
    page = paginator.get_page(page_number)
    page.object_list = _public_report_cards(page.object_list)
    return page


def map_points(qs, limit=1500):
    """Coarse, reporter-free points for the public map."""
    reports = (
        qs.filter(latitude__isnull=False, longitude__isnull=False)
        .only("id", "title", "category", "status", "state", "latitude", "longitude", "created_at")
        .order_by("-created_at", "-pk")[:limit]
    )
    points = []
    for report in reports:
        summary = _public_report_summary(report)
        summary.update(
            {
                "lat": round(float(report.latitude), 3),
                "lng": round(float(report.longitude), 3),
            }
        )
        points.append(summary)
    return points


def _approved_photo_url(report):
    if (
        report.public_image
        and report.public_image_status == "ready"
        and report.photo_check_status not in ("pending", "rejected")
    ):
        return report.public_image.url
    return ""


def public_report_preview(report):
    """Only fields that are safe to show on an anonymous page.

    Photo policy: public previews expose only the derived blurred image when
    it is ready. Originals and old thumbnails are never returned.
    """
    return {
        "id": report.id,
        "title": report.public_title,
        "category": report.category,
        "category_label": report.get_category_display(),
        "status": report.status,
        "status_label": report.get_status_display(),
        "state": report.get_state_display() if report.state else "",
        "created": report.created_at.strftime("%d %b %Y"),
        "updated": report.updated_at.strftime("%d %b %Y"),
        "has_resolution": bool(report.resolved_at),
        "image": _approved_photo_url(report),
    }


def grouped_issue_count(state="", category="", period="90d"):
    """Count only confirmed open issue groups in the public filter scope.

    Public surfaces get a number, never cluster titles, member reports or
    locations, so this returns an integer only.
    """
    from .ai.flags import feature_enabled
    from .models import IssueCluster

    if not feature_enabled("CLUSTERING"):
        return 0
    qs = IssueCluster.objects.filter(
        confirmed_by__isnull=False,
        status="open",
    )
    since = period_start(period)
    if since:
        qs = qs.filter(created_at__gte=since)
    if state:
        qs = qs.filter(state=state)
    if category:
        qs = qs.filter(category=category)
    return qs.count()


def public_dashboard_metrics(qs, *, state, category, status, period):
    cache_key = f"civic-pulse:metrics:v2:{state}:{category}:{status}:{period}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    summary = summary_metrics(qs)
    resolved_scope = apply_public_filters(public_reports(), state=state, category=category, period="all")
    now = timezone.now()
    summary["resolved_last_30_days"] = resolved_scope.filter(
        status__in=("resolved", "confirmed"), resolved_at__gte=now - timedelta(days=30), resolved_at__lte=now
    ).count()
    summary["grouped_issues"] = grouped_issue_count(state=state, category=category, period=period)
    payload = {
        "summary": summary,
        "trend": trend_series(qs, period),
        "categories": category_breakdown(qs),
        "statuses": status_breakdown(qs),
    }
    cache.set(cache_key, payload, getattr(settings, "CACHE_TIMEOUT", 300))
    return payload


def public_dashboard_payload(state="", category="", status="", period="90d"):
    filters = {"state": state, "category": category, "status": status, "period": period}
    qs = apply_public_filters(public_reports(), **filters)
    return {
        **public_dashboard_metrics(qs, **filters),
        "points": map_points(qs),
        "latest_reports": public_report_rows(qs),
        "filters": filters,
    }
