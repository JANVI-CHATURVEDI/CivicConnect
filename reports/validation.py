"""Shared validation for report location coordinates.

Every report submission path (web form, REST API, Telegram) must provide a
real, user-supplied or photo-EXIF location. Coordinates are never invented or
defaulted here.
"""

import math
from decimal import Decimal, InvalidOperation


class LocationRequired(ValueError):
    """Raised when a report has no valid latitude/longitude pair."""


class StateRequired(ValueError):
    """Raised when a report has no valid Indian state."""


def parse_coordinates(latitude, longitude):
    """Return ``(lat, lon)`` as finite floats or raise :class:`LocationRequired`."""
    if latitude is None or longitude is None:
        raise LocationRequired("A valid location (latitude and longitude) is required.")
    if isinstance(latitude, str) and not latitude.strip():
        raise LocationRequired("A valid location (latitude and longitude) is required.")
    if isinstance(longitude, str) and not longitude.strip():
        raise LocationRequired("A valid location (latitude and longitude) is required.")
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise LocationRequired("Location coordinates are invalid.") from exc
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise LocationRequired("Location coordinates are invalid.")
    if not (-90 <= lat <= 90):
        raise LocationRequired("Latitude is out of range.")
    if not (-180 <= lon <= 180):
        raise LocationRequired("Longitude is out of range.")
    return lat, lon


def coordinates_decimal(latitude, longitude):
    """Return validated coordinates rounded for storage as Decimals."""
    lat, lon = parse_coordinates(latitude, longitude)
    return Decimal(str(round(lat, 7))), Decimal(str(round(lon, 7)))
