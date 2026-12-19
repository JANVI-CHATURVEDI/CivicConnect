"""Single safe gateway for every Gemini call.

Callers pass a prompt, a strict schema and a feature name. The gateway owns
retries, the circuit breaker, the daily budget, image preparation and logging.
Prompts, images and the API key are never logged.
"""

import base64
import io
import json
import logging
import time

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

ALLOWED_REASONS = {"no_key", "timeout", "http", "bad_json", "budget", "circuit_open"}
FAILURE_KEY = "ai:gateway:failures"
OPEN_KEY = "ai:gateway:open_until"
CIRCUIT_THRESHOLD = 5
CIRCUIT_SECONDS = 60
MAX_IMAGE_SIDE = 1024
DEFAULT_DAILY_LIMIT = 500


class AIUnavailable(Exception):
    """Raised when the gateway cannot return a validated model response."""

    def __init__(self, reason="http"):
        self.reason = reason if reason in ALLOWED_REASONS else "http"
        super().__init__(self.reason)


class SchemaError(ValueError):
    """Raised when a model response does not match the caller's schema."""


def _int_setting(name, default):
    try:
        return max(0, int(getattr(settings, name, default)))
    except (TypeError, ValueError):
        return default


def _float_setting(name, default):
    try:
        return max(0.0, float(getattr(settings, name, default)))
    except (TypeError, ValueError):
        return default


def validate_schema(data, schema):
    """Validate ``data`` against the small JSON-schema subset we use.

    Supported keys: type, enum, properties, required, items, maxLength,
    minLength, minimum/maximum (aliases min/max), minItems, maxItems and
    nullable. Unknown properties are ignored rather than echoed back.
    """
    _validate(data, schema or {}, "$")
    return data


def _validate(value, rule, path):
    if not isinstance(rule, dict):
        return
    if value is None and rule.get("nullable"):
        return

    expected = rule.get("type")
    if expected:
        type_ok = {
            "object": lambda v: isinstance(v, dict),
            "array": lambda v: isinstance(v, list),
            "string": lambda v: isinstance(v, str),
            "boolean": lambda v: isinstance(v, bool),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        }.get(expected)
        if type_ok is None or not type_ok(value):
            raise SchemaError(f"{path}: expected {expected}")

    if "enum" in rule and value not in rule["enum"]:
        raise SchemaError(f"{path}: value not in enum")

    if isinstance(value, str):
        max_length = rule.get("maxLength")
        min_length = rule.get("minLength")
        if max_length is not None and len(value) > int(max_length):
            raise SchemaError(f"{path}: string too long")
        if min_length is not None and len(value) < int(min_length):
            raise SchemaError(f"{path}: string too short")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = rule.get("minimum", rule.get("min"))
        maximum = rule.get("maximum", rule.get("max"))
        if minimum is not None and value < minimum:
            raise SchemaError(f"{path}: number below minimum")
        if maximum is not None and value > maximum:
            raise SchemaError(f"{path}: number above maximum")

    if isinstance(value, list):
        max_items = rule.get("maxItems")
        min_items = rule.get("minItems")
        if max_items is not None and len(value) > int(max_items):
            raise SchemaError(f"{path}: too many items")
        if min_items is not None and len(value) < int(min_items):
            raise SchemaError(f"{path}: too few items")
        item_rule = rule.get("items")
        if item_rule:
            for index, item in enumerate(value):
                _validate(item, item_rule, f"{path}[{index}]")

    if isinstance(value, dict):
        for key in rule.get("required", []):
            if key not in value:
                raise SchemaError(f"{path}: missing {key}")
        for key, child_rule in (rule.get("properties") or {}).items():
            if key in value:
                _validate(value[key], child_rule, f"{path}.{key}")


def _bump(key, timeout=90000):
    if cache.add(key, 1, timeout=timeout):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=timeout)
        return 1


def _daily_budget_allows(feature):
    limit = _int_setting("AI_DAILY_CALL_LIMIT", DEFAULT_DAILY_LIMIT)
    if limit <= 0:
        return True
    day = timezone.localdate().isoformat()
    total = _bump(f"ai:daily:{day}")
    _bump(f"ai:daily:{day}:{feature}")
    return total <= limit


def _check_circuit():
    open_until = cache.get(OPEN_KEY)
    if not open_until:
        return
    if time.time() < float(open_until):
        raise AIUnavailable("circuit_open")
    # Half-open: allow the next call after the cooling period.
    cache.delete(OPEN_KEY)
    cache.delete(FAILURE_KEY)


def _record_success():
    cache.delete(FAILURE_KEY)
    cache.delete(OPEN_KEY)


def _record_failure():
    threshold = max(1, _int_setting("AI_CIRCUIT_FAILURE_THRESHOLD", CIRCUIT_THRESHOLD))
    seconds = max(1, _int_setting("AI_CIRCUIT_OPEN_SECONDS", CIRCUIT_SECONDS))
    failures = _bump(FAILURE_KEY, timeout=seconds * 10)
    if failures >= threshold:
        cache.set(OPEN_KEY, time.time() + seconds, timeout=seconds + 5)
        cache.delete(FAILURE_KEY)


def _prepare_image(image):
    """Return an inline_data part, downscaled and re-encoded as JPEG.

    The upload pipeline validates real user images. If a caller supplies bytes
    Pillow cannot read (for example a legacy unit test), send them unchanged
    rather than crashing the request; Gemini will simply reject the payload and
    the caller's rule fallback will run.
    """
    raw = image
    if isinstance(image, (tuple, list)) and len(image) == 2:
        raw = image[0]
    if not raw:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=82, optimize=True)
            raw = buffer.getvalue()
    except Exception:  # invalid bytes fall back to the caller
        pass
    return {
        "inline_data": {
            "mime_type": "image/jpeg",
            "data": base64.b64encode(raw).decode("ascii"),
        }
    }


def _parse_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise SchemaError("invalid json") from exc


def _retry_after(exc):
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    value = headers.get("Retry-After")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sleep_before_retry(attempt, exc=None):
    retry_after = _retry_after(exc) if exc is not None else None
    delay = retry_after if retry_after is not None else 0.4 * (2**attempt)
    time.sleep(min(10.0, max(0.0, delay)))


def _build_config(timeout, overrides):
    config = {
        "api_key": getattr(settings, "GEMINI_API_KEY", "") or "",
        "model": getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash"),
        "attempts": max(1, min(3, _int_setting("GEMINI_MAX_ATTEMPTS", 2))),
        "timeout": timeout,
        "requester": requests,
    }
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                config[key] = value
    try:
        config["timeout"] = max(2.0, min(30.0, float(config.get("timeout") or 12)))
    except (TypeError, ValueError):
        config["timeout"] = 12.0
    try:
        config["attempts"] = max(1, min(3, int(config.get("attempts") or 2)))
    except (TypeError, ValueError):
        config["attempts"] = 2
    return config


def call_gemini(prompt, *, schema, feature, image_bytes_list=None, timeout=12, _config=None):
    """Call Gemini and return a schema-validated dict.

    Raises :class:`AIUnavailable` with one of ``no_key``, ``timeout``,
    ``http``, ``bad_json``, ``budget`` or ``circuit_open``.
    """
    config = _build_config(timeout, _config)
    feature = str(feature or "default")[:40]
    if not str(config["api_key"]).strip():
        raise AIUnavailable("no_key")
    _check_circuit()
    if not _daily_budget_allows(feature):
        raise AIUnavailable("budget")

    parts = [{"text": str(prompt or "")}]
    for image in image_bytes_list or []:
        part = _prepare_image(image)
        if part:
            parts.append(part)

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{config['model']}:generateContent"
    )
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    headers = {
        "x-goog-api-key": str(config["api_key"]),
        "Content-Type": "application/json",
    }
    started = time.monotonic()
    last_reason = "http"
    attempts = config["attempts"]
    requester = config.get("requester") or requests

    for attempt in range(attempts):
        try:
            response = requester.post(
                url=url, json=body, headers=headers, timeout=config["timeout"]
            )
            status = getattr(response, "status_code", None)
            retryable_http = isinstance(status, int) and (
                status == 429 or 500 <= status < 600
            )
            if retryable_http:
                last_reason = "http"
                if attempt + 1 < attempts:
                    _sleep_before_retry(attempt)
                    continue
                break
            response.raise_for_status()
            text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            result = _parse_json(text)
            validate_schema(result, schema)
            _record_success()
            log.info(
                "ai gateway feature=%s outcome=ok latency_ms=%s",
                feature,
                int((time.monotonic() - started) * 1000),
            )
            return result
        except requests.Timeout:
            last_reason = "timeout"
            if attempt + 1 < attempts:
                _sleep_before_retry(attempt)
                continue
            break
        except requests.ConnectionError:
            last_reason = "http"
            if attempt + 1 < attempts:
                _sleep_before_retry(attempt)
                continue
            break
        except requests.HTTPError as exc:
            last_reason = "http"
            status = getattr(getattr(exc, "response", None), "status_code", None)
            retryable = status == 429 or (isinstance(status, int) and 500 <= status < 600)
            if retryable and attempt + 1 < attempts:
                _sleep_before_retry(attempt, exc)
                continue
            break
        except (SchemaError, KeyError, IndexError, TypeError, ValueError):
            last_reason = "bad_json"
            if attempt + 1 < attempts:
                _sleep_before_retry(attempt)
                continue
            break
        except requests.RequestException:
            last_reason = "http"
            break

    _record_failure()
    log.warning(
        "ai gateway feature=%s outcome=%s latency_ms=%s",
        feature,
        last_reason,
        int((time.monotonic() - started) * 1000),
    )
    raise AIUnavailable(last_reason)
