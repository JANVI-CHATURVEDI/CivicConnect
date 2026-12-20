"""Core conversation state machine for the Telegram bot.

This module implements ``handle_incoming`` — the only public function that
upstream code (views, webhook) calls.  It never imports Telegram-specific
code — the adapter handles all Telegram specifics.  Imports from
``reports.channels.telegram`` are done lazily inside functions to avoid
circular import issues at module load time.

Conversation flow (per the Prompt 3 spec):
  • /start       → greet, show main menu
  • /new         → start new report flow (photo or plain)
  • /status [id] → show report status (own reports only)
  • /myreports   → list user's reports
  • /cancel      → cancel current flow
  • /help        → show help text

For /new or a plain photo:
  1. Receive photo (and optional caption)
  2. Ask for location (Telegram location pin, or address text geocoded
     with the existing reverse_geocode helper)
  3. Build draft using quick-draft logic
  4. Show summary with buttons: Confirm / Change category / Cancel
  5. On Confirm, create report via services.persist_new_report (identical
     triage/duplicates/audit to website)
  6. Reply with ticket number and web link using SITE_URL

States:
  STATE_START             – welcome / main menu
  STATE_AWAITING_PHOTO    – waiting for photo or /new command
  STATE_AWAITING_CAPTION  – received photo, waiting for optional caption
  STATE_AWAITING_LOCATION – received photo+caption, asking for location
  STATE_SUMMARY           – showing summary with action buttons
  STATE_CANCELLED         – flow terminated
"""
from __future__ import annotations

import logging
from typing import Any

from django.utils import timezone

from reports.models import ChannelSession, Report

log = logging.getLogger(__name__)


def _reset_if_needed(channel: str) -> None:
    """Reset any sessions for this channel older than 24 hours."""
    _reset_old_sessions(channel)


def _reset_old_sessions(channel: str, older_than_hours: int = 24) -> int:
    """Reset ChannelSession entries older than *older_than_hours* for *channel*.

    Returns the number of sessions reset.
    """
    from reports.models import ChannelSession

    cutoff = timezone.now().replace(
        minute=0, second=0, microsecond=0
    )  # start of current hour-older_than_hours
    cutoff = cutoff - timezone.timedelta(hours=older_than_hours)

    old_sessions = ChannelSession.objects.filter(
        channel=channel, updated_at__lt=cutoff
    )
    count = old_sessions.count()
    old_sessions.delete()
    return count


def _get_check_chat_rate_limit(chat_id: str) -> bool:
    """Rate limit check for Telegram chats (20 messages/minute)."""
    from reports.channels.telegram import check_chat_rate_limit

    return check_chat_rate_limit(chat_id)


def _get_check_user_daily_report_limit(user_id: int) -> bool:
    """Daily report limit check for users (5 new reports/day)."""
    from reports.channels.telegram import check_user_daily_report_limit

    return check_user_daily_report_limit(user_id)


def _get_download_photo(file_id: str, file_size: int) -> bytes | None:
    """Download a photo from Telegram (5 MB cap, 10 s timeout)."""
    from reports.channels.telegram import download_photo

    return download_photo(file_id, file_size)


def _get_extract_user_id(update: dict[str, Any]) -> int | None:
    """Extract user_id from a Telegram update dict."""
    from reports.channels.telegram import extract_user_id

    return extract_user_id(update)


def _get_extract_chat_id(update: dict[str, Any]) -> int | None:
    """Extract chat_id from a Telegram update dict."""
    from reports.channels.telegram import extract_chat_id

    return extract_chat_id(update)


def _get_extract_message(update: dict[str, Any]) -> dict[str, Any] | None:
    """Extract message dict from a Telegram update dict."""
    from reports.channels.telegram import extract_message

    return extract_message(update)


def _get_extract_photo(update: dict[str, Any]) -> dict[str, Any] | None:
    """Extract photo list from a Telegram update dict."""
    from reports.channels.telegram import extract_photo

    return extract_photo(update)


def _get_extract_caption(update: dict[str, Any]) -> str | None:
    """Extract caption from a Telegram update dict."""
    from reports.channels.telegram import extract_caption

    return extract_caption(update)


def _get_extract_location(update: dict[str, Any]) -> dict[str, float] | None:
    """Extract location from a Telegram update dict."""
    from reports.channels.telegram import extract_location

    return extract_location(update)


def _get_extract_callback_data(update: dict[str, Any]) -> str | None:
    """Extract callback_data from a Telegram update dict."""
    from reports.channels.telegram import extract_callback_data

    return extract_callback_data(update)


# ── Public API ─────────────────────────────────────────────────────────────

def handle_incoming(
    channel: str,
    external_id: str,
    text: str | None = None,
    photo_bytes: bytes | None = None,
    location: dict[str, float] | None = None,
    callback_data: str | None = None,
) -> list[str]:
    """Handle an incoming Telegram update and return a list of reply texts.

    This is the core entry point.  It is channel-agnostic in that it never
    imports Telegram code — the adapter handles all Telegram specifics.

    Args:
        channel: The channel identifier (e.g. "telegram").
        external_id: The user's external identifier (e.g. Telegram chat_id).
        text: Optional text from the update (e.g. command or caption).
        photo_bytes: Optional raw photo bytes (already downloaded).
        location: Optional dict with "lat" and "lng" keys.
        callback_data: Optional data from a button press.

    Returns:
        A list of reply text strings to send back to the user.
    """
    # Ensure session exists and old sessions are cleaned
    _reset_if_needed(channel)

    # Fetch or create the ChannelSession
    session, _created = ChannelSession.objects.get_or_create(
        channel=channel,
        external_id=external_id,
        defaults={
            "state": "start",
            "draft": {},
        },
    )
    session.refresh_from_db()

    state = session.state
    text_value = (text or "").strip()
    lower = text_value.lower()

    # Commands work in every state.
    if lower == "/cancel":
        return _handle_cancel(session)
    if lower.startswith("/start"):
        return _handle_start(session, text_value)
    if lower == "/new":
        return _handle_new(session)
    if lower.startswith("/status"):
        return _handle_status(text_value, session)
    if lower == "/myreports":
        return _handle_myreports(session)
    if lower == "/help":
        return _handle_help()

    if state == "cancelled":
        return ["Your request has been cancelled. Type /new to start over."]

    # ── State-specific handling ──────────────────────────────────────
    if state == "awaiting_photo":
        return _handle_awaiting_photo(session, text_value or None, photo_bytes)

    if state == "awaiting_location":
        return _handle_awaiting_location(session, text_value or None, location)

    if state == "summary":
        return _handle_summary(session, callback_data, text_value or None)

    if state == "choose_category":
        return _handle_choose_category(session, text_value or None)

    return _handle_start_state(session, text_value or None)


def _handle_awaiting_location(
    session: ChannelSession, text: str | None, location: dict[str, float] | None
) -> list[str]:
    """Store the location (pin, typed address or skip) and show the summary."""
    draft = session.draft if isinstance(session.draft, dict) else {}

    if location:
        draft["latitude"] = location.get("lat")
        draft["longitude"] = location.get("lng")
        try:
            from reports.geocode import reverse_geocode

            geo_result, status = reverse_geocode(location["lat"], location["lng"])
        except Exception:
            geo_result, status = {}, 0
        if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
            draft["location_text"] = geo_result.get("address", "Location provided")
        else:
            draft["location_text"] = "Location provided"
    elif text:
        if text.strip().lower() in ("skip", "/skip", "no location"):
            draft["location_text"] = ""
        else:
            draft["location_text"] = text.strip()
    else:
        return [
            "Please send your location pin, type an address, or type 'skip'.",
        ]

    session.draft = draft
    session.save(update_fields=["draft", "updated_at"])
    return _show_summary_after_location(session)


def _handle_summary(
    session: ChannelSession, callback_data: str | None, text: str | None = None
) -> list[str]:
    """Handle summary actions: Confirm, Change category or Cancel."""
    action = (callback_data or text or "").strip().lower()
    if action in ("confirm", "yes", "/confirm"):
        return _handle_confirm(session)
    if action in ("change_category", "category", "/category"):
        return _handle_change_category(session)
    if action in ("cancel", "/cancel"):
        return _handle_cancel(session)
    return _re_display_summary(session)


# ── Command handlers ───────────────────────────────────────────────────────

def _handle_start(session: ChannelSession, text: str) -> list[str]:
    """Handle /start, including the one-time account link code."""
    parts = text.split(maxsplit=1)
    code = parts[1].strip().lower() if len(parts) > 1 else ""
    if code:
        return _link_account(session, code)

    replies = [
        "Welcome to CivicConnect Telegram bot!",
        "I can help you report local infrastructure issues and check your report status.",
        "",
        "Main menu:",
        "/new - Create a new report",
        "/status <id> - Check a report's status",
        "/myreports - List your reports",
        "/help - Show this help message",
    ]
    if not _linked_user(session):
        replies.append("")
        replies.append(
            "To create or follow reports, link your account first: "
            "open your profile page on the website and press 'Connect Telegram'."
        )
    session.state = "start"
    session.save(update_fields=["state", "updated_at"])
    return replies


def _linked_user(session: ChannelSession):
    """Return the linked Django user for this chat, or None."""
    from reports.models import ChannelLink

    link = (
        ChannelLink.objects.filter(channel=session.channel, external_id=session.external_id)
        .select_related("user")
        .first()
    )
    return link.user if link else None


def _link_account(session: ChannelSession, code: str) -> list[str]:
    """Consume a one-time link code and connect the chat to its user."""
    from reports.models import ChannelLink, ChannelLinkCode

    code_obj = (
        ChannelLinkCode.objects.filter(
            code=code, used=False, expires_at__gt=timezone.now()
        )
        .select_related("user")
        .first()
    )
    if code_obj is None:
        return [
            "That link code is invalid or has expired.",
            "Generate a new one from your profile page on the website.",
        ]

    ChannelLink.objects.filter(
        channel=session.channel, external_id=session.external_id
    ).exclude(user=code_obj.user).delete()
    ChannelLink.objects.get_or_create(
        user=code_obj.user,
        channel=session.channel,
        external_id=session.external_id,
    )
    code_obj.used = True
    code_obj.save(update_fields=["used"])

    session.state = "start"
    session.save(update_fields=["state", "updated_at"])
    return [
        f"Your Telegram chat is now linked to {code_obj.user.username}. ✅",
        "Use /new to create a report, or /myreports to see your reports.",
    ]


def _handle_new(session: ChannelSession) -> list[str]:
    """Handle /new - start a new report flow."""
    session.state = "awaiting_photo"
    session.draft = {"category": "", "hazards": [], "language": "en", "confidence": 0.35}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [
        "OK, let's create a new report. 📝",
        "Please send a photo of the issue (you can also add a caption).",
        "Or type /cancel to stop.",
    ]


def _handle_status(text: str, session: ChannelSession) -> list[str]:
    """Handle /status <id> — check report status."""
    # Extract report ID from command
    parts = text.strip().split()
    if len(parts) < 2:
        return ["Please provide a report ID: /status <report_id>"]

    report_id = parts[1]

    # Check if user is linked
    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(
            channel="telegram", external_id=session.external_id
        )
    except ChannelLink.DoesNotExist:
        return [
            "Please link your account on the website first. "
            "Use the 'Connect Telegram' button on your profile page."
        ]

    # Fetch the report — only for this user's linked reports
    try:
        from reports.models import Report as ReportModel

        report = ReportModel.objects.get(pk=report_id, citizen=link.user)
    except ReportModel.DoesNotExist:
        return ["Report not found."]

    # Build status reply
    status_label = report.get_status_display()
    created = report.created_at
    if created:
        age = timezone.now() - created
        days = age.days
        hours = age.seconds // 3600
        time_info = f" (created {days}d {hours}h ago)" if days > 0 or hours > 0 else " (just now)"
    else:
        time_info = ""

    replies = [
        f"Report #{report.id}",
        f"Status: {status_label}",
        f"{report.title}",
        f"{time_info}",
        "",
        "Use /myreports to see all your reports, or /new to create another.",
    ]
    return replies


def _handle_myreports(session: ChannelSession) -> list[str]:
    """Handle /myreports — list user's reports."""
    # Check if user is linked
    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(
            channel="telegram", external_id=session.external_id
        )
    except ChannelLink.DoesNotExist:
        return [
            "Please link your account on the website first. "
            "Use the 'Connect Telegram' button on your profile page."
        ]


    reports = Report.objects.filter(citizen=link.user).order_by("-created_at")[:10]

    if not reports:
        return ["You haven't created any reports yet. Use /new to create one."]

    replies = ["Your recent reports (most recent first):"]
    for report in reports:
        status_label = report.get_status_display()
        created = report.created_at
        age_str = ""
        if created:
            age = timezone.now() - created
            days = age.days
            if days > 0:
                age_str = f" {days} day(s) ago"
            else:
                age_str = " just now"
        replies.append(f"Report #{report.id}: {report.title} — {status_label}{age_str}")

    if len(reports) >= 10:
        replies.append(f"... and {Report.objects.filter(citizen=link.user).count() - 10} more")

    replies.append(
        "Use /new to create a new report, or /status <id> to check a specific report."
    )
    return replies


def _handle_cancel(session: ChannelSession) -> list[str]:
    """Handle /cancel - cancel the current flow."""
    session.state = "cancelled"
    session.draft = {}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [
        "Your report creation has been cancelled. 🛑",
        "Type /new to start over, or /myreports to see your existing reports.",
    ]


def _handle_help() -> list[str]:
    """Handle /help — show help text."""
    replies = [
        "CivicConnect Telegram bot help:",
        "",
        "/start — Welcome message and main menu",
        "/new — Start creating a new report",
        "/status <id> — Check a report's status",
        "/myreports — List your reports",
        "/cancel — Cancel current report creation",
        "",
        "To create a report:",
        "1. Send a photo (optionally with a caption describing the issue)",
        "2. Provide a location (pin on map or type an address)",
        "3. Review the auto-generated summary",
        "4. Confirm to submit the report,",
        "   or use 'Change category' to modify",
    ]
    return replies


# ── State flow handlers ────────────────────────────────────────────────────

def _handle_start_state(session: ChannelSession, text: str | None) -> list[str]:
    """Handle inputs when in the START state."""
    if text and text.strip().lower() == "/new":
        return _handle_new(session)
    return _handle_start(session, text or "")


def _handle_awaiting_photo(
    session: ChannelSession, text: str | None, photo_bytes: bytes | None
) -> list[str]:
    """Store an incoming photo (and caption) and ask for the location."""
    import base64

    if not _get_check_chat_rate_limit(session.external_id):
        return [
            "You're sending messages too quickly. Please wait a moment before sending another.",
        ]

    if photo_bytes is not None:
        draft = session.draft if isinstance(session.draft, dict) else {}
        draft["photo_b64"] = base64.b64encode(photo_bytes).decode("ascii")
        if text:
            draft["description"] = text.strip()[:800]
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["state", "draft", "updated_at"])

        replies = ["Great! I received your photo. 📸"]
        if text:
            replies.append(f"Caption noted: {text.strip()[:100]}")
        replies.extend(
            [
                "Where is the issue? You can:",
                "  • Send your current location (Telegram location pin),",
                "  • Type an address or area name, or",
                "  • Type 'skip' to submit without a location.",
            ]
        )
        return replies

    return [
        "I'm waiting for your photo. 📸",
        "Please send a photo of the issue, or type /cancel to stop.",
    ]


def _show_summary_after_location(session: ChannelSession) -> list[str]:
    """Merge AI suggestions into the draft, then show the confirmation summary."""
    from reports.ai.quick_draft import generate_quick_draft

    draft = dict(session.draft or {})

    transcript_parts = []
    if draft.get("description"):
        transcript_parts.append(f"Description: {draft['description']}")
    if draft.get("location_text"):
        transcript_parts.append(f"Location: {draft['location_text']}")
    transcript_text = " ".join(transcript_parts)

    suggestion = {}
    try:
        result = generate_quick_draft(
            transcript=transcript_text,
            lang=draft.get("language", "en"),
        )
        suggestion = result.get("draft") or {}
    except Exception:
        log.exception("Quick draft generation failed")

    for field in ("title", "description", "category", "hazards", "language", "confidence"):
        if not draft.get(field) and suggestion.get(field):
            draft[field] = suggestion[field]

    draft.setdefault("title", "Issue report")
    draft.setdefault("description", transcript_text or "No description provided")
    draft.setdefault("category", "other")
    draft.setdefault("hazards", [])
    draft.setdefault("language", "en")
    draft.setdefault("confidence", 0.35)

    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _summary_replies(draft: dict) -> list[str]:
    """Return the summary text plus the available actions."""
    return [
        "Here's a summary of your report for review: 📋",
        _format_summary_for_display(draft),
        "",
        "Please confirm the details are correct:",
        "  Confirm - Submit this report",
        "  Change category - Modify the category",
        "  Cancel - Stop and discard",
    ]


def _re_display_summary(session: ChannelSession) -> list[str]:
    """Show the stored summary again after an unknown action."""
    draft = session.draft if isinstance(session.draft, dict) else {}
    return _summary_replies(draft)


def _handle_change_category(session: ChannelSession) -> list[str]:
    """Switch to the category picker."""
    session.state = "choose_category"
    session.save(update_fields=["state", "updated_at"])
    lines = ["Choose a category by replying with its code:"]
    lines.extend(f"  {code} - {label}" for code, label in Report.CATEGORIES)
    return lines


def _handle_choose_category(session: ChannelSession, text: str | None) -> list[str]:
    """Apply the chosen category and return to the summary."""
    value = (text or "").strip().lower()
    valid = {code: label for code, label in Report.CATEGORIES}
    if value not in valid:
        return ["Unknown category. Reply with one of: " + ", ".join(valid)]

    draft = dict(session.draft or {})
    draft["category"] = value
    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _handle_confirm(session: ChannelSession) -> list[str]:
    """Create exactly one report from the confirmed draft."""
    import base64

    from django.conf import settings

    from reports import privacy_blur, services
    from reports.uploads import make_thumbnail, validate_and_clean_image

    user = _linked_user(session)
    if user is None:
        return [
            "Please link your account first: open your profile page on the "
            "website and press 'Connect Telegram'.",
        ]
    if not _get_check_user_daily_report_limit(user.id):
        return ["You have reached the limit of 5 reports per day. Please try again tomorrow."]

    draft = dict(session.draft or {})
    photo_b64 = draft.pop("photo_b64", "")
    if not photo_b64:
        return ["No photo stored for this report. Type /new to start again."]

    try:
        photo_data = base64.b64decode(photo_b64)
    except (ValueError, TypeError):
        return ["The stored photo is damaged. Type /new to start again."]

    from django.core.files.uploadedfile import SimpleUploadedFile

    cleaned, _gps_hint, upload_error = validate_and_clean_image(
        SimpleUploadedFile("telegram.jpg", photo_data, content_type="image/jpeg")
    )
    if upload_error:
        return [f"That photo could not be used: {upload_error}", "Type /new to try again."]

    report = Report(
        citizen=user,
        title=str(draft.get("title") or "Issue report")[:160],
        description=str(draft.get("description") or "No description provided"),
        category=draft.get("category") if draft.get("category") in dict(Report.CATEGORIES) else "other",
        latitude=draft.get("latitude"),
        longitude=draft.get("longitude"),
        address=str(draft.get("location_text") or "")[:255],
    )
    if cleaned:
        report.image.save(cleaned.name, cleaned, save=False)

    image_bytes = None
    if cleaned:
        try:
            cleaned.seek(0)
            image_bytes = cleaned.read()
            cleaned.seek(0)
        except (OSError, ValueError):
            image_bytes = None
    analysis = services.analyze_for_report(
        report, image_bytes=image_bytes, image_mime_type="image/jpeg"
    )
    services.apply_analysis(report, analysis)
    services.persist_new_report(
        report, actor=user, analysis=analysis, note="Report submitted via Telegram"
    )

    if cleaned:
        thumb = make_thumbnail(report.image)
        if thumb:
            report.image_thumb.save(f"thumb_{report.pk}.jpg", thumb, save=True)
        privacy_blur.schedule_public_image(report.pk)

    session.state = "start"
    session.draft = {}
    session.save(update_fields=["state", "draft", "updated_at"])

    site_url = getattr(settings, "SITE_URL", "").rstrip("/")
    replies = [
        f"Your report was submitted. ✅ Ticket #{report.id}",
        f"Status: {report.get_status_display()}",
    ]
    if site_url:
        replies.append(f"Track it here: {site_url}/reports/{report.id}/")
    replies.append("Type /new to create another report.")
    return replies


def _format_summary_for_display(draft: dict) -> str:
    """Format a report dict into a human-readable summary for the Telegram user."""
    title = draft.get("title", "")[:80]
    description = draft.get("description", "")[:200]
    category = draft.get("category", "other")
    hazards = draft.get("hazards", [])
    hazards_str = ", ".join(hazards[:3]) if hazards else "—"
    language = draft.get("language", "en")
    confidence = draft.get("confidence", 0.0)

    lines = [
        f"Title: {title}",
        f"Description: {description}",
        f"Category: {category}",
        f"Hazards: {hazards_str}",
        f"Language: {language}",
        f"Confidence: {confidence:.2f}",
    ]
    return "\n".join(lines)


def _get_extract_callback_query(update: dict[str, Any]) -> dict[str, Any] | None:
    """Extract callback_query from a Telegram update dict."""
    from reports.channels.telegram import extract_callback_query

    return extract_callback_query(update)


# ── Webhook entry point ────────────────────────────────────────────────────

def process_webhook_update(update: dict[str, Any]) -> list[str]:
    """Process one Telegram update through the core state machine.

    Duplicate ``update_id`` filtering happens in the webhook view, before
    this function is called.
    """
    user_id = _get_extract_user_id(update)
    chat_id = _get_extract_chat_id(update)

    message = _get_extract_message(update)
    text = message.get("text") if message else None
    caption = _get_extract_caption(update)
    photo_list = _get_extract_photo(update)
    location = _get_extract_location(update)
    callback_query = _get_extract_callback_query(update)
    callback_data = _get_extract_callback_data(update) if callback_query else None

    photo_bytes = None
    if photo_list:
        largest = photo_list[-1]
        file_id = largest.get("file_id")
        if file_id:
            photo_bytes = _get_download_photo(file_id, largest.get("file_size", 0))

    external_id = chat_id or user_id or "unknown"

    return handle_incoming(
        channel="telegram",
        external_id=str(external_id),
        text=text or caption,
        photo_bytes=photo_bytes,
        location=location,
        callback_data=callback_data,
    )
