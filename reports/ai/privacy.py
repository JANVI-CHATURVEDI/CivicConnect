"""Personal-data scrubber used before any text leaves the application."""

import re

AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|00)?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)"
)


def scrub_text(text):
    """Replace Indian phone numbers, emails and Aadhaar-like ids with tags.

    The function is deliberately idempotent: scrubbing an already-scrubbed
    string leaves the tags untouched.
    """
    if not text:
        return "" if text is None else str(text)
    cleaned = AADHAAR_RE.sub("[id]", str(text))
    cleaned = EMAIL_RE.sub("[email]", cleaned)
    cleaned = PHONE_RE.sub("[phone]", cleaned)
    return cleaned
