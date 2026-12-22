"""Shared report triage + persistence helpers used by web and API flows."""

import logging

from django.conf import settings
from django.db import transaction

from . import clustering, safety
from .ai.service import analyze_report_full, content_hash
from .constants import match_state
from .lifecycle import sla_due_for
from .models import AIAnalysis, StatusEvent
from .validation import LocationRequired, StateRequired, coordinates_decimal

log = logging.getLogger(__name__)


def analyze_for_report(report, image_bytes=None, image_mime_type=None, exclude_pk=None):
    """Run AI triage on a report and return an analysis dict.

    Delegates to :func:`analyze_report_full` with the report's fields.
    The result includes suggested priority, department, action brief,
    flag reason, duplicate hints, and SLA due date.
    """
    return analyze_report_full(
        title=report.title,
        description=report.description,
        category=report.category,
        latitude=report.latitude,
        longitude=report.longitude,
        exclude_pk=exclude_pk,
        image_bytes=image_bytes,
        image_mime_type=image_mime_type,
    )


def apply_analysis(report, analysis):
    """Copy a triage analysis onto an unsaved report instance."""
    report.department = analysis["department"]
    report.ai_priority_suggested = analysis["suggested_priority"]
    report.ai_source = analysis["ai_source"]
    report.priority = analysis["suggested_priority"]
    report.priority_score = int(analysis["priority_score"])
    report.priority_reasons = analysis["priority_reasons"]
    report.action_brief = analysis.get("action_brief", "")
    report.needs_review = analysis["flag"] != "ok"
    report.flag_reason = analysis["flag"] if report.needs_review else ""
    report.duplicate_of_id = analysis["duplicates"][0]["id"] if analysis["duplicates"] else None
    report.sla_due = sla_due_for(report.priority)
    return report


def record_analysis(report, analysis):
    """Store provenance; a storage failure must never roll back the report.

    A savepoint keeps a database error here from poisoning an outer atomic
    block (for example the report creation transaction).
    """
    try:
        with transaction.atomic():
            AIAnalysis.objects.create(
                report=report,
                content_hash=content_hash(
                    report.title,
                    report.description,
                    report.category,
                    report.latitude,
                    report.longitude,
                ),
                source=analysis["ai_source"],
                model=analysis.get("model")
                or ("rule-engine" if analysis["ai_source"] == "rules" else settings.GEMINI_MODEL),
                latency_ms=analysis.get("latency_ms", 0),
                confidence=analysis.get("confidence", 0.0),
                payload=analysis,
            )
    except Exception:
        log.exception("Could not store AI analysis for report #%s", report.pk)


def persist_new_report(report, *, actor, analysis, note="Report submitted", award_points=True):
    """Save a new report, provenance, initial status event, and citizen points."""
    from .roles import get_profile

    try:
        report.latitude, report.longitude = coordinates_decimal(
            report.latitude, report.longitude
        )
    except LocationRequired as exc:
        raise LocationRequired(str(exc)) from exc

    state_code = match_state(report.state)
    if not state_code:
        raise StateRequired("A report must have a valid Indian state.")
    report.state = state_code

    with transaction.atomic():
        safety_changed = safety.apply_safety(report, (analysis or {}).get("hazards", []))
        report.save()
        record_analysis(report, analysis)
        StatusEvent.objects.create(
            report=report,
            old_status="",
            new_status="reported",
            actor=actor,
            note=(note or "Report submitted")[:255],
        )
        if award_points:
            profile = get_profile(actor)
            profile.points = (profile.points or 0) + 10
            profile.save(update_fields=["points"])
        if safety_changed:
            safety.schedule_notify(report.pk)
        clustering.schedule_suggestions(report.pk)
    return report
