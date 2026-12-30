"""Personal-data scrubber used before any text leaves the application."""

import re

AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:(?:\+|00)?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)")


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


TITLE_IDENTIFIER_RE = re.compile(
    r"(?i)\b(?:my name is|reported by|resident(?: name)?|name|home address|address)\s*[:=]?\s+[^,;|]+"
    r"|\b(?:Mr|Mrs|Ms|Dr)\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?"
    r"|(?<!\w)@[\w.-]+"
    r"|\b(?:flat|apartment|house)\s+(?:no\.?\s*)?#?\d+[A-Za-z]?(?:[ /-]\d+)?"
    r"|\b\d{1,5}\s+(?:[A-Za-z]+\s+){1,4}(?:street|road|avenue|lane|drive)\b"
)


def public_title(text):
    """Remove structured contact details and recognisable personal identifiers from a public title."""
    return TITLE_IDENTIFIER_RE.sub("[redacted]", scrub_text(text))
