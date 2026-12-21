"""Deterministic route ordering for field officers' assigned open reports.

Pure Python and no external APIs: the only map artifact is a plain Google
Maps directions URL built from the stop coordinates (no key, no tracking).
"""

from urllib.parse import urlencode

from .ai.duplicates import haversine_distance_m

GOOGLE_MAPS_DIRECTIONS_URL = "https://www.google.com/maps/dir/"


def _coords(report):
    try:
        lat = float(report.latitude)
        lng = float(report.longitude)
    except (AttributeError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def _sla_timestamp(report):
    try:
        if report.sla_due is None:
            return float("inf")
        return float(report.sla_due.timestamp())
    except (AttributeError, TypeError, ValueError, OSError):
        return float("inf")


def _priority_sort_key(report):
    return (
        0 if report.is_overdue else 1,
        0 if report.priority == "critical" else 1,
        _sla_timestamp(report),
        -int(report.priority_score or 0),
        report.pk or 0,
    )


def _base_sort_key(report):
    created = getattr(report, "created_at", None)
    return (
        _sla_timestamp(report),
        -int(report.priority_score or 0),
        -(created.timestamp() if created else 0.0),
        report.pk or 0,
    )


def _is_priority(report):
    return bool(report.is_overdue or report.priority == "critical")


def _nearest_order(reports, start_point):
    remaining = list(reports)
    ordered = []
    current = start_point
    while remaining:
        best_index = None
        best_distance = None
        for index, report in enumerate(remaining):
            point = _coords(report)
            if point is None:
                continue
            distance = (
                haversine_distance_m(current[0], current[1], point[0], point[1])
                if current is not None
                else 0.0
            )
            key = (distance, report.pk or 0)
            if best_distance is None or key < best_distance:
                best_distance = key
                best_index = index
                best_point = point
        if best_index is None:
            break
        chosen = remaining.pop(best_index)
        ordered.append(chosen)
        current = best_point
    return ordered


def _coord_text(point):
    return f"{point[0]:.6f},{point[1]:.6f}"


def maps_directions_url(ordered, start_point=None):
    """Build a keyless Google Maps directions URL for an ordered list of stops."""
    points = [_coords(report) for report in ordered]
    points = [point for point in points if point is not None]
    if not points:
        return ""
    params = {"api": "1", "travelmode": "driving"}
    if start_point is not None:
        params["origin"] = _coord_text(start_point)
        params["destination"] = _coord_text(points[-1])
        if len(points) > 1:
            params["waypoints"] = "|".join(_coord_text(point) for point in points[:-1])
    else:
        params["origin"] = _coord_text(points[0])
        params["destination"] = _coord_text(points[-1])
        if len(points) > 2:
            params["waypoints"] = "|".join(_coord_text(point) for point in points[1:-1])
    return f"{GOOGLE_MAPS_DIRECTIONS_URL}?{urlencode(params)}"


def build_route(reports, start_lat=None, start_lng=None):
    """Return ordered stops with distances and a Google Maps directions link."""
    reports = [report for report in reports if _coords(report) is not None]
    if not reports:
        return {
            "route": [],
            "total_distance_m": 0.0,
            "maps_url": "",
            "start": None,
        }

    has_start = start_lat is not None and start_lng is not None
    start_point = (float(start_lat), float(start_lng)) if has_start else None

    priority = sorted(
        [report for report in reports if _is_priority(report)],
        key=_priority_sort_key,
    )
    rest = sorted(
        [report for report in reports if not _is_priority(report)],
        key=_base_sort_key,
    )

    if start_point is None:
        first = priority[0] if priority else rest[0]
        start_point = _coords(first)

    ordered = list(priority)
    if rest:
        rest_start = _coords(priority[-1]) if priority else start_point
        ordered.extend(_nearest_order(rest, rest_start))

    stops = []
    total_distance = 0.0
    previous = start_point if has_start else None
    for index, report in enumerate(ordered):
        point = _coords(report)
        if point is None:
            continue
        if previous is None:
            distance = 0.0
        else:
            distance = haversine_distance_m(previous[0], previous[1], point[0], point[1])
        total_distance += distance
        stops.append(
            {
                "order": index + 1,
                "id": report.pk,
                "title": (report.title or "")[:160],
                "category": report.category,
                "category_display": report.get_category_display(),
                "priority": report.priority,
                "priority_display": report.get_priority_display(),
                "status": report.status,
                "status_display": report.get_status_display(),
                "is_overdue": bool(report.is_overdue),
                "is_critical": report.priority == "critical",
                "latitude": round(point[0], 7),
                "longitude": round(point[1], 7),
                "sla_due": report.sla_due.isoformat() if report.sla_due else None,
                "distance_m": round(distance, 1),
            }
        )
        previous = point

    route_start = {
        "lat": round(float(start_point[0]), 7),
        "lng": round(float(start_point[1]), 7),
    }
    return {
        "route": stops,
        "total_distance_m": round(total_distance, 1),
        "maps_url": maps_directions_url(ordered, start_point if has_start else None),
        "start": route_start,
    }
