"""Plain-statistics SLA predictions from resolved public report history.

No machine-learning libraries are used. Percentiles come from PostgreSQL
``percentile_cont`` where available and from the same linear-interpolation
definition in Python on SQLite.
"""

# PostgreSQL identifiers below come only from the fixed GROUPS whitelist; values are parameterised.
# ruff: noqa: S608

import logging
from datetime import date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal

from django.core.cache import cache
from django.db import connection
from django.db.models import Q
from django.utils import timezone

from . import public
from .models import Report

log = logging.getLogger(__name__)

HISTORY_DAYS = 365
MIN_GROUP_SAMPLE = 20
MIN_COMPARABLE = 10
GROUP_CACHE_SECONDS = 3600
ETA_FLOOR_HOURS = 4.0
RISK_NOTIFY_THRESHOLD = 70.0

GROUPS = (
    ("state_category_priority", ("state", "category", "priority")),
    ("state_category", ("state", "category")),
    ("category_priority", ("category", "priority")),
    ("category", ("category",)),
    ("all", ()),
)
GROUP_FIELDS = dict(GROUPS)

HOTSPOT_YEARS = 3
HOTSPOT_MIN_REPORTS = 5
HOTSPOT_TOP_CELLS = 20
HOTSPOT_KEYWORDS = ("drain", "waterlog", "flood", "sewer", "storm water")


def history_queryset(now=None):
    """Resolved public history used by both estimates and breach risk."""
    now = now or timezone.now()
    return (
        Report.objects.filter(
            status__in=("resolved", "confirmed"),
            resolved_at__isnull=False,
            created_at__gte=now - timedelta(days=HISTORY_DAYS),
        )
        .exclude(needs_review=True)
        .exclude(flag_reason="spam")
    )


def percentile_cont(sorted_values, fraction):
    """Linear-interpolation percentile matching PostgreSQL percentile_cont."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * weight


def _hours_between(created_at, resolved_at):
    return max(0.0, (resolved_at - created_at).total_seconds() / 3600.0)


def _stats_from_durations(durations):
    ordered = sorted(durations)
    sample = len(ordered)
    if not sample:
        return {"sample_size": 0, "p50_hours": None, "p80_hours": None}
    return {
        "sample_size": sample,
        "p50_hours": round(percentile_cont(ordered, 0.5), 1),
        "p80_hours": round(percentile_cont(ordered, 0.8), 1),
    }


def _confidence(sample_size):
    return round(min(1.0, sample_size / 100.0), 2)


def _cache_key(level, values):
    return "prediction:v1:group:" + level + ":" + "|".join(str(value) for value in values)


def _cache_stats(level, values, stats):
    cache.set(_cache_key(level, values), stats, GROUP_CACHE_SECONDS)


def _report_values(report, fields):
    return tuple(str(getattr(report, field, "") or "") for field in fields)


def _sqlite_group_stats(fields, values):
    qs = history_queryset()
    if fields:
        qs = qs.filter(**dict(zip(fields, values, strict=True)))
    durations = [
        _hours_between(created_at, resolved_at)
        for created_at, resolved_at in qs.values_list("created_at", "resolved_at")
    ]
    return _stats_from_durations(durations)


def _pg_group_stats(fields, values):
    since = timezone.now() - timedelta(days=HISTORY_DAYS)
    clauses = []
    params = [since]
    for field, value in zip(fields, values, strict=True):
        clauses.append(f"AND {field} = %s")
        params.append(value)
    where_extra = " ".join(clauses)
    sql = (
        f"""
        SELECT
            COALESCE(
                percentile_cont(0.5) WITHIN GROUP (
                    ORDER BY GREATEST(EXTRACT(EPOCH FROM (resolved_at - created_at)), 0)::double precision
                ),
                0
            ) / 3600.0,
            COALESCE(
                percentile_cont(0.8) WITHIN GROUP (
                    ORDER BY GREATEST(EXTRACT(EPOCH FROM (resolved_at - created_at)), 0)::double precision
                ),
                0
            ) / 3600.0,
            COUNT(*)
        FROM reports_report
        WHERE status IN ('resolved', 'confirmed')
          AND resolved_at IS NOT NULL
          AND created_at >= %s
          AND needs_review = false
          AND COALESCE(flag_reason, '') <> 'spam'
          {where_extra}
        """
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
    sample = int(row[2] or 0)
    if not sample:
        return {"sample_size": 0, "p50_hours": None, "p80_hours": None}
    return {
        "sample_size": sample,
        "p50_hours": round(float(row[0]), 1),
        "p80_hours": round(float(row[1]), 1),
    }


def _group_stats(level, fields, values):
    key = _cache_key(level, values)
    cached = cache.get(key)
    if cached is not None:
        return cached
    if connection.vendor == "postgresql":
        stats = _pg_group_stats(fields, values)
    else:
        stats = _sqlite_group_stats(fields, values)
    _cache_stats(level, values, stats)
    return stats


def _pg_grouped_stats(level):
    """One grouped percentile_cont query for a whole history group table."""
    fields = GROUP_FIELDS[level]
    since = timezone.now() - timedelta(days=HISTORY_DAYS)
    selected = ", ".join(fields)
    prefix = f"{selected}, " if fields else ""
    group_by = f"GROUP BY {selected}" if fields else ""
    sql = (
        f"""
        SELECT {prefix}
            COALESCE(
                percentile_cont(0.5) WITHIN GROUP (
                    ORDER BY GREATEST(EXTRACT(EPOCH FROM (resolved_at - created_at)), 0)::double precision
                ),
                0
            ) / 3600.0,
            COALESCE(
                percentile_cont(0.8) WITHIN GROUP (
                    ORDER BY GREATEST(EXTRACT(EPOCH FROM (resolved_at - created_at)), 0)::double precision
                ),
                0
            ) / 3600.0,
            COUNT(*)
        FROM reports_report
        WHERE status IN ('resolved', 'confirmed')
          AND resolved_at IS NOT NULL
          AND created_at >= %s
          AND needs_review = false
          AND COALESCE(flag_reason, '') <> 'spam'
        {group_by}
        """
    )
    stats = {}
    with connection.cursor() as cursor:
        cursor.execute(sql, [since])
        for row in cursor.fetchall():
            width = len(fields)
            values = tuple(str(value or "") for value in row[:width])
            sample = int(row[width + 2] or 0)
            if not sample:
                continue
            stats[values] = {
                "sample_size": sample,
                "p50_hours": round(float(row[width]), 1),
                "p80_hours": round(float(row[width + 1]), 1),
            }
    return stats


def _duration_maps(rows):
    """Build sorted duration lists for every group from one history query."""
    durations = {level: {} for level, _fields in GROUPS}
    for state, category, priority, created_at, resolved_at in rows:
        hours = _hours_between(created_at, resolved_at)
        values = {
            "state": str(state or ""),
            "category": str(category or ""),
            "priority": str(priority or ""),
        }
        for level, fields in GROUPS:
            key = tuple(values[field] for field in fields)
            durations[level].setdefault(key, []).append(hours)
    for level, _fields in GROUPS:
        for ordered in durations[level].values():
            ordered.sort()
    return durations


class PredictionTables:
    """History group tables computed once per request (or command run)."""

    def __init__(self, stats_by_level, durations_by_level):
        self.stats_by_level = stats_by_level
        self.durations_by_level = durations_by_level

    @classmethod
    def load(cls):
        rows = list(
            history_queryset().values_list(
                "state", "category", "priority", "created_at", "resolved_at"
            )
        )
        durations = _duration_maps(rows)
        if connection.vendor == "postgresql":
            stats = {level: _pg_grouped_stats(level) for level, _fields in GROUPS}
        else:
            stats = {
                level: {
                    key: _stats_from_durations(ordered)
                    for key, ordered in level_durations.items()
                }
                for level, level_durations in durations.items()
            }
        for level, _fields in GROUPS:
            for key, group_stats in stats[level].items():
                _cache_stats(level, key, group_stats)
        return cls(stats, durations)

    def estimate(self, report):
        for level, fields in GROUPS:
            key = _report_values(report, fields)
            stats = self.stats_by_level.get(level, {}).get(key)
            if stats and stats["sample_size"] >= MIN_GROUP_SAMPLE:
                return {
                    "p50_hours": stats["p50_hours"],
                    "p80_hours": stats["p80_hours"],
                    "sample_size": stats["sample_size"],
                    "level": level,
                    "confidence": _confidence(stats["sample_size"]),
                }
        return None

    def all_durations(self):
        return self.durations_by_level.get("all", {}).get((), [])


def estimate(report):
    """Return the most specific history percentile with at least 20 samples."""
    for level, fields in GROUPS:
        values = _report_values(report, fields)
        stats = _group_stats(level, fields, values)
        if stats["sample_size"] >= MIN_GROUP_SAMPLE:
            return {
                "p50_hours": stats["p50_hours"],
                "p80_hours": stats["p80_hours"],
                "sample_size": stats["sample_size"],
                "level": level,
                "confidence": _confidence(stats["sample_size"]),
            }
    return None


def _history_durations():
    return sorted(
        _hours_between(created_at, resolved_at)
        for created_at, resolved_at in history_queryset().values_list("created_at", "resolved_at")
    )


def eta(report, tables=None, now=None):
    """Remaining time range for an open report, clamped to at least 4 hours."""
    if report.status in ("resolved", "confirmed") or not report.created_at:
        return None
    now = now or timezone.now()
    prediction = tables.estimate(report) if tables is not None else estimate(report)
    if not prediction:
        return None
    elapsed = max(0.0, (now - report.created_at).total_seconds() / 3600.0)
    remaining_p50 = max(prediction["p50_hours"] - elapsed, ETA_FLOOR_HOURS)
    remaining_p80 = max(prediction["p80_hours"] - elapsed, ETA_FLOOR_HOURS)
    if remaining_p80 < remaining_p50:
        remaining_p80 = remaining_p50
    return {
        "p50_hours": round(remaining_p50, 1),
        "p80_hours": round(remaining_p80, 1),
        "sample_size": prediction["sample_size"],
        "level": prediction["level"],
        "confidence": prediction["confidence"],
    }


def _risk_label(percent):
    if percent < 30:
        return "Low"
    if percent <= 60:
        return "Medium"
    return "High"


def breach_risk(report, tables=None, now=None):
    """Share of full-history durations that run past this report's SLA target.

    Only historical cases still open at the report's current elapsed time are
    comparable; closed-before-now cases are excluded from the denominator.
    """
    if report.status in ("resolved", "confirmed"):
        return None
    now = now or timezone.now()
    if report.sla_due and now > report.sla_due:
        return {
            "percent": 100.0,
            "label": "Breached",
            "sample_size": 0,
            "history_size": 0,
            "breached": True,
        }
    if not report.sla_due or not report.created_at:
        return None
    sla_hours = (report.sla_due - report.created_at).total_seconds() / 3600.0
    if sla_hours <= 0:
        return None
    elapsed = max(0.0, (now - report.created_at).total_seconds() / 3600.0)

    durations = tables.all_durations() if tables is not None else _history_durations()
    comparable = [duration for duration in durations if duration > elapsed]
    if len(comparable) < MIN_COMPARABLE:
        return None
    breaches = sum(1 for duration in comparable if duration > sla_hours)
    raw_percent = 100.0 * breaches / len(comparable)
    return {
        "percent": round(raw_percent, 1),
        "label": _risk_label(raw_percent),
        "sample_size": len(comparable),
        "history_size": len(durations),
        "breached": False,
    }


def is_high_risk(risk):
    """Return True when a breach-risk score crosses the high-risk threshold."""
    return bool(risk and risk["label"] in ("High", "Breached"))


def format_days(hours):
    """Format a fractional day estimate as a short human-readable string."""
    days = round(float(hours) / 24.0, 1)
    if days == int(days):
        return str(int(days))
    return f"{days:.1f}"


def eta_days(report, tables=None, now=None):
    """Render-ready ETA range in days."""
    prediction = eta(report, tables=tables, now=now)
    if not prediction:
        return None
    return {
        **prediction,
        "days_low": format_days(prediction["p50_hours"]),
        "days_high": format_days(prediction["p80_hours"]),
    }


def _grid_cell(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)


def hotspot_cells(now=None):
    """Top historical drainage/waterlogging cells by month over 3 years."""
    now = now or timezone.now()
    local_now = timezone.localtime(now) if timezone.is_aware(now) else now
    month_start_date = date(local_now.year, local_now.month, 1)
    tz = timezone.get_current_timezone()
    current_month_start = timezone.make_aware(
        datetime.combine(month_start_date, time.min), tz
    )
    cutoff = now - timedelta(days=365 * HOTSPOT_YEARS)

    qs = public.public_reports().filter(
        latitude__isnull=False,
        longitude__isnull=False,
        created_at__gte=cutoff,
        created_at__lt=current_month_start,
    )
    condition = Q(category="water")
    for keyword in HOTSPOT_KEYWORDS:
        condition |= Q(title__icontains=keyword) | Q(description__icontains=keyword)

    counts = {}
    for latitude, longitude, created_at in qs.filter(condition).values_list(
        "latitude", "longitude", "created_at"
    ):
        local_created = timezone.localtime(created_at) if timezone.is_aware(created_at) else created_at
        month = date(local_created.year, local_created.month, 1)
        key = (month, _grid_cell(latitude), _grid_cell(longitude))
        counts[key] = counts.get(key, 0) + 1

    rows = [
        {"month": month, "cell_lat": lat, "cell_lng": lng, "count": count}
        for (month, lat, lng), count in counts.items()
        if count >= HOTSPOT_MIN_REPORTS
    ]
    rows.sort(
        key=lambda row: (-row["count"], row["month"], row["cell_lat"], row["cell_lng"])
    )
    return rows[:HOTSPOT_TOP_CELLS]
