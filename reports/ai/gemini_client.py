"""Gemini client with bounded retries, strict output normalization, and no key logging."""

import base64
import json
import logging
import threading
import time

import requests
from django.conf import settings

from . import rule_engine

log = logging.getLogger(__name__)
_failure_reason = threading.local()


def last_failure_reason():
    """Reason the most recent call in this thread returned ``None``."""
    return getattr(_failure_reason, "value", "")

VALID_CATEGORIES = set(rule_engine.CATEGORY_KEYWORDS) | {"other"}
VALID_PRIORITIES = {"low", "medium", "high", "critical"}
VALID_FLAGS = {"ok", "vague", "spam"}
VALID_PHOTO_MATCH = {"match", "mismatch", "unclear"}
MAX_CAPTION = 240
MAX_HAZARDS = 8
MAX_DEPARTMENT = 80


def _model():
    return getattr(settings, "GEMINI_MODEL", "gemini-2.0-flash")


def _timeout():
    try:
        return max(2.0, min(30.0, float(getattr(settings, "GEMINI_TIMEOUT_S", 12))))
    except (TypeError, ValueError):
        return 12


def _attempts():
    try:
        return max(1, min(3, int(getattr(settings, "GEMINI_MAX_ATTEMPTS", 2))))
    except (TypeError, ValueError):
        return 2


def gemini_analyze(title="", description="", image_bytes=None, image_mime_type=None):
    """Return a normalized analysis dict, or ``None`` so the caller can fall back."""
    _failure_reason.value = ""
    api_key = getattr(settings, "GEMINI_API_KEY", "")
    if not api_key or not (title or description or image_bytes):
        _failure_reason.value = "no_key_or_empty_input"
        return None

    prompt = (
        "Classify this civic issue report for a city government app. "
        "Respond with ONLY a JSON object (no markdown) with exactly these keys: "
        '"category": one of road, water, garbage, light, tree, manhole, traffic, other; '
        '"priority": one of low, medium, high, critical; '
        '"severity": integer 0-100; '
        '"department": short government department name; '
        '"flag": one of ok, vague, spam; '
        '"caption": one-line human description of the issue; '
        '"hazards": array of visible hazards (may be empty); '
        '"photo_match": one of match, mismatch, unclear; '
        '"confidence": number 0-1. '
        f"Title: {title}\nDescription: {description}"
    )
    if image_bytes:
        prompt += "\nA photo of the issue is attached — use it to inform severity, hazards and photo_match."

    parts = [{"text": prompt}]
    if image_bytes and image_mime_type:
        parts.append(
            {
                "inline_data": {
                    "mime_type": image_mime_type,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            }
        )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{_model()}:generateContent"
    )
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    last_reason = "unknown"
    for attempt in range(_attempts()):
        try:
            response = requests.post(url, json=body, headers=headers, timeout=_timeout())
            response.raise_for_status()
            text = response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            result = _parse_json(text)
            if result is None:
                last_reason = "malformed_json"
                continue
            normalized = _normalize(result)
            if normalized is None:
                last_reason = "invalid_schema"
                continue
            normalized["_model"] = _model()
            return normalized
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
            last_reason = type(exc).__name__
            log.warning(
                "Gemini analysis attempt %s/%s failed (%s)",
                attempt + 1,
                _attempts(),
                type(exc).__name__,
            )
            if attempt + 1 < _attempts():
                time.sleep(min(2.0, 0.4 * (2**attempt)))
    log.warning("Gemini analysis unavailable; using deterministic rules (%s)", last_reason)
    _failure_reason.value = last_reason
    return None


def _parse_json(text):
    if text.startswith("```"):
        text = text.strip("`")
        text = text.removeprefix("json").strip()
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def _normalize(result):
    if not isinstance(result, dict):
        return None
    category = str(result.get("category", "")).strip().lower()
    priority = str(result.get("priority", "")).strip().lower()
    if category not in VALID_CATEGORIES or priority not in VALID_PRIORITIES:
        return None

    flag = str(result.get("flag", "ok")).strip().lower()
    if flag not in VALID_FLAGS:
        flag = "ok"
    photo_match = str(result.get("photo_match", "unclear")).strip().lower()
    if photo_match not in VALID_PHOTO_MATCH:
        photo_match = "unclear"
    try:
        severity = max(0, min(100, int(result.get("severity", 50))))
    except (TypeError, ValueError):
        severity = 50
    try:
        confidence = max(0.0, min(1.0, float(result.get("confidence", 0.7))))
    except (TypeError, ValueError):
        confidence = 0.7

    hazards = result.get("hazards")
    if not isinstance(hazards, list):
        hazards = []
    hazards = [str(hazard).strip()[:80] for hazard in hazards if str(hazard).strip()][:MAX_HAZARDS]

    return {
        "category": category,
        "priority": priority,
        "severity": severity,
        "department": str(result.get("department") or "").strip()[:MAX_DEPARTMENT],
        "flag": flag,
        "caption": str(result.get("caption") or "").strip()[:MAX_CAPTION],
        "hazards": hazards,
        "photo_match": photo_match,
        "confidence": confidence,
    }
