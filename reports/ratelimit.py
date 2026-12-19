"""Cache-backed fixed-window rate limits shared by web and API views."""

import re

from django.conf import settings
from django.core.cache import cache

UNIT_SECONDS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
}
_RATE_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)?\s*([smhd])[a-z]*\s*$")


def parse_rate(value, default=(30, 3600)):
    """Parse ``"30/h"``, ``"20/5m"`` or ``"300/hour"`` into (limit, seconds)."""
    match = _RATE_RE.match(str(value or ""))
    if not match:
        return default
    limit = int(match.group(1))
    multiplier = int(match.group(2) or 1)
    window = max(1, multiplier * UNIT_SECONDS[match.group(3)])
    return limit, window


def client_ip(request):
    """Return the caller IP, honouring proxy headers only when explicitly trusted."""
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate[:45]
        real_ip = request.META.get("HTTP_X_REAL_IP", "").strip()
        if real_ip:
            return real_ip[:45]
    return (request.META.get("REMOTE_ADDR") or "unknown")[:45]


def exceeded(key, rate):
    """Increment the counter for ``key`` and return True once over the limit."""
    limit, window = parse_rate(rate)
    if limit <= 0:
        return False
    cache_key = f"ratelimit:{key}"
    if cache.add(cache_key, 1, timeout=window):
        return False
    try:
        count = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=window)
        count = 1
    return count > limit


def user_or_ip_identity(request):
    if request.user.is_authenticated:
        return f"user:{request.user.id}"
    return f"ip:{client_ip(request)}"
