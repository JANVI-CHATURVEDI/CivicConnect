"""Minimal SMS interface: console backend by default, generic HTTP backend optional.

No paid provider is bundled. ``send_sms(number, text)`` never raises: an SMS is
an alert channel, not the system of record.
"""

import logging
import re
import sys

import requests
from django.conf import settings

log = logging.getLogger(__name__)
MAX_SMS_CHARS = 480


def _mask(number):
    digits = re.sub(r"\D", "", str(number or ""))
    if len(digits) > 4:
        return f"***{digits[-4:]}"
    return "***"


def send_sms(number, text):
    """Send a short text message through the configured backend.

    Returns True when the backend accepted the message, False otherwise.
    Never raises, and never logs a full phone number.
    """
    number = str(number or "").strip()
    text = " ".join(str(text or "").split())[:MAX_SMS_CHARS]
    if not number or not text:
        return False

    backend = str(getattr(settings, "SMS_BACKEND", "console") or "console").strip().lower()
    if backend == "http":
        url = str(getattr(settings, "SMS_HTTP_URL", "") or "").strip()
        if not url:
            log.warning("SMS_HTTP_URL is not configured; SMS skipped")
            return False
        try:
            response = requests.post(url, json={"to": number, "text": text}, timeout=5)
            return 200 <= int(getattr(response, "status_code", 0)) < 300
        except Exception:
            log.warning("SMS HTTP backend failed for %s", _mask(number))
            return False

    # Console backend (default): useful locally, never raises.
    try:
        sys.stdout.write(f"[sms:console] to {_mask(number)}: {text}\n")
    except Exception:
        log.warning("SMS console backend failed for %s", _mask(number))
        return False
    return True
