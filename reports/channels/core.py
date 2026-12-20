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

import json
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
    from reports.channels.models import ChannelSession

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
    session, created = ChannelSession.objects.get_or_create(
        channel=channel,
        external_id=external_id,
        defaults={
            "state": "start",
            "draft": "{}",
        },
    )

    # Ensure we're working with the latest state
    session.refresh_from_db()
    state = session.state
    draft_json = session.draft or "{}"
    draft = json.loads(draft_json) if draft_json else {}

    replies: list[str] = []

    # ── Dispatch by current state ──────────────────────────────────────
    if state == "cancelled":
        # Flow already cancelled; ignore further input
        return ["Your request has been cancelled. Type /new to start over."]

    # Extract update fields lazily (import inside to avoid circular imports)

    # ── /start command ──────────────────────────────────────────────
    if text and text.strip().lower() == "/start":
        return _handle_start(session, text)

    # ── /new command ──────────────────────────────────────────────
    if text and text.strip().lower() == "/new":
        return _handle_new(session)

    # ── /status command ─────────────────────────────────────────────
    if text and text.strip().lower().startswith("/status"):
        return _handle_status(text, session)

    # ── /myreports command ──────────────────────────────────────────
    if text and text.strip().lower() == "/myreports":
        return _handle_myreports(session)

    # ── /cancel command ─────────────────────────────────────────────
    if text and text.strip().lower() == "/cancel":
        return _handle_cancel(session)

    # ── /help command ───────────────────────────────────────────────
    if text and text.strip().lower() == "/help":
        return _handle_help()

    # ── State-specific handling ──────────────────────────────────────
    if state == "start":
        return _handle_start_state(session, text)

    if state == "awaiting_photo":
        return _handle_awaiting_photo(session, text, photo_bytes)

    if state == "awaiting_caption":
        return _handle_awaiting_caption(session, text)

    if state == "awaiting_location":
        return _handle_awaiting_location(session, text, location)

    if state == "awaiting_location":
        # Location received after photo+caption; store and show summary
        return _handle_awaiting_location(session, location)

    if state == "summary":
        return _handle_summary(session, callback_data)

    # Fallback
    return ["I didn't understand that. Type /help for available commands."]


def _handle_awaiting_location(session: ChannelSession, location: Optional[Dict[str, float]]) -> List[str]:
    """Handle input when waiting for location after photo+caption."""
    return _handle_location_received(session, location)


def _handle_summary(
    session: ChannelSession, callback_data: Optional[str]
) -> List[str]:
    """Handle summary state — button presses (Confirm, Change category, Cancel)."""
    if callback_data == "confirm":
        return _handle_confirm(session)
    elif callback_data == "change_category":
        return _handle_change_category(session)
    elif callback_data == "cancel":
        return _handle_cancel(session)
    else:
        # Unknown button, redisplay summary
        return _re_display_summary(session)


# ── Command handlers ───────────────────────────────────────────────────────

def _handle_start(session: ChannelSession, text: str) -> list[str]:
    """Handle /start — greet and show main menu."""
    chat_id = session.external_id
    replies = [
        "Welcome to CivicConnect Telegram bot! 👋",
        "I can help you report local infrastructure issues and check your report status.",
        "",
        "Main menu:",
        "/new — Create a new report",
        "/status <id> — Check a report's status",
        "/myreports — List your reports",
        "/help — Show this help message",
    ]
    # Update session state
    session.state = "start"
    session.save(update_fields=["state", "updated_at"])
    return replies


def _handle_new(session: ChannelSession) -> list[str]:
    """Handle /new — start a new report flow."""
    # Reset session state for new report
    session.state = "awaiting_photo"
    session.draft = json.dumps(
        {
            "category": "",
            "hazards": [],
            "language": "en",
            "confidence": 0.35,
        }
    )
    session.save(update_fields=["state", "draft", "updated_at"])

    replies = [
        "OK, let's create a new report. 📝",
        "Please send a photo of the issue (you can also add a caption).",
        "Or type /cancel to stop.",
    ]
    return replies


def _handle_status(text: str, session: ChannelSession) -> list[str]:
    """Handle /status <id> — check report status."""
    # Extract report ID from command
    parts = text.strip().split()
    if len(parts) < 2:
        return ["Please provide a report ID: /status <report_id>"]

    report_id = parts[1]

    # Check if user is linked
    try:
        from reports.channels.models import ChannelLink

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
        from reports.channels.models import ChannelLink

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
    """Handle /cancel — cancel current flow."""
    session.state = "cancelled"
    session.draft = json.dumps({})
    session.save(update_fields=["state", "draft", "updated_at"])

    replies = [
        "Your report creation has been cancelled. 🛑",
        "Type /new to start over, or /myreports to see your existing reports.",
    ]
    return replies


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
    """Handle input when waiting for a photo."""

    # Check chat rate limit
    chat_id = session.external_id
    if not _get_check_chat_rate_limit(chat_id):
        return [
            "You're sending messages too quickly. Please wait a moment before sending another.",
        ]

    if photo_bytes is not None:
        # Photo received — check size already done in download_photo
        # Store photo reference and ask for caption/location
        session.state = "awaiting_caption"
        session.draft = json.dumps(
            {
                "category": session.draft.get("category", "other"),
                "hazards": session.draft.get("hazards", []),
                "language": session.draft.get("language", "en"),
                "confidence": session.draft.get("confidence", 0.35),
            }
        )
        session.save(update_fields=["state", "draft", "updated_at"])

        # If there's already text (caption-like), use it
        caption = ""
        if text:
            caption = text.strip()

        replies = [
            "Great! I received your photo. 📸",
        ]
        if caption:
            replies.append(f"Caption noted: {caption[:100]}")
            # Store caption in draft
            draft = session.draft or {}
            draft["description"] = caption
            session.draft = json.dumps(draft)
            session.save(update_fields=["draft", "updated_at"])

        replies.append(
            "Would you like to add a location? You can:"
        )
        replies.append("  • Send your current location (Telegram location pin), or")
        replies.append("  • Type an address or area name (e.g. 'Main Street, downtown')")
        replies.append(
            "  • Or skip this step and submit without a location."
        )
        return replies
    else:
        # No photo received; check if it's a text command
        if text and text.strip().lower() == "/cancel":
            return _handle_cancel(session)
        if text and text.strip().lower() == "/new":
            return _handle_new(session)
        # Still waiting for photo
        return [
            "I'm waiting for your photo. 📸",
            "Please send a photo of the issue, or type /cancel to stop.",
        ]


def _handle_awaiting_caption(
    session: ChannelSession, text: str | None, photo_bytes: bytes | None = None
) -> list[str]:
    """Handle input when waiting for a caption or location."""
    # If we have photo_bytes from the update, this is actually a location
    if photo_bytes is not None and text is None:
        # This case shouldn't normally happen; photo was already handled
        # But treat as: user sent location after photo
        return _handle_location_received(session, location={"lat": 0, "lng": 0})  # placeholder

    if text is None:
        # Nothing received, keep waiting
        return [
            "I'm waiting for your caption or location. 📍",
            "You can send a location pin, type an address, or /cancel to stop.",
        ]

    text_lower = text.strip().lower()

    # Check for /cancel
    if text_lower == "/cancel":
        return _handle_cancel(session)

    # Check for /new
    if text_lower == "/new":
        return _handle_new(session)

    # Could be an address/location text
    # Try to geocode it
    from reports.geocode import reverse_geocode

    geo_result, status = reverse_geocode(text.strip())

    if status == 200 and geo_result.get("success"):
        # Geocoding succeeded — store location in draft
        state_data = session.draft or {}
        state_data["location_text"] = text.strip()
        # The geo_result has "address" and "state" but we need lat/lng
        # Store the formatted address
        address = geo_result.get("address", text.strip())
        state_data["location_text"] = address
        # We'll use the geocoded info; for lat/lng we need to store what we have
        session.draft = json.dumps(state_data)
        session.save(update_fields=["draft", "updated_at"])

        # Now ask about hazards/category or show summary
        return _show_summary_after_location(session)
    else:
        # Geocoding failed — ask user to try again or skip
        replies = [
            "I wasn't able to geocode that address. 🤔",
            "Would you like to:",
        ]
        replies.append("  • Type a different address or area name")
        replies.append("  • Skip location and submit without it")
        replies.append("  • /cancel to stop")
        return replies


def _handle_location_received(
    session: ChannelSession, location: dict[str, float]
) -> list[str]:
    """Handle location received after photo."""
    state_data = session.draft or {}
    state_data["latitude"] = location.get("lat")
    state_data["longitude"] = location.get("lng")
    # Try reverse geocode for a friendly address
    from reports.geocode import reverse_geocode

    geo_result, status = reverse_geocode(location["lat"], location["lng"])
    if status == 200 and geo_result.get("success"):
        address = geo_result.get("address", "Unknown location")
        state_data["location_text"] = address
    else:
        state_data["location_text"] = "Location provided"

    session.draft = json.dumps(state_data)
    session.save(update_fields=["draft", "updated_at"])

    return _show_summary_after_location(session)


def _show_summary_after_location(session: ChannelSession) -> list[str]:
    """Show summary after location is provided — build draft and display summary."""
    from reports.ai.quick_draft import generate_quick_draft

    state_data = session.draft or {}

    # Extract data from draft
    transcript = state_data.get("location_text", "") or ""
    # We need a transcript from the original description if available
    description = state_data.get("description", "")

    # Build transcript from what we have
    transcript_parts = []
    if description:
        transcript_parts.append(f"Description: {description}")
    if transcript:
        transcript_parts.append(f"Location: {transcript}")

    transcript_text = " ".join(transcript_parts) if transcript_parts else ""

    # Generate quick draft
    try:
        result = generate_quick_draft(
            transcript=transcript_text,
            image_bytes=None,  # photo already processed earlier
            lang=state_data.get("language", "en"),
        )
        draft = result.get("draft", {})

        # Ensure we have required fields
        if not draft.get("title"):
            draft["title"] = state_data.get("title", "Issue report")
        if not draft.get("description"):
            draft["description"] = transcript_text or "No description provided"
        if not draft.get("category"):
            draft["category"] = state_data.get("category", "other")
        if not draft.get("hazards"):
            draft["hazards"] = state_data.get("hazards", [])
        if not draft.get("language"):
            draft["language"] = state_data.get("language", "en")
        draft["confidence"] = draft.get("confidence", 0.35)

        # Store final draft
        session.draft = json.dumps(draft)
        session.save(update_fields=["draft", "updated_at"])

        # Build summary display
        summary = _format_summary_for_display(draft)

        replies = [
            "Here's a summary of your report for review: 📋",
            summary,
            "",
            "Please confirm the details are correct:",
        ]

        # Add action buttons
        replies.append("  Confirm — Submit this report")
        replies.append("  Change category — Modify the category")
        replies.append("  Cancel — Stop and discard")

        return replies

    except Exception:
        log.exception("Quick draft generation failed")
        # Fallback: manual summary
        draft = state_data or {}
        title = draft.get("title", "Issue report")
        description = draft.get("description", "")
        category = draft.get("category", "other")
        hazards = draft.get("hazards", [])
        language = draft.get("language", "en")

        summary = f"Title: {title}\nDescription: {description[:200]}\nCategory: {category}"
        if hazards:
            summary += f"\nHazards: {', '.join(hazards[:3])}"

        replies = [
            "Here's a summary of your report for review: 📋",
            summary,
            "",
            "Please confirm the details are correct:",
        ]
        replies.append("  Confirm — Submit this report")
        replies.append("  Change category — Modify the category")
        replies.append("  Cancel — Stop and discard")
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


# ── Webhook entry point ────────────────────────────────────────────────────

def process_webhook_update(
    update: dict[str, Any],
) -> list[str]:
    """Process a raw Telegram update dict through the core state machine.

    This is the entry point from the webhook view. It parses the update,
    extracts relevant fields, and passes them to handle_incoming.

    Returns a list of reply texts (may be empty if the update was handled
    without sending replies, e.g. pure acknowledgment).
    """
    from reports.channels.telegram import (
        extract_update_id,
    )

    # Extract update_id for duplicate detection
    update_id = extract_update_id(update)
    if update_id is not None:
        from django.core.cache import cache

        cache_key = f"telegram:update_id:{update_id}"
        already_seen = cache.get(cache_key)
        if already_seen:
            # Duplicate update_id — ignore completely
            return []
        cache.set(cache_key, True, 24 * 60 * 60)  # 1 day

    # Extract user identity
    user_id = _get_extract_user_id(update)
    chat_id = _get_extract_chat_id(update)

    # Extract message fields
    message = _get_extract_message(update)
    text = message.get("text") if message else None
    photo_list = _get_extract_photo(update)
    caption = _get_extract_caption(update)
    location = _get_extract_location(update)
    callback_query = _get_extract_callback_query(update)
    callback_data = _get_extract_callback_data(update) if callback_query else None

    # Extract photo bytes if present (we need to download them)
    photo_bytes = None
    if photo_list:
        # Get the largest photo (last in the list)
        file_id = photo_list[-1].get("file_id")
        file_size = photo_list[-1].get("file_size", 0)
        if file_id:
            photo_bytes = _get_download_photo(file_id, file_size)

    # Extract the external_id (chat_id) from the message
    external_id = chat_id or user_id or "unknown"

    # Pass through the core state machine
    replies = handle_incoming(
        channel="telegram",
        external_id=str(external_id),
        text=text,
        photo_bytes=photo_bytes,
        location=location,
        callback_data=callback_data,
    )

    return replies
