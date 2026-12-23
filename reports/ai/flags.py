"""Feature flags for the AI upgrade.

Every feature is off unless the matching ``AI_FEATURE_<NAME>`` environment
variable is true. Tests may override ``settings.AI_FEATURES`` directly.
"""

from django.conf import settings

FEATURE_NAMES = (
    "RESOLUTION_VERIFY",
    "QUICK_REPORT",
    "CHANNELS",
    "PUBLIC_BLUR",
    "CLUSTERING",
    "ANALYST",
    "COPILOT",
    "PREDICTION",
    "EQUITY",
    "SAFETY_LANE",
    "TRANSLATION",
    "PHOTO_LOCATION_HINTS",
)


def normalise_name(name):
    """Normalise a feature flag name to its uppercase key."""
    return str(name or "").strip().upper().removeprefix("AI_FEATURE_")


def feature_enabled(name):
    """Return True only when the named AI feature flag is enabled in settings."""
    key = normalise_name(name)
    if not key:
        return False
    features = getattr(settings, "AI_FEATURES", {}) or {}
    if key in features:
        return bool(features[key])
    return bool(features.get(key.lower(), False))
