"""Geocoding helpers shared by the report form, quick draft and Telegram channel."""

import hashlib
import logging
import time

import requests
from django.conf import settings
from django.core.cache import cache

from .constants import STATE_NAME_LOOKUP, match_state

log = logging.getLogger(__name__)

GEOCODER_VERSION = "1.0"
GEOCODER_COOLDOWN_SECONDS = 600
GEOCODER_FALLBACK_EMAIL = "noreply@civicconnect.local"
INDIA_BOUNDS = (6.0, 38.0, 67.0, 98.5)


def geocoder_user_agent():
    """Return the geocoder User-Agent with the configured contact email."""
    email = str(getattr(settings, "GEOCODER_CONTACT_EMAIL", "") or "").strip()
    email = email or GEOCODER_FALLBACK_EMAIL
    return f"CivicConnect/{GEOCODER_VERSION} ({email})"


def nominatim_headers():
    return {"User-Agent": geocoder_user_agent()}


NOMINATIM_HEADERS = {"User-Agent": f"CivicConnect/{GEOCODER_VERSION} ({GEOCODER_FALLBACK_EMAIL})"}


def _cooldown_key(provider):
    return f"geo:cooldown:{provider}"


def _is_cooling(provider):
    return bool(cache.get(_cooldown_key(provider)))


def _start_cooldown(provider):
    cache.set(_cooldown_key(provider), time.time() + GEOCODER_COOLDOWN_SECONDS, GEOCODER_COOLDOWN_SECONDS)
    log.warning("Geocoder provider %s cooling down after rate limit/forbidden response", provider)


def _response_status(response):
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _clean_location_text(value, limit=255):
    return " ".join(str(value or "").split())[:limit]


def _state_from_item(item, address):
    raw = (
        item.get("state") or item.get("state_code") or address.get("state") or address.get("state_code") or ""
    )
    raw = str(raw or "").strip()
    if not raw:
        return ""
    code = match_state(raw)
    if code:
        return code
    if raw.upper().startswith("IN-"):
        code = match_state(raw[3:])
        if code:
            return code
    return STATE_NAME_LOOKUP.get(raw.lower(), "")


def _inside_india_bounds(lat, lon):
    min_lat, max_lat, min_lon, max_lon = INDIA_BOUNDS
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


NON_INDIA_COUNTRY_WORDS = (
    "pakistan",
    "nepal",
    "bangladesh",
    "bhutan",
    "sri lanka",
    "myanmar",
    "china",
    "tibet",
    "afghanistan",
    "iran",
    "oman",
    "united arab emirates",
    "saudi arabia",
    "maldives",
)


def _is_india_result(lat, lon, country_code, address, state):
    if not _inside_india_bounds(lat, lon):
        return False
    country = str(country_code or "").strip().lower()
    if country:
        return country in {"in", "ind", "india"}
    lower_address = str(address or "").lower()
    if any(word in lower_address for word in NON_INDIA_COUNTRY_WORDS):
        return False
    if "india" in lower_address:
        return True
    return bool(state)


def _candidate_from_geoapify(item, query):
    if not isinstance(item, dict):
        return None
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    lat = item.get("lat")
    lon = item.get("lon")
    if lat is None:
        lat = props.get("lat")
    if lon is None:
        lon = props.get("lon")
    if (lat is None or lon is None) and isinstance(item.get("geometry"), dict):
        coords = item["geometry"].get("coordinates") or []
        if isinstance(coords, (list, tuple)) and len(coords) >= 2:
            lat, lon = coords[1], coords[0]
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    address_obj = item.get("address") if isinstance(item.get("address"), dict) else {}
    address = _clean_location_text(
        item.get("formatted")
        or item.get("display_name")
        or props.get("formatted")
        or props.get("display_name")
        or item.get("name")
        or props.get("name")
        or query
    )
    state_source = {
        **address_obj,
        **{key: item.get(key) for key in ("state", "state_code") if item.get(key)},
        **{key: props.get(key) for key in ("state", "state_code") if props.get(key)},
    }
    state = _state_from_item(state_source, address_obj)
    country = (
        item.get("country_code")
        or item.get("country")
        or address_obj.get("country_code")
        or address_obj.get("country")
        or props.get("country_code")
        or props.get("country")
        or ""
    )
    if not _is_india_result(lat, lon, country, address, state):
        return None
    return {"latitude": lat, "longitude": lon, "address": address, "state": state}


def _candidate_from_nominatim(item, query):
    if not isinstance(item, dict):
        return None
    try:
        lat, lon = float(item.get("lat")), float(item.get("lon"))
    except (TypeError, ValueError):
        return None
    address_obj = item.get("address") if isinstance(item.get("address"), dict) else {}
    address = _clean_location_text(item.get("display_name") or item.get("formatted") or query)
    state = _state_from_item(item, address_obj)
    country = (
        address_obj.get("country_code")
        or address_obj.get("country")
        or item.get("country_code")
        or item.get("country")
        or ""
    )
    if not _is_india_result(lat, lon, country, address, state):
        return None
    return {"latitude": lat, "longitude": lon, "address": address, "state": state}


def _provider_query(provider, text, limit):
    """Query one geocoder provider with cache and 10-minute cooldown."""
    cache_key = f"geo:search:{provider}:" + hashlib.sha256(f"{text.lower()}|{limit}".encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return list(cached)
    if _is_cooling(provider):
        return []

    try:
        if provider == "geoapify":
            api_key = str(getattr(settings, "GEOAPIFY_API_KEY", "") or "").strip()
            if not api_key:
                return []
            response = requests.get(
                "https://api.geoapify.com/v1/geocode/search",
                params={"text": text, "limit": limit, "format": "json", "apiKey": api_key},
                headers={"User-Agent": geocoder_user_agent()},
                timeout=8,
            )
            status = _response_status(response)
            if status in (403, 429):
                _start_cooldown("geoapify")
                return []
            response.raise_for_status()
            payload = response.json() or {}
            raw_items = payload.get("results") or payload.get("features") or []
            results = []
            for item in raw_items[:limit]:
                candidate = _candidate_from_geoapify(item, text)
                if candidate:
                    results.append(candidate)
        elif provider == "nominatim":
            response = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"format": "jsonv2", "q": text, "limit": limit, "addressdetails": 1},
                headers=nominatim_headers(),
                timeout=8,
            )
            status = _response_status(response)
            if status in (403, 429):
                _start_cooldown("nominatim")
                return []
            response.raise_for_status()
            raw_items = response.json() or []
            results = []
            for item in raw_items[:limit]:
                candidate = _candidate_from_nominatim(item, text)
                if candidate:
                    results.append(candidate)
        else:
            return []
        cache.set(cache_key, results, 86400 if results else 300)
        return results
    except requests.RequestException as exc:
        response = getattr(exc, "response", None)
        if _response_status(response) in (403, 429):
            _start_cooldown(provider)
        else:
            log.warning("Geocoder provider %s lookup failed", provider)
        return []
    except (ValueError, TypeError, KeyError, AttributeError):
        log.warning("Geocoder provider %s returned invalid data", provider)
        return []


def search_address_queries(queries, state="", limit=3, city=""):
    """Run ordered place queries, dedupe and filter to India/known state.

    Geoapify is tried first when ``GEOAPIFY_API_KEY`` is configured, with
    Nominatim as fallback. Results are cached and a provider is rested for
    10 minutes after HTTP 403/429. Only real, India-bounded matches are
    returned; the caller must still ask the resident to pick one.
    """
    if isinstance(queries, str):
        queries = [queries]
    cleaned_queries = []
    seen_queries = set()
    for query in queries or []:
        cleaned = _clean_location_text(query, 240)
        key = cleaned.lower()
        if cleaned and key not in seen_queries:
            seen_queries.add(key)
            cleaned_queries.append(cleaned)
        if len(cleaned_queries) >= 5:
            break
    if not cleaned_queries:
        return []
    known_state = match_state(state) if state else ""
    try:
        limit = max(1, min(3, int(limit)))
    except (TypeError, ValueError):
        limit = 3
    providers = ("geoapify", "nominatim") if getattr(settings, "GEOAPIFY_API_KEY", "") else ("nominatim",)
    results = []
    seen_ids = set()
    for query in cleaned_queries:
        for provider in providers:
            if _is_cooling(provider):
                continue
            found = _provider_query(provider, query, max(limit, 5))
            added = 0
            for candidate in found:
                if known_state and candidate.get("state") != known_state:
                    continue
                if known_state and not candidate.get("state"):
                    continue
                coord_key = (
                    round(float(candidate["latitude"]), 4),
                    round(float(candidate["longitude"]), 4),
                )
                addr_key = str(candidate.get("address") or "").strip().lower()
                if coord_key in seen_ids or (addr_key and ("addr:" + addr_key) in seen_ids):
                    continue
                seen_ids.add(coord_key)
                if addr_key:
                    seen_ids.add("addr:" + addr_key)
                results.append(candidate)
                added += 1
                if len(results) >= limit:
                    return results[:limit]
            if added:
                break
    return results[:limit]


GOOGLE_MAPS_SHORT_TOKENS = ("maps.app.goo.gl", "goo.gl/maps", "g.co/kgs")


def expand_maps_link(url):
    """Follow a shortened Google Maps link and return the final URL."""
    value = str(url or "").strip()
    if not value or not any(token in value.lower() for token in GOOGLE_MAPS_SHORT_TOKENS):
        return value
    try:
        response = requests.get(
            value,
            headers=nominatim_headers(),
            timeout=8,
            allow_redirects=True,
            stream=True,
        )
        final = str(getattr(response, "url", "") or value)
        close = getattr(response, "close", None)
        if callable(close):
            close()
        return final
    except requests.RequestException:
        log.warning("Google Maps link could not be expanded")
        return value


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
            headers=nominatim_headers(),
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
                headers={"User-Agent": geocoder_user_agent()},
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


def reverse_geocode(latitude, longitude, *, for_routing=False):
    """Return ``(payload, status_code)`` for a rounded coordinate lookup.

    Uses the shared cache, Nominatim first, then Geoapify when configured.
    The caller owns rate limiting; this helper only caches successful lookups.
    """
    lat, lon = float(latitude), float(longitude)
    key = f"geo:route:{lat:.7f}:{lon:.7f}" if for_routing else f"geo:{round(lat, 3)}:{round(lon, 3)}"
    hit = cache.get(key)
    if hit:
        return {"success": True, **hit}, 200
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"format": "jsonv2", "lat": lat, "lon": lon},
            headers=nominatim_headers(),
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
        if for_routing:
            payload["country_code"] = str(address.get("country_code") or "").lower()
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
                headers={"User-Agent": geocoder_user_agent()},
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
            if for_routing:
                payload["country_code"] = str(props.get("country_code") or "").lower()
            cache.set(key, payload, 86400)
            return {"success": True, **payload}, 200
        except (requests.RequestException, ValueError, TypeError, KeyError):
            return {
                "success": False,
                "error": "Address lookup is unavailable. Enter the address manually.",
            }, 503
