"""Core conversation state machine for the Telegram bot.

This module implements ``handle_incoming`` — the only public function that
upstream code (views, webhook) calls.  It never imports Telegram-specific
code — the adapter handles all Telegram specifics.  Imports from
``reports.channels.telegram`` are done lazily inside functions to avoid
circular import issues at module load time.

Conversation flow:
  • /start       → greet, show main menu
  • /new         → start new report flow (photo or plain)
  • /status [id] → show report status (own reports only)
  • /myreports   → list user's reports
  • /cancel      → cancel current flow
  • /help        → show help text

For /new or a plain photo:
  1. Receive photo (and optional caption); every photo is kept
  2. Check every photo with AI as soon as it arrives; an unrelated or
     unclear photo is refused with an explanation
  3. Ask for a location: a pin, or a typed address that is verified by
     geocoding (never guessed); keep asking until one is valid
  4. Build draft using quick-draft logic
  5. Show summary with buttons: Confirm / Change category / Cancel
  6. On Confirm, create report via services.persist_new_report (identical
     triage/duplicates/audit to website)
  7. Reply with ticket number and web link using SITE_URL

States:
  STATE_START             - welcome / main menu
  STATE_AWAITING_PHOTO    - waiting for photo or /new command
  STATE_AWAITING_CAPTION  - received photo, waiting for optional caption
  STATE_AWAITING_LOCATION - received photo+caption, asking for location
  STATE_SUMMARY           - showing summary with action buttons
  STATE_CANCELLED         - flow terminated
"""
from __future__ import annotations

import logging
from typing import Any

from django.utils import timezone

from reports.constants import match_state
from reports.models import ChannelSession, Report, ReportPhoto
from reports.validation import LocationRequired, parse_coordinates

log = logging.getLogger(__name__)

EXIF_CONFIRM_YES = "exif_confirm_yes"
EXIF_CONFIRM_NO = "exif_confirm_no"
PENDING_EXIF_KEYS = (
    "pending_exif_latitude",
    "pending_exif_longitude",
    "pending_exif_address",
    "pending_exif_state",
)


def _clear_pending_exif(draft):
    for key in PENDING_EXIF_KEYS:
        draft.pop(key, None)


def reply_markup_for_session(channel: str, external_id: str):
    """Return inline confirmation buttons while waiting for an EXIF location."""
    session = ChannelSession.objects.filter(channel=channel, external_id=external_id).first()
    if not session or session.state != "awaiting_location_confirm":
        return None
    draft = session.draft if isinstance(session.draft, dict) else {}
    if draft.get("pending_exif_latitude") is None or draft.get("pending_exif_longitude") is None:
        return None
    return {
        "inline_keyboard": [
            [
                {"text": "Yes, use this", "callback_data": EXIF_CONFIRM_YES},
                {"text": "No, send location", "callback_data": EXIF_CONFIRM_NO},
            ]
        ]
    }


def _draft_photo_entries(draft):
    """Return stored base64 photos (new list format or legacy single photo)."""
    photos = draft.get("photos_b64")
    if isinstance(photos, list):
        entries = [item for item in photos if isinstance(item, str) and item]
        if entries:
            return entries
    legacy = draft.get("photo_b64")
    if isinstance(legacy, str) and legacy:
        return [legacy]
    return []


def _store_photos(draft, entries):
    draft["photos_b64"] = list(entries)
    if entries:
        draft["photo_b64"] = entries[0]
    else:
        draft.pop("photo_b64", None)


def _decode_photo_entries(entries):
    """Decode base64 photos; return ``(bytes_list, error)``."""
    import base64

    decoded = []
    for entry in entries:
        try:
            data = base64.b64decode(entry)
        except (ValueError, TypeError):
            return None, "damaged"
        if not data:
            return None, "damaged"
        decoded.append(data)
    return decoded, None


def _draft_has_valid_location(draft):
    try:
        parse_coordinates(draft.get("latitude"), draft.get("longitude"))
    except LocationRequired:
        return False
    return True


def _photo_gps_hint(photo_bytes):
    """Return validated EXIF ``(lat, lon)`` from raw photo bytes, or ``None``."""
    if not photo_bytes:
        return None
    from django.core.files.uploadedfile import SimpleUploadedFile

    from reports.uploads import extract_gps_hint

    try:
        hint = extract_gps_hint(
            SimpleUploadedFile("telegram_photo.jpg", photo_bytes, content_type="image/jpeg")
        )
    except Exception:
        return None
    if not hint:
        return None
    try:
        return parse_coordinates(hint[0], hint[1])
    except LocationRequired:
        return None


def _draft_photo_gps(draft):
    """Return the first valid EXIF GPS pair among the draft's photos."""
    entries = _draft_photo_entries(draft)
    if not entries:
        return None
    photos, decode_error = _decode_photo_entries(entries)
    if decode_error or not photos:
        return None
    for photo_bytes in photos:
        coords = _photo_gps_hint(photo_bytes)
        if coords:
            return coords
    return None


def _offer_exif_location(session: ChannelSession, draft: dict, coords):
    """Ask the resident to confirm a photo-EXIF location before using it."""
    lat, lon = coords
    try:
        from reports.geocode import reverse_geocode

        geo_result, status = reverse_geocode(lat, lon)
    except Exception:
        geo_result, status = {}, 0
    if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
        address = str(geo_result.get("address") or f"{lat:.6f}, {lon:.6f}")[:255]
        state_code = str(geo_result.get("state") or "")
    else:
        address = f"{lat:.6f}, {lon:.6f}"
        state_code = ""
    draft["pending_exif_latitude"] = lat
    draft["pending_exif_longitude"] = lon
    draft["pending_exif_address"] = address
    draft["pending_exif_state"] = state_code
    session.draft = draft
    session.state = "awaiting_location_confirm"
    session.save(update_fields=["draft", "state", "updated_at"])
    return [
        f"Your photo includes GPS coordinates near: {address}",
        "Should I use this photo location?",
        "  Yes, use this - Use the photo location",
        "  No, send location - Send a pin or type the address",
    ]


def _offer_exif_if_available(session: ChannelSession, draft: dict):
    coords = _draft_photo_gps(draft)
    if not coords:
        return None
    return _offer_exif_location(session, draft, coords)


def _handle_location_confirm(
    session: ChannelSession,
    callback_data: str | None = None,
    text: str | None = None,
    location: dict[str, float] | None = None,
    photo_bytes: bytes | None = None,
) -> list[str]:
    """Apply or reject a photo-EXIF location after explicit confirmation."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}

    if photo_bytes is not None:
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return _handle_awaiting_location(session, text, None, photo_bytes=photo_bytes)

    if location is not None:
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return _handle_awaiting_location(session, text, location)

    action = (callback_data or text or "").strip().lower()
    if action in (EXIF_CONFIRM_YES, "yes", "yes, use this", "use this", "use_this"):
        try:
            lat, lon = parse_coordinates(
                draft.get("pending_exif_latitude"),
                draft.get("pending_exif_longitude"),
            )
        except LocationRequired:
            _clear_pending_exif(draft)
            session.draft = draft
            session.state = "awaiting_location"
            session.save(update_fields=["draft", "state", "updated_at"])
            return [
                "That photo location is not valid. Please send your location pin or type "
                "the full address."
            ]
        address = str(draft.get("pending_exif_address") or f"{lat:.6f}, {lon:.6f}")[:255]
        state_code = str(draft.get("pending_exif_state") or "").strip()
        _clear_pending_exif(draft)
        draft["latitude"] = lat
        draft["longitude"] = lon
        draft["location_text"] = address
        if state_code:
            draft["state"] = state_code
        draft["location_source"] = "exif_confirmed"
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        return _show_summary_after_location(session)

    if action in (EXIF_CONFIRM_NO, "no", "no, send location", "send location", "send_location"):
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [
            "Okay, I won't use the photo location. Please send your location pin, or "
            "type the full address and I will verify it."
        ]

    if text:
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return _handle_awaiting_location(session, text, None)

    if draft.get("pending_exif_latitude") is not None:
        address = draft.get("pending_exif_address") or "the photo location"
        return [
            f"Your photo includes GPS coordinates near: {address}",
            "Should I use this photo location?",
            "  Yes, use this - Use the photo location",
            "  No, send location - Send a pin or type the address",
        ]

    session.draft = draft
    session.state = "awaiting_location"
    session.save(update_fields=["draft", "state", "updated_at"])
    return ["Please send your location pin, or type the full address and I will verify it."]


def _photos_already_checked(draft, count):
    if draft.get("image_check") != "match":
        return False
    results = draft.get("photo_results")
    if not isinstance(results, list) or len(results) != count:
        return False
    return all(result == "match" for result in results)


def _merge_suggestion(draft, suggestion):
    """Apply an AI draft to the session draft after every photo matched."""
    for field in ("title", "description", "hazards"):
        value = suggestion.get(field)
        if value not in (None, "", []):
            draft[field] = value
    if suggestion.get("category") and not draft.get("category_user_set"):
        draft["category"] = suggestion["category"]
    if suggestion.get("confidence") is not None:
        draft["confidence"] = suggestion["confidence"]


def _transcript_for_draft(draft):
    parts = []
    if draft.get("description"):
        parts.append(f"Description: {draft['description']}")
    if draft.get("location_text"):
        parts.append(f"Location: {draft['location_text']}")
    return " ".join(parts)


def _run_photo_check(session: ChannelSession) -> tuple[bool, list[str]]:
    """Check every stored photo with AI and update the draft.

    Returns ``(ok, replies)``. When ``ok`` is False no fallback title or
    category is written, the draft and photos are kept, and ``replies`` tells
    the resident what to send next.
    """
    from reports.ai.quick_draft import generate_quick_draft

    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    entries = _draft_photo_entries(draft)
    if not entries:
        return True, []
    photos, decode_error = _decode_photo_entries(entries)
    if decode_error:
        draft.pop("image_check", None)
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        return False, ["The stored photo is damaged. Please send the photo again."]

    try:
        result = generate_quick_draft(
            transcript=_transcript_for_draft(draft),
            image_bytes_list=photos,
            lang=draft.get("language", "en"),
        )
    except Exception:
        log.exception("Quick draft generation failed")
        result = {
            "draft": {},
            "image_check": "error",
            "retry": True,
            "message": (
                "AI could not check the photo right now. Your draft and photo were "
                "kept. Please try again."
            ),
        }

    image_check = result.get("image_check")
    if result.get("retry") or image_check not in ("match", "mismatch", "unclear"):
        image_check = "error"

    if image_check == "match":
        _merge_suggestion(draft, result.get("draft") or {})
        draft["image_check"] = "match"
        draft["photo_results"] = result.get("photo_results") or ["match"] * len(photos)
        draft.pop("failed_index", None)
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        return True, []

    draft["image_check"] = image_check
    if image_check in ("mismatch", "unclear"):
        draft["failed_index"] = result.get("failed_index")
    session.draft = draft
    session.save(update_fields=["draft", "updated_at"])

    failed = (result.get("failed_index") or 0) + 1
    if image_check == "mismatch":
        message = result.get("message") or (
            f"Photo {failed} does not show a public infrastructure problem. "
            "Please send another photo."
        )
        return False, [message, "Please send another photo. Your draft was kept."]
    if image_check == "unclear":
        message = result.get("message") or (
            f"Photo {failed} is unclear. Please send a clearer photo of the issue."
        )
        return False, [message, "Please send another photo. Your draft was kept."]
    message = result.get("message") or (
        "AI could not check the photo right now. Your draft and photo were kept. "
        "Please try again."
    )
    return False, [message, "Reply 'retry' to check the photo again, or send another photo."]


def _reset_if_needed(channel: str) -> None:
    """Reset any sessions for this channel older than 24 hours."""
    _reset_old_sessions(channel)


def _reset_old_sessions(channel: str, older_than_hours: int = 24) -> int:
    """Reset ChannelSession entries older than *older_than_hours* for *channel*.

    Returns the number of sessions reset.
    """
    from reports.models import ChannelSession

    cutoff = timezone.now() - timezone.timedelta(hours=older_than_hours)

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

    if not _get_check_chat_rate_limit(session.external_id):
        return [
            "You're sending messages too quickly. Please wait a moment before sending another.",
        ]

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
    if state == "awaiting_state":
        return _handle_awaiting_state(session, text_value or None)

    if state == "awaiting_photo":
        return _handle_awaiting_photo(session, text_value or None, photo_bytes)

    if state == "awaiting_location":
        return _handle_awaiting_location(
            session, text_value or None, location, photo_bytes=photo_bytes
        )

    if state == "awaiting_location_confirm":
        return _handle_location_confirm(
            session,
            callback_data=callback_data,
            text=text_value or None,
            location=location,
            photo_bytes=photo_bytes,
        )

    if state == "summary":
        return _handle_summary(session, callback_data, text_value or None)

    if state == "choose_category":
        return _handle_choose_category(session, text_value or None)

    return _handle_start_state(session, text_value or None)


def _handle_awaiting_location(
    session: ChannelSession,
    text: str | None,
    location: dict[str, float] | None,
    photo_bytes: bytes | None = None,
) -> list[str]:
    """Collect a verified location: a pin or a typed address that geocodes."""
    import base64

    draft = dict(session.draft) if isinstance(session.draft, dict) else {}

    if photo_bytes is not None:
        encoded = base64.b64encode(photo_bytes).decode("ascii")
        entries = _draft_photo_entries(draft)
        if draft.get("image_check") in ("mismatch", "unclear"):
            failed_index = draft.get("failed_index")
            if isinstance(failed_index, int) and 0 <= failed_index < len(entries):
                entries[failed_index] = encoded
            else:
                entries.append(encoded)
            draft.pop("failed_index", None)
        else:
            entries.append(encoded)
        _store_photos(draft, entries)
        draft.pop("image_check", None)
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        ok, replies = _run_photo_check(session)
        if not ok:
            session.state = (
                "awaiting_photo"
                if session.draft.get("image_check") in ("mismatch", "unclear")
                else "awaiting_location"
            )
            session.save(update_fields=["state", "updated_at"])
            return replies
        if _draft_has_valid_location(session.draft):
            session.state = "awaiting_location"
            session.save(update_fields=["state", "updated_at"])
            return _show_summary_after_location(session)
        exif_replies = _offer_exif_if_available(session, dict(session.draft or {}))
        if exif_replies:
            return exif_replies
        return [
            "Photo received.",
            "Now send your location pin, or type the full address and I will verify it.",
        ]

    if location:
        try:
            lat, lon = parse_coordinates(location.get("lat"), location.get("lng"))
        except LocationRequired as exc:
            return [
                str(exc),
                "Please send your location pin, or type the full address and I will verify it.",
            ]
        _clear_pending_exif(draft)
        draft["latitude"] = lat
        draft["longitude"] = lon
        draft["location_source"] = "pin"
        # A new pin invalidates any state kept from an earlier location.
        draft.pop("state", None)
        try:
            from reports.geocode import reverse_geocode

            geo_result, status = reverse_geocode(lat, lon)
        except Exception:
            geo_result, status = {}, 0
        if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
            draft["location_text"] = geo_result.get("address") or "Location provided"
            if geo_result.get("state"):
                draft["state"] = geo_result["state"]
        else:
            draft["location_text"] = "Location provided"
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        return _show_summary_after_location(session)

    if text:
        lowered = text.strip().lower()
        if lowered in ("retry", "try again"):
            if _draft_photo_entries(draft):
                ok, replies = _run_photo_check(session)
                if not ok:
                    return replies
            if _draft_has_valid_location(session.draft):
                return _show_summary_after_location(session)
            exif_replies = _offer_exif_if_available(session, dict(session.draft or {}))
            if exif_replies:
                return exif_replies
            return [
                "Please send your location pin, or type the full address and I will "
                "verify it, before retrying."
            ]
        if lowered in ("skip", "/skip", "no location"):
            return [
                "A location is required before a report can be submitted. "
                "Please send your exact location pin, or type the full address."
            ]
        # A typed address is accepted only after it geocodes to real
        # coordinates. If it cannot be found, ask again - never guess.
        try:
            from reports.geocode import geocode_address

            geo_result, status = geocode_address(text)
        except Exception:
            geo_result, status = {}, 0
        if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
            try:
                lat, lon = parse_coordinates(
                    geo_result.get("latitude"), geo_result.get("longitude")
                )
            except LocationRequired:
                lat = lon = None
            if lat is not None:
                _clear_pending_exif(draft)
                draft["latitude"] = lat
                draft["longitude"] = lon
                draft["location_source"] = "typed_address"
                draft["location_text"] = str(geo_result.get("address") or text.strip())[:255]
                if geo_result.get("state"):
                    draft["state"] = geo_result["state"]
                session.draft = draft
                session.save(update_fields=["draft", "updated_at"])
                return _show_summary_after_location(session)
        if status == 404:
            return [
                "I could not find that address. Please send a more specific address or "
                "landmark, or send your location pin."
            ]
        return [
            "I could not verify that address right now. Please try again, or send "
            "your location pin."
        ]

    return [
        "Please send your location pin, or type the full address and I will verify it.",
    ]


def _handle_awaiting_state(session: ChannelSession, text: str | None) -> list[str]:
    """Store the state the user typed, then show the summary again."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    code = match_state(text)
    if not code:
        return [
            "Which state is this issue in? Reply with a state name or code, "
            "for example UP or Uttar Pradesh.",
            "Type /cancel to stop.",
        ]
    draft["state"] = code
    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _handle_summary(
    session: ChannelSession, callback_data: str | None, text: str | None = None
) -> list[str]:
    """Handle summary actions: Confirm, Change category or Cancel."""
    action = (callback_data or text or "").strip().lower()
    if action in ("confirm", "yes", "/confirm"):
        return _handle_confirm(session)
    if action in ("retry", "try again"):
        return _show_summary_after_location(session)
    if action in ("change_category", "category", "/category"):
        return _handle_change_category(session)
    if action in ("cancel", "/cancel"):
        return _handle_cancel(session)
    return _re_display_summary(session)


def _handle_start(session: ChannelSession, text: str) -> list[str]:
    """Handle /start, including the one-time account link code."""
    parts = text.split(maxsplit=1)
    code = parts[1].strip().lower() if len(parts) > 1 else ""
    if code:
        return _link_account(session, code)

    replies = [
        "Welcome to CivicConnect Telegram bot!",
        "I can help you report local infrastructure issues and check your report status.",
        "Main menu:",
        "/new - Create a new report",
        "/status <id> - Check a report's status",
        "/myreports - List your reports",
        "/help - Show this help message",
    ]
    if not _linked_user(session):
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
    if not report_id.isdigit():
        return ["Please provide a numeric report ID: /status <report_id>"]

    # Check if user is linked
    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(
            channel=session.channel, external_id=session.external_id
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
            channel=session.channel, external_id=session.external_id
        )
    except ChannelLink.DoesNotExist:
        return [
            "Please link your account on the website first. "
            "Use the 'Connect Telegram' button on your profile page."
        ]

    total = Report.objects.filter(citizen=link.user).count()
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

    if total > 10:
        replies.append(f"... and {total - 10} more")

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
        "2. Send an exact location pin using Telegram's location attachment",
        "3. Review the auto-generated summary",
        "4. Confirm to submit the report,",
        "   or use 'Change category' to modify",
    ]
    return replies


def _handle_start_state(session: ChannelSession, text: str | None) -> list[str]:
    """Handle inputs when in the START state."""
    if text and text.strip().lower() == "/new":
        return _handle_new(session)
    return _handle_start(session, text or "")


def _handle_awaiting_photo(
    session: ChannelSession, text: str | None, photo_bytes: bytes | None
) -> list[str]:
    """Store an incoming photo, check it with AI, then ask for the location."""
    import base64

    draft = dict(session.draft) if isinstance(session.draft, dict) else {}

    if photo_bytes is not None:
        encoded = base64.b64encode(photo_bytes).decode("ascii")
        entries = _draft_photo_entries(draft)
        if draft.get("image_check") in ("mismatch", "unclear"):
            failed_index = draft.get("failed_index")
            if isinstance(failed_index, int) and 0 <= failed_index < len(entries):
                entries[failed_index] = encoded
            else:
                entries = [encoded]
            draft.pop("failed_index", None)
        else:
            entries.append(encoded)
        _store_photos(draft, entries)
        draft.pop("image_check", None)
        if text:
            draft["description"] = text.strip()[:800]
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])

        ok, replies = _run_photo_check(session)
        if not ok:
            session.state = "awaiting_photo"
            session.save(update_fields=["state", "updated_at"])
            return replies

        session.state = "awaiting_location"
        session.save(update_fields=["state", "updated_at"])
        if _draft_has_valid_location(session.draft):
            return _show_summary_after_location(session)
        exif_replies = _offer_exif_if_available(session, dict(session.draft or {}))
        if exif_replies:
            return exif_replies

        replies = ["Great! I received your photo. 📸"]
        if text:
            replies.append(f"Caption noted: {text.strip()[:100]}")
        replies.extend(
            [
                "Where is the issue? Send your exact location pin, or type the full "
                "address and I will verify it.",
            ]
        )
        return replies

    lowered = (text or "").strip().lower()
    if lowered in ("retry", "try again") and _draft_photo_entries(draft):
        ok, replies = _run_photo_check(session)
        if not ok:
            return replies
        session.state = "awaiting_location"
        session.save(update_fields=["state", "updated_at"])
        if _draft_has_valid_location(session.draft):
            return _show_summary_after_location(session)
        exif_replies = _offer_exif_if_available(session, dict(session.draft or {}))
        if exif_replies:
            return exif_replies
        return [
            "The photo was checked. Now send your location pin, or type the full "
            "address and I will verify it.",
        ]

    return [
        "I'm waiting for your photo. 📸",
        "Please send a photo of the issue, or type /cancel to stop.",
    ]


def _show_summary_after_location(session: ChannelSession) -> list[str]:
    """Check every photo with AI when needed, then show the summary."""
    from reports.ai.quick_draft import generate_quick_draft

    draft = dict(session.draft or {})
    try:
        lat, lon = parse_coordinates(draft.get("latitude"), draft.get("longitude"))
    except LocationRequired as exc:
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [
            str(exc),
            "Please send your location pin, or type the full address and I will verify it.",
        ]
    draft["latitude"] = lat
    draft["longitude"] = lon

    entries = _draft_photo_entries(draft)
    if entries:
        if not _photos_already_checked(draft, len(entries)):
            ok, replies = _run_photo_check(session)
            if not ok:
                session.state = (
                    "awaiting_photo"
                    if session.draft.get("image_check") in ("mismatch", "unclear")
                    else "awaiting_location"
                )
                session.save(update_fields=["state", "updated_at"])
                return replies
            draft = dict(session.draft or {})
    else:
        transcript_text = _transcript_for_draft(draft)
        try:
            result = generate_quick_draft(
                transcript=transcript_text,
                image_bytes=None,
                lang=draft.get("language", "en"),
            )
            suggestion = result.get("draft") or {}
        except Exception:
            log.exception("Quick draft generation failed")
            suggestion = {}
        for field in ("title", "description", "category", "hazards"):
            if not draft.get(field) and suggestion.get(field):
                draft[field] = suggestion[field]
        if suggestion.get("confidence") is not None:
            draft["confidence"] = suggestion["confidence"]

    draft.setdefault("title", "Issue report")
    draft.setdefault("description", "No description provided")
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
    draft["category_user_set"] = True
    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _handle_confirm(session: ChannelSession) -> list[str]:
    """Create exactly one report from the confirmed draft."""
    from django.conf import settings
    from django.core.files.uploadedfile import SimpleUploadedFile

    from reports import privacy_blur, services
    from reports.ai.quick_draft import generate_quick_draft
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
    entries = _draft_photo_entries(draft)
    if not entries:
        return ["No photo stored for this report. Type /new to start again."]

    photos, decode_error = _decode_photo_entries(entries)
    if decode_error:
        return ["The stored photo is damaged. Type /new to start again."]

    cleaned_photos = []
    photo_gps = None
    for index, photo_data in enumerate(photos):
        cleaned, gps_hint, upload_error = validate_and_clean_image(
            SimpleUploadedFile(f"telegram_{index}.jpg", photo_data, content_type="image/jpeg")
        )
        if upload_error:
            return [f"That photo could not be used: {upload_error}", "Type /new to try again."]
        if cleaned:
            cleaned_photos.append(cleaned)
        if gps_hint and photo_gps is None:
            try:
                photo_gps = parse_coordinates(gps_hint[0], gps_hint[1])
            except LocationRequired:
                photo_gps = None

    try:
        lat, lon = parse_coordinates(draft.get("latitude"), draft.get("longitude"))
    except LocationRequired as exc:
        if photo_gps:
            exif_replies = _offer_exif_location(session, draft, photo_gps)
            if exif_replies:
                return exif_replies
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [
            f"{exc} A report cannot be submitted without a valid location.",
            "Please send your location pin using Telegram's location attachment.",
        ]

    state_value = str(draft.get("state") or "").strip()
    if not state_value:
        session.draft = draft
        session.state = "awaiting_state"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [
            "I couldn't determine the state from the location.",
            "Which state is this issue in? Reply with a state name or code, "
            "for example UP or Uttar Pradesh.",
        ]

    if not _photos_already_checked(draft, len(cleaned_photos)):
        transcript_parts = []
        if draft.get("description"):
            transcript_parts.append(f"Description: {draft['description']}")
        if draft.get("location_text"):
            transcript_parts.append(f"Location: {draft['location_text']}")
        transcript_text = " ".join(transcript_parts)
        try:
            result = generate_quick_draft(
                transcript=transcript_text,
                image_bytes_list=photos,
                lang=draft.get("language", "en"),
            )
        except Exception:
            log.exception("Quick draft generation failed during confirm")
            result = {
                "draft": {},
                "image_check": "error",
                "retry": True,
                "message": (
                    "AI could not check the photo right now. Your draft and photo were "
                    "kept. Please try again."
                ),
            }
        image_check = result.get("image_check")
        if result.get("retry") or image_check not in ("match", "mismatch", "unclear"):
            image_check = "error"
        if image_check != "match":
            if image_check in ("mismatch", "unclear"):
                draft["image_check"] = image_check
                draft["failed_index"] = result.get("failed_index")
                session.draft = draft
                session.state = "awaiting_photo"
                session.save(update_fields=["draft", "state", "updated_at"])
                message = result.get("message") or (
                    "That photo does not show a public infrastructure problem. "
                    "Please send another photo."
                )
                return [message, "Please send another photo. Your draft was kept."]
            draft["image_check"] = "error"
            session.draft = draft
            session.state = "awaiting_location"
            session.save(update_fields=["draft", "state", "updated_at"])
            message = result.get("message") or (
                "AI could not check the photo right now. Your draft and photo were kept. "
                "Please try again."
            )
            return [
                message,
                "Reply 'retry' to check the photo again, or send another photo.",
            ]
        _merge_suggestion(draft, result.get("draft") or {})
        draft["image_check"] = "match"
        draft["photo_results"] = result.get("photo_results") or ["match"] * len(cleaned_photos)
        draft.pop("failed_index", None)
        draft["latitude"], draft["longitude"] = lat, lon
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])

    report = Report(
        citizen=user,
        title=str(draft.get("title") or "Issue report")[:160],
        description=str(draft.get("description") or "No description provided"),
        category=draft.get("category") if draft.get("category") in dict(Report.CATEGORIES) else "other",
        latitude=lat,
        longitude=lon,
        address=str(draft.get("location_text") or "")[:255],
        state=state_value[:30],
    )
    first_bytes = None
    if cleaned_photos:
        cleaned_photos[0].seek(0)
        first_bytes = cleaned_photos[0].read()
        cleaned_photos[0].seek(0)
        report.image.save(cleaned_photos[0].name, cleaned_photos[0], save=False)

    analysis = services.analyze_for_report(
        report, image_bytes=first_bytes, image_mime_type="image/jpeg"
    )
    services.apply_analysis(report, analysis)
    try:
        services.persist_new_report(
            report, actor=user, analysis=analysis, note="Report submitted via Telegram"
        )
    except LocationRequired as exc:
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [
            f"{exc} A report cannot be submitted without a valid location.",
            "Please send your location pin using Telegram's location attachment.",
        ]

    if cleaned_photos:
        thumb = make_thumbnail(report.image)
        if thumb:
            report.image_thumb.save(f"thumb_{report.pk}.jpg", thumb, save=True)
        for cleaned in cleaned_photos[1:]:
            cleaned.seek(0)
            photo = ReportPhoto(report=report, ai_status="match")
            photo.image.save(cleaned.name, cleaned, save=True)
            extra_thumb = make_thumbnail(photo.image)
            if extra_thumb:
                photo.image_thumb.save(f"thumb_photo_{photo.pk}.jpg", extra_thumb, save=True)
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
    state = draft.get("state") or "not set"
    language = draft.get("language", "en")
    confidence = draft.get("confidence", 0.0)

    lines = [
        f"Title: {title}",
        f"Description: {description}",
        f"Category: {category}",
        f"State: {state}",
        f"Hazards: {hazards_str}",
        f"Language: {language}",
        f"Confidence: {confidence:.2f}",
    ]
    return "\n".join(lines)


def _get_extract_callback_query(update: dict[str, Any]) -> dict[str, Any] | None:
    """Extract callback_query from a Telegram update dict."""
    from reports.channels.telegram import extract_callback_query

    return extract_callback_query(update)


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
