"""Reverse geocoding helper shared by the report form and quick draft."""

import logging

import requests
from django.conf import settings
from django.core.cache import cache

from .constants import STATE_NAME_LOOKUP

log = logging.getLogger(__name__)


def reverse_geocode(latitude, longitude):
    """Return ``(payload, status_code)`` for a rounded coordinate lookup.

    Uses the shared cache, Nominatim first, then Geoapify when configured.
    The caller owns rate limiting; this helper only caches successful lookups.
    """
    lat, lon = float(latitude), float(longitude)
    key = f"geo:{round(lat, 3)}:{round(lon, 3)}"
    hit = cache.get(key)
    if hit:
        return {"success": True, **hit}, 200
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"format": "jsonv2", "lat": lat, "lon": lon},
            headers={"User-Agent": "CivicConnect/1.0 (contact: noreply@civicconnect.local)"},
            timeout=8,
        )
        response.raise_for_status()
        address = response.json().get("address") or {}
        pretty = ", ".join(
            part
            for part in [
                " ".join(p for p in [address.get("house_number"), address.get("road")] if p).strip(),
                address.get("suburb") or address.get("neighbourhood"),
                address.get("city") or address.get("town") or address.get("village") or address.get("county"),
            ]
            if part and part.strip()
        )
        payload = {
            "address": pretty or "Address not found",
            "state": STATE_NAME_LOOKUP.get((address.get("state") or "").strip().lower(), ""),
        }
        cache.set(key, payload, 86400)
        return {"success": True, **payload}, 200
    except (requests.RequestException, ValueError, TypeError, KeyError):
        log.warning("Nominatim reverse geocode failed for %s,%s", round(lat, 3), round(lon, 3))
        api_key = settings.GEOAPIFY_API_KEY
        if not api_key:
            return {
                "success": False,
                "error": "Address lookup is unavailable. Enter the address manually.",
            }, 503
        try:
            response = requests.get(
                "https://api.geoapify.com/v1/geocode/reverse",
                params={"lat": lat, "lon": lon, "apiKey": api_key},
                timeout=8,
            )
            response.raise_for_status()
            features = response.json().get("features") or []
            if not features:
                return {"success": False, "error": "Address not found."}, 404
            props = features[0].get("properties", {})
            payload = {
                "address": props.get("formatted") or "Address not found",
                "state": STATE_NAME_LOOKUP.get((props.get("state") or "").strip().lower(), ""),
            }
            cache.set(key, payload, 86400)
            return {"success": True, **payload}, 200
        except (requests.RequestException, ValueError, TypeError, KeyError):
            return {
                "success": False,
                "error": "Address lookup is unavailable. Enter the address manually.",
            }, 503
