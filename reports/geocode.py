"""Geocoding helpers shared by the report form, quick draft and Telegram channel."""

import hashlib
import logging

import requests
from django.conf import settings
from django.core.cache import cache

from .constants import STATE_NAME_LOOKUP

log = logging.getLogger(__name__)

NOMINATIM_HEADERS = {"User-Agent": "CivicConnect/1.0 (contact: noreply@civicconnect.local)"}


def geocode_address(query, limit=1):
    """Return ``(payload, status_code)`` for a typed address or landmark.

    Nominatim is tried first, then Geoapify when configured. Only a real
    match is returned - the caller must never guess coordinates. With
    ``limit > 1`` the payload also carries ``suggestions`` so a caller can
    let the resident pick the right place.
    """
    text = " ".join(str(query or "").split())[:200]
    if not text:
        return {"success": False, "error": "Enter an address or landmark."}, 400
    key = "geo:fwd:" + hashlib.sha256(text.lower().encode("utf-8")).hexdigest() + f":{limit}"
    hit = cache.get(key)
    if hit:
        return {"success": True, **hit}, 200
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"format": "jsonv2", "q": text, "limit": limit, "addressdetails": 1},
            headers=NOMINATIM_HEADERS,
            timeout=8,
        )
        response.raise_for_status()
        results = response.json() or []
        if not results:
            return {
                "success": False,
                "error": "Address not found. Please check it and try again.",
            }, 404
        first = results[0]
        address = first.get("address") or {}
        suggestions = []
        if limit > 1:
            for item in results[:limit]:
                item_address = item.get("address") or {}
                try:
                    suggestions.append(
                        {
                            "latitude": float(item["lat"]),
                            "longitude": float(item["lon"]),
                            "address": str(item.get("display_name") or text)[:255],
                            "state": STATE_NAME_LOOKUP.get(
                                (item_address.get("state") or "").strip().lower(), ""
                            ),
                        }
                    )
                except (KeyError, TypeError, ValueError):
                    continue
        payload = {
            "latitude": float(first["lat"]),
            "longitude": float(first["lon"]),
            "address": str(first.get("display_name") or text)[:255],
            "state": STATE_NAME_LOOKUP.get((address.get("state") or "").strip().lower(), ""),
            "suggestions": suggestions,
        }
        cache.set(key, payload, 86400)
        return {"success": True, **payload}, 200
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
        log.warning("Nominatim forward geocode failed")
        api_key = settings.GEOAPIFY_API_KEY
        if not api_key:
            return {
                "success": False,
                "error": "Address lookup is unavailable. Please try again or send your location pin.",
            }, 503
        try:
            response = requests.get(
                "https://api.geoapify.com/v1/geocode/search",
                params={"text": text, "limit": limit, "format": "json", "apiKey": api_key},
                timeout=8,
            )
            response.raise_for_status()
            results = response.json().get("results") or []
            if not results:
                return {"success": False, "error": "Address not found."}, 404
            props = results[0]
            suggestions = []
            if limit > 1:
                for item in results[:limit]:
                    try:
                        suggestions.append(
                            {
                                "latitude": float(item["lat"]),
                                "longitude": float(item["lon"]),
                                "address": str(item.get("formatted") or text)[:255],
                                "state": STATE_NAME_LOOKUP.get((item.get("state") or "").strip().lower(), ""),
                            }
                        )
                    except (KeyError, TypeError, ValueError):
                        continue
            payload = {
                "latitude": float(props["lat"]),
                "longitude": float(props["lon"]),
                "address": str(props.get("formatted") or text)[:255],
                "state": STATE_NAME_LOOKUP.get((props.get("state") or "").strip().lower(), ""),
                "suggestions": suggestions,
            }
            cache.set(key, payload, 86400)
            return {"success": True, **payload}, 200
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
            return {
                "success": False,
                "error": "Address lookup is unavailable. Please try again or send your location pin.",
            }, 503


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
            headers=NOMINATIM_HEADERS,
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
