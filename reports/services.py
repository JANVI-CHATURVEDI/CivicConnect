"""Shared report triage + persistence helpers used by web and API flows."""

import logging

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction

from . import clustering, geocode, notifications, safety
from .ai.service import analyze_report_full, content_hash
from .constants import match_state
from .lifecycle import sla_due_for
from .models import AIAnalysis, Report, StatusEvent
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


def check_submission_photos(cleaned_list, title, description, category=""):
    """Require AI confirmation that every uploaded photo shows a public issue.

    Returns ``(error_message, retry)``; ``(None, False)`` means every photo was
    checked and matched. No rules fallback title/category is used on failure.
    """
    from .ai import quick_draft as quick_draft_ai

    transcript = f"{title or ''} {description or ''}".strip()
    unavailable = False
    for index, cleaned in enumerate(cleaned_list):
        try:
            cleaned.seek(0)
            image_bytes = cleaned.read()
            cleaned.seek(0)
            if not image_bytes:
                unavailable = True
                continue
            result = quick_draft_ai.generate_quick_draft(
                transcript=transcript, image_bytes=image_bytes, lang="en"
            )
        except Exception:
            log.exception("Image check failed before submission")
            unavailable = True
            continue
        check = result.get("image_check")
        if check == "match" and not result.get("retry"):
            continue
        if check in ("mismatch", "unclear"):
            message = result.get("message")
            if message:
                return message, False
            if check == "mismatch":
                return (
                    f"Photo {index + 1} does not show a public infrastructure problem. "
                    "Please send another photo.",
                    False,
                )
            return (
                f"Photo {index + 1} is unclear. Please send a clearer photo of the issue.",
                False,
            )
        unavailable = True
    return ("The photo checker is unavailable.", True) if unavailable else (None, False)


def routing_issue_for(report):
    try:
        result, status = geocode.reverse_geocode(report.latitude, report.longitude, for_routing=True)
    except Exception:
        log.exception("Could not verify report routing")
        return "unclear"
    country = result.get("country_code")
    if country and country != "in":
        return "unsupported"
    if status != 200 or country != "in" or not result.get("state"):
        return "unclear"
    return "mismatch" if result["state"] != report.state else ""


def persist_new_report(report, *, actor, analysis, note="Report submitted", award_points=True):
    """Save a new report, provenance, initial status event, and citizen points."""
    from .roles import get_profile

    try:
        report.latitude, report.longitude = coordinates_decimal(report.latitude, report.longitude)
    except LocationRequired as exc:
        raise LocationRequired(str(exc)) from exc

    state_code = match_state(report.state)
    if not state_code:
        raise StateRequired("A report must have a valid Indian state.")
    if not report.image:
        raise ValueError("Attach a photo of the issue before submitting.")
    report.state = state_code
    report.routing_issue = routing_issue_for(report)

    with transaction.atomic():
        if report.submission_key:
            User.objects.select_for_update().get(pk=actor.pk)
            existing = Report.objects.filter(citizen=actor, submission_key=report.submission_key).first()
            if existing:
                return existing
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
        if not report.assigned_to_id and not safety_changed:
            notifications.notify_unassigned_intake(report)
        clustering.schedule_suggestions(report.pk)
    return report
