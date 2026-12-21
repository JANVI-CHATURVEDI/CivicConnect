"""Safety-critical fast-lane detection and actions.

Detection combines multilingual rule keywords (data file) with the Gemini
hazards already returned by triage and vision. The sources combine with OR:
missing a danger is worse than a false alarm. Keyword matching can still
produce false positives (for example a report that says a gas leak was fixed);
staff can downgrade with a mandatory reason and the audit trail is kept.

AI never lowers or clears a safety-critical flag: once flagged, later edits
re-enforce critical priority and the short safety SLA.
"""

import json
import logging
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .ai.flags import feature_enabled
from .constants import SAFETY_TYPES

log = logging.getLogger(__name__)

HAZARD_TYPES = tuple(code for code, _label in SAFETY_TYPES)
HAZARD_ORDER = (
    "exposed_wire",
    "gas_leak",
    "open_manhole",
    "structural_risk",
    "sinkhole",
    "deep_flooding",
    "fallen_tree",
)
HAZARD_ALIASES = {
    "live_wire": "exposed_wire",
    "electric_wire": "exposed_wire",
    "bare_wire": "exposed_wire",
    "hanging_wire": "exposed_wire",
    "structural_collapse": "structural_risk",
    "collapse": "structural_risk",
    "collapsed": "structural_risk",
    "flooding": "deep_flooding",
    "flood": "deep_flooding",
    "waterlogging": "deep_flooding",
    "tree_fallen": "fallen_tree",
    "manhole_open": "open_manhole",
}
DEFAULT_KEYWORDS_PATH = Path(__file__).with_name("safety_keywords.json")


def _norm(text):
    return " ".join(str(text or "").lower().split())


@lru_cache(maxsize=4)
def _load_keyword_file(path):
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except Exception:
        log.exception("Could not load safety keyword data from %s", path)
        raw = {}
    hazards = {
        hazard: tuple(_norm(phrase) for phrase in phrases if _norm(phrase))
        for hazard, phrases in (raw.get("hazards") or {}).items()
        if hazard in HAZARD_TYPES
    }
    negative = {
        hazard: tuple(_norm(phrase) for phrase in phrases if _norm(phrase))
        for hazard, phrases in (raw.get("negative") or {}).items()
        if hazard in HAZARD_TYPES
    }
    return {"hazards": hazards, "negative": negative}


def keyword_data():
    """Load and cache the bundled or configured safety keyword data."""
    path = getattr(settings, "SAFETY_KEYWORDS_FILE", "") or str(DEFAULT_KEYWORDS_PATH)
    return _load_keyword_file(str(path))


def _contains(text, phrase):
    if not text or not phrase:
        return False
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) is not None


def _match_rules(text):
    normalized = _norm(text)
    if not normalized:
        return []
    data = keyword_data()
    matches = []
    for hazard in HAZARD_TYPES:
        negatives = data["negative"].get(hazard, ())
        if any(_contains(normalized, phrase) for phrase in negatives):
            continue
        phrases = data["hazards"].get(hazard, ())
        if any(_contains(normalized, phrase) for phrase in phrases):
            matches.append(hazard)
    return matches


def _flatten_hazards(hazards):
    if isinstance(hazards, str):
        return [hazards]
    if isinstance(hazards, dict):
        if "hazards" in hazards:
            return _flatten_hazards(hazards["hazards"])
        return _flatten_hazards(list(hazards.values()))
    if isinstance(hazards, (list, tuple, set)):
        flattened = []
        for item in hazards:
            flattened.extend(_flatten_hazards(item))
        return flattened
    return []


def _match_hazards(hazards):
    matches = []
    for item in _flatten_hazards(hazards):
        if isinstance(item, dict):
            item = item.get("type") or item.get("name") or item.get("label") or ""
        if not isinstance(item, str):
            continue
        normalized = _norm(item)
        if not normalized:
            continue
        key = normalized.replace(" ", "_").replace("-", "_")
        if key in HAZARD_ALIASES:
            matches.append(HAZARD_ALIASES[key])
            continue
        if key in HAZARD_TYPES:
            matches.append(key)
            continue
        for hazard in HAZARD_TYPES:
            if normalized == hazard.replace("_", " "):
                matches.append(hazard)
                break
        else:
            matches.extend(_match_rules(normalized))
    return matches


def detect_safety(text, hazards=None):
    """Return the highest-priority safety hazard type, or ``""``.

    Rule keywords and Gemini hazards combine with OR. Either source firing is
    enough to flag the report as safety-critical.
    """
    matches = set(_match_rules(text)) | set(_match_hazards(hazards))
    for hazard in HAZARD_ORDER:
        if hazard in matches:
            return hazard
    return ""


def safety_sla_due(base=None):
    """Return the safety-critical SLA deadline from the given base time."""
    hours = getattr(settings, "SAFETY_SLA_HOURS", 4)
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        hours = 4.0
    if hours <= 0:
        hours = 4.0
    return (base or timezone.now()) + timedelta(hours=hours)


def apply_safety(report, hazards=None):
    """Detect and apply safety fields to a report before it is saved.

    Returns True when the report became safety-critical or its hazard type
    changed (so notifications should be sent after commit). Existing
    safety-critical flags are never cleared here and always re-enforce
    critical priority and the safety SLA, even if AI triage suggested lower.
    """
    enabled = feature_enabled("SAFETY_LANE")
    was_critical = bool(getattr(report, "safety_critical", False))
    old_type = getattr(report, "safety_type", "") or ""
    detected = ""
    if enabled:
        detected = detect_safety(
            f"{getattr(report, 'title', '') or ''} {getattr(report, 'description', '') or ''}",
            hazards,
        )
    if not detected and not was_critical:
        return False
    if detected:
        report.safety_critical = True
        report.safety_type = detected
    report.priority = "critical"
    report.sla_due = safety_sla_due()
    return (not was_critical) or (getattr(report, "safety_type", "") != old_type)


def schedule_notify(report_pk):
    """Queue safety alerts to run after the current transaction commits."""
    transaction.on_commit(lambda: _notify_after_commit(report_pk))


def _notify_after_commit(report_pk):
    from . import notifications as notifier
    from .models import Report

    report = (
        Report.objects.select_related("citizen", "assigned_to")
        .filter(pk=report_pk)
        .first()
    )
    if not report or not report.safety_critical:
        return
    try:
        notifier.notify_safety_critical(report)
    except Exception:
        log.exception("Could not send safety-critical alerts for report #%s", report_pk)


def escalate_report(report_pk, stage):
    """Notify opted-in staff about an unacknowledged safety-critical report."""
    from . import notifications as notifier
    from .models import Report

    report = (
        Report.objects.select_related("citizen", "assigned_to")
        .filter(pk=report_pk)
        .first()
    )
    if not report or not report.safety_critical:
        return
    try:
        notifier.notify_safety_escalation(report, stage)
    except Exception:
        log.exception("Could not send safety escalation for report #%s", report_pk)
