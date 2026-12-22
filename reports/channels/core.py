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

from . import messages

log = logging.getLogger(__name__)

EXIF_CONFIRM_YES = messages.CB_EXIF_YES
EXIF_CONFIRM_NO = messages.CB_EXIF_NO
PENDING_EXIF_KEYS = (
    "pending_exif_latitude",
    "pending_exif_longitude",
    "pending_exif_address",
    "pending_exif_state",
)


def _clear_pending_exif(draft):
    for key in PENDING_EXIF_KEYS:
        draft.pop(key, None)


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


def _store_incoming_photo(draft, photo_bytes) -> bool:
    """Store one photo, replacing a refused one; False past the photo limit."""
    import base64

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
        if len(entries) >= messages.MAX_REPORT_PHOTOS:
            return False
        entries.append(encoded)
    _store_photos(draft, entries)
    return True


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
    return [messages.exif_offer(address)]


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
    if action in (
        EXIF_CONFIRM_YES,
        "yes",
        "yes use this",
        "yes, use this",
        "use this",
        "use_this",
    ):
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
            return [messages.exif_invalid()]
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

    if action in (
        EXIF_CONFIRM_NO,
        "no",
        "no send location",
        "no, send location",
        "send location",
        "send_location",
    ):
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.exif_declined()]

    if text:
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return _handle_awaiting_location(session, text, None)

    if draft.get("pending_exif_latitude") is not None:
        address = draft.get("pending_exif_address") or messages.EXIF_ADDRESS_FALLBACK
        return [messages.exif_offer(address)]

    session.draft = draft
    session.state = "awaiting_location"
    session.save(update_fields=["draft", "state", "updated_at"])
    return [messages.ask_location()]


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
        return False, [messages.stored_photo_damaged_resend()]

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
            "message": messages.photo_error_retry(),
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
        return False, [messages.photo_mismatch(failed)]
    if image_check == "unclear":
        return False, [messages.photo_unclear(failed)]
    return False, [messages.photo_error_retry()]


def _reset_if_needed(channel: str) -> None:
    """Reset any sessions for this channel older than 24 hours."""
    _reset_old_sessions(channel)


def _reset_old_sessions(channel: str, older_than_hours: int = 24) -> int:
    """Reset ChannelSession entries older than *older_than_hours* for *channel*.

    Returns the number of sessions reset.
    """
    from reports.models import ChannelSession

    cutoff = timezone.now() - timezone.timedelta(hours=older_than_hours)

    old_sessions = ChannelSession.objects.filter(channel=channel, updated_at__lt=cutoff)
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
        return [messages.rate_limited()]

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
    if lower in ("/menu", "/home"):
        return _handle_menu()

    if callback_data and callback_data.strip().lower() == messages.CB_SHARE_LOCATION:
        return _handle_share_location(session, state)

    # Inline buttons carry the same actions as the typed commands.
    if callback_data:
        routed = _handle_global_callback(session, callback_data)
        if routed is not None:
            return routed

    if state == "cancelled":
        return [messages.cancelled_state()]

    if state in ("start", "cancelled") and location:
        return [messages.unexpected_location()]
    if state in ("start", "cancelled") and photo_bytes:
        return [messages.unexpected_photo()]

    # ── State-specific handling ──────────────────────────────────────
    if state == "awaiting_state":
        return _handle_awaiting_state(session, text_value or None)

    if state == "awaiting_photo":
        return _handle_awaiting_photo(session, text_value or callback_data or None, photo_bytes)

    if state == "awaiting_location":
        return _handle_awaiting_location(
            session, text_value or callback_data or None, location, photo_bytes=photo_bytes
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

    if state == "extra_photo":
        return _handle_extra_photo(session, text_value or None, photo_bytes)

    return _handle_start_state(session, text_value or None)


def _handle_awaiting_location(
    session: ChannelSession,
    text: str | None,
    location: dict[str, float] | None,
    photo_bytes: bytes | None = None,
) -> list[str]:
    """Collect a verified location: a pin or a typed address that geocodes."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}

    if photo_bytes is not None:
        if not _store_incoming_photo(draft, photo_bytes):
            return [messages.too_many_photos()]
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
        return [messages.photo_received_ask_location()]

    if location:
        try:
            lat, lon = parse_coordinates(location.get("lat"), location.get("lng"))
        except LocationRequired as exc:
            return [messages.location_invalid(str(exc))]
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
            draft["location_text"] = geo_result.get("address") or messages.LOCATION_PLACEHOLDER
            if geo_result.get("state"):
                draft["state"] = geo_result["state"]
        else:
            draft["location_text"] = messages.LOCATION_PLACEHOLDER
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
                messages.location_retry_before(),
            ]
        if lowered in ("skip", "/skip", "no location"):
            return [messages.location_skip()]
        # A typed address is accepted only after it geocodes to real
        # coordinates. If it cannot be found, ask again - never guess.
        try:
            from reports.geocode import geocode_address

            geo_result, status = geocode_address(text, limit=3)
        except Exception:
            geo_result, status = {}, 0
        if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
            suggestions = [item for item in (geo_result.get("suggestions") or []) if isinstance(item, dict)]
            if len(suggestions) > 1:
                # Let the resident pick the right place instead of guessing.
                draft["address_suggestions"] = suggestions
                session.draft = draft
                session.save(update_fields=["draft", "updated_at"])
                labels = [str(item.get("address") or "") for item in suggestions]
                return [messages.address_suggestions(labels)]
            try:
                lat, lon = parse_coordinates(geo_result.get("latitude"), geo_result.get("longitude"))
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
            return [messages.address_not_found()]
        return [messages.address_verify_failed()]

    return [messages.ask_location()]


def _handle_awaiting_state(session: ChannelSession, text: str | None) -> list[str]:
    """Store the state the user typed, then show the summary again."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    code = match_state(text)
    if not code:
        return [messages.state_prompt()]
    draft["state"] = code
    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _handle_summary(session: ChannelSession, callback_data: str | None, text: str | None = None) -> list[str]:
    """Handle summary actions: Confirm, Change category or Cancel."""
    action = (callback_data or text or "").strip().lower()
    if action in ("confirm", "submit", "yes", "/confirm"):
        return _handle_confirm(session)
    if action in ("retry", "try again"):
        return _show_summary_after_location(session)
    if action in ("change_category", "category", "edit category", "/category"):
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

    linked = _linked_user(session) is not None
    session.state = "start"
    session.save(update_fields=["state", "updated_at"])
    return [messages.welcome(linked)]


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
        ChannelLinkCode.objects.filter(code=code, used=False, expires_at__gt=timezone.now())
        .select_related("user")
        .first()
    )
    if code_obj is None:
        return [messages.link_code_invalid()]

    ChannelLink.objects.filter(channel=session.channel, external_id=session.external_id).exclude(
        user=code_obj.user
    ).delete()
    ChannelLink.objects.get_or_create(
        user=code_obj.user,
        channel=session.channel,
        external_id=session.external_id,
    )
    code_obj.used = True
    code_obj.save(update_fields=["used"])

    session.state = "start"
    session.save(update_fields=["state", "updated_at"])
    return [messages.link_success(code_obj.user.username)]


def _handle_new(session: ChannelSession) -> list[str]:
    """Handle /new - start a new report flow."""
    session.state = "awaiting_photo"
    session.draft = {"category": "", "hazards": [], "language": "en", "confidence": 0.35}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [messages.new_report()]


def _handle_status(text: str, session: ChannelSession) -> list[str]:
    """Handle /status <id> — check report status."""
    # Extract report ID from command
    parts = text.strip().split()
    if len(parts) < 2:
        return [messages.status_missing_id()]

    report_id = parts[1]
    if not report_id.isdigit():
        return [messages.status_invalid_id()]

    # Check if user is linked
    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(channel=session.channel, external_id=session.external_id)
    except ChannelLink.DoesNotExist:
        return [messages.link_first_status()]

    # Fetch the report — only for this user's linked reports
    try:
        from reports.models import Report as ReportModel

        report = ReportModel.objects.get(pk=report_id, citizen=link.user)
    except ReportModel.DoesNotExist:
        return [messages.report_not_found()]
    if report.status == "confirmed":
        return [messages.report_closed(report.id)]

    # Build status reply
    from django.conf import settings

    status_label = report.get_status_display()
    site_url = getattr(settings, "SITE_URL", "").rstrip("/")
    return [messages.status_report(report.id, status_label, report.title, site_url=site_url)]


def _handle_myreports(session: ChannelSession) -> list[str]:
    """Handle /myreports — list user's reports."""
    # Check if user is linked
    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(channel=session.channel, external_id=session.external_id)
    except ChannelLink.DoesNotExist:
        return [messages.link_first_status()]

    total = Report.objects.filter(citizen=link.user).count()
    reports = Report.objects.filter(citizen=link.user).order_by("-created_at")[:10]

    if not reports:
        return [messages.myreports_empty()]

    entries = []
    for report in reports:
        status_label = report.get_status_display()
        created = report.created_at
        days = (timezone.now() - created).days if created else 0
        entries.append((report.id, report.title, status_label, days))
    return [messages.myreports_list(entries, total)]


def _handle_cancel(session: ChannelSession) -> list[str]:
    """Handle /cancel - cancel the current flow."""
    session.state = "cancelled"
    session.draft = {}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [messages.cancel()]


def _handle_help() -> list[str]:
    """Handle /help — show help text."""
    return [messages.help_text()]


def _handle_menu() -> list[str]:
    """Handle /menu and the Home button."""
    return [messages.menu()]


def _handle_share_location(session: ChannelSession, state: str) -> list[str]:
    """Handle the Share my location button for the current step."""
    if state == "awaiting_location_confirm":
        return _handle_location_confirm(session, callback_data=EXIF_CONFIRM_NO)
    if state == "awaiting_location":
        return [messages.ask_location()]
    return _handle_menu()


def _handle_global_callback(session: ChannelSession, callback_data: str) -> list[str] | None:
    """Route menu/engagement buttons that work in any state."""
    action = (callback_data or "").strip()
    lower = action.lower()
    if lower in (messages.CB_REPORT, messages.CB_NEW_REPORT):
        return _handle_new(session)
    if lower == messages.CB_MYREPORTS:
        return _handle_myreports(session)
    if lower == messages.CB_HELP:
        return _handle_help()
    if lower == messages.CB_MENU:
        return _handle_menu()
    if lower == messages.CB_CANCEL:
        return _handle_cancel(session)
    if lower.startswith(messages.CB_CATEGORY_PREFIX):
        if not session.draft:
            return [messages.unknown_callback()]
        return _handle_choose_category(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_ADDRESS_PICK_PREFIX):
        return _handle_address_pick(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_VIEW_STATUS_PREFIX):
        return _handle_view_status(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_ADD_PHOTO_PREFIX):
        return _handle_add_photo(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_RESOLUTION_YES_PREFIX):
        return _handle_resolution(session, action.split(":", 1)[1], fixed=True)
    if lower.startswith(messages.CB_RESOLUTION_NO_PREFIX):
        return _handle_resolution(session, action.split(":", 1)[1], fixed=False)
    return None


def _owned_report(session: ChannelSession, report_id):
    """Return the linked user's report with *report_id*, or None."""
    user = _linked_user(session)
    if user is None or not str(report_id).isdigit():
        return None
    return Report.objects.filter(pk=int(report_id), citizen=user).first()


def _handle_address_pick(session: ChannelSession, index) -> list[str]:
    """Apply one of the address suggestions kept in the draft."""
    draft = dict(session.draft or {})
    suggestions = draft.pop("address_suggestions", [])
    try:
        chosen = suggestions[int(index)]
    except (IndexError, ValueError, TypeError):
        return [messages.unknown_callback()]
    try:
        lat, lon = parse_coordinates(chosen.get("latitude"), chosen.get("longitude"))
    except LocationRequired:
        return [messages.address_verify_failed()]
    _clear_pending_exif(draft)
    draft["latitude"] = lat
    draft["longitude"] = lon
    draft["location_source"] = "address_suggestion"
    draft["location_text"] = str(chosen.get("address") or "")[:255]
    if chosen.get("state"):
        draft["state"] = chosen["state"]
    session.draft = draft
    session.save(update_fields=["draft", "updated_at"])
    return _show_summary_after_location(session)


def _handle_view_status(session: ChannelSession, report_id) -> list[str]:
    """Show one report's status from the View status button."""
    if _linked_user(session) is None:
        return [messages.link_first_status()]
    report = _owned_report(session, report_id)
    if report is None:
        return [messages.report_not_found()]
    from django.conf import settings

    site_url = getattr(settings, "SITE_URL", "").rstrip("/")
    return [messages.status_report(report.id, report.get_status_display(), report.title, site_url=site_url)]


def _handle_add_photo(session: ChannelSession, report_id) -> list[str]:
    """Ask for one more photo to attach to an already submitted report."""
    if _linked_user(session) is None:
        return [messages.link_first_status()]
    report = _owned_report(session, report_id)
    if report is None:
        return [messages.extra_report_not_found()]
    session.state = "extra_photo"
    session.draft = {"extra_photo_report_id": report.id}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [messages.extra_photo_prompt(report.id)]


def _handle_extra_photo(session: ChannelSession, text: str | None, photo_bytes: bytes | None) -> list[str]:
    """Attach an extra photo to the report chosen with Add another photo."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from reports.uploads import make_thumbnail, validate_and_clean_image

    draft = dict(session.draft or {})
    report = _owned_report(session, draft.get("extra_photo_report_id"))
    if report is None:
        session.state = "start"
        session.draft = {}
        session.save(update_fields=["state", "draft", "updated_at"])
        return [messages.extra_report_not_found()]
    if photo_bytes is None:
        return [messages.extra_photo_waiting()]

    cleaned, _gps_hint, upload_error = validate_and_clean_image(
        SimpleUploadedFile("telegram_extra.jpg", photo_bytes, content_type="image/jpeg")
    )
    if upload_error or not cleaned:
        return [messages.photo_invalid()]
    photo = ReportPhoto(report=report, ai_status="match")
    photo.image.save(cleaned.name, cleaned, save=True)
    thumb = make_thumbnail(photo.image)
    if thumb:
        photo.image_thumb.save(f"thumb_photo_{photo.pk}.jpg", thumb, save=True)

    session.state = "start"
    session.draft = {}
    session.save(update_fields=["state", "draft", "updated_at"])
    return [messages.extra_photo_saved(report.id)]


def _handle_resolution(session: ChannelSession, report_id, fixed: bool) -> list[str]:
    """Apply Yes, fixed / No, still broken from a status notification."""
    from reports.lifecycle import InvalidTransition, transition_report
    from reports.roles import get_profile

    user = _linked_user(session)
    if user is None:
        return [messages.link_first_status()]
    report = _owned_report(session, report_id)
    if report is None:
        return [messages.report_not_found()]
    if report.status == "confirmed":
        return [messages.resolution_already_confirmed(report.id)]

    target = "confirmed" if fixed else "reopened"
    note = "Resident confirmed resolution" if fixed else "Resident reopened report"
    try:
        transition_report(report, target, user, get_profile(user), note)
    except InvalidTransition:
        return [messages.resolution_not_allowed(report.id)]

    if fixed:
        return [messages.resolution_confirmed(report.id)]
    from reports import notifications

    notifications.notify_reopen_staff(report, actor=user)
    return [messages.resolution_reopened(report.id)]


def _handle_start_state(session: ChannelSession, text: str | None) -> list[str]:
    """Handle inputs when in the START state."""
    value = (text or "").strip().lower()
    if value == "/new":
        return _handle_new(session)
    if value.startswith("/start"):
        return _handle_start(session, text or "")
    # Unknown input with no report in progress (including stale button
    # callbacks) shows the menu instead of repeating the welcome message.
    return _handle_menu()


def _handle_awaiting_photo(session: ChannelSession, text: str | None, photo_bytes: bytes | None) -> list[str]:
    """Store an incoming photo, check it with AI, then ask for the location."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}

    if photo_bytes is not None:
        if not _store_incoming_photo(draft, photo_bytes):
            return [messages.too_many_photos()]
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

        caption = text.strip()[:100] if text else None
        return [messages.photo_received_ask_location_caption(caption)]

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
        return [messages.photo_checked_ask_location()]

    return [messages.waiting_for_photo()]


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
        return [messages.location_invalid(str(exc))]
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

    draft.setdefault("title", messages.DEFAULT_TITLE)
    draft.setdefault("description", messages.DEFAULT_DESCRIPTION)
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
    return [messages.summary_replies(draft)]


def _re_display_summary(session: ChannelSession) -> list[str]:
    """Show the stored summary again after an unknown action."""
    draft = session.draft if isinstance(session.draft, dict) else {}
    return _summary_replies(draft)


def _handle_change_category(session: ChannelSession) -> list[str]:
    """Switch to the category picker."""
    session.state = "choose_category"
    session.save(update_fields=["state", "updated_at"])
    return [messages.change_category_prompt(Report.CATEGORIES)]


def _handle_choose_category(session: ChannelSession, text: str | None) -> list[str]:
    """Apply the chosen category and return to the summary."""
    value = (text or "").strip().lower()
    valid = {code: label for code, label in Report.CATEGORIES}
    if value not in valid:
        label_to_code = {label.lower(): code for code, label in Report.CATEGORIES}
        value = label_to_code.get(value, value)
    if value not in valid:
        return [messages.unknown_category(Report.CATEGORIES)]

    draft = dict(session.draft or {})
    draft["category"] = value
    draft["category_user_set"] = True
    session.draft = draft
    session.state = "summary"
    session.save(update_fields=["draft", "state", "updated_at"])
    return _summary_replies(draft)


def _handle_confirm(session: ChannelSession) -> list[str]:
    """Create exactly one report from the confirmed draft."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from reports import privacy_blur, services
    from reports.ai.quick_draft import generate_quick_draft
    from reports.uploads import make_thumbnail, validate_and_clean_image

    user = _linked_user(session)
    if user is None:
        return [messages.not_linked_confirm()]
    if not _get_check_user_daily_report_limit(user.id):
        return [messages.daily_limit()]

    draft = dict(session.draft or {})
    entries = _draft_photo_entries(draft)
    if not entries:
        return [messages.no_photo_stored()]

    photos, decode_error = _decode_photo_entries(entries)
    if decode_error:
        return [messages.stored_photo_damaged_start_over()]

    cleaned_photos = []
    photo_gps = None
    for index, photo_data in enumerate(photos):
        cleaned, gps_hint, upload_error = validate_and_clean_image(
            SimpleUploadedFile(f"telegram_{index}.jpg", photo_data, content_type="image/jpeg")
        )
        if upload_error:
            return [messages.photo_unusable(upload_error)]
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
        return [messages.confirm_location_missing(str(exc))]

    state_value = str(draft.get("state") or "").strip()
    if not state_value:
        session.draft = draft
        session.state = "awaiting_state"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.confirm_state_missing()]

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
                "message": messages.photo_error_retry(),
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
                return [messages.confirm_mismatch()]
            draft["image_check"] = "error"
            session.draft = draft
            session.state = "awaiting_location"
            session.save(update_fields=["draft", "state", "updated_at"])
            return [messages.photo_error_retry()]
        _merge_suggestion(draft, result.get("draft") or {})
        draft["image_check"] = "match"
        draft["photo_results"] = result.get("photo_results") or ["match"] * len(cleaned_photos)
        draft.pop("failed_index", None)
        draft["latitude"], draft["longitude"] = lat, lon
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])

    report = Report(
        citizen=user,
        title=str(draft.get("title") or messages.DEFAULT_TITLE)[:160],
        description=str(draft.get("description") or messages.DEFAULT_DESCRIPTION),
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

    analysis = services.analyze_for_report(report, image_bytes=first_bytes, image_mime_type="image/jpeg")
    services.apply_analysis(report, analysis)
    try:
        services.persist_new_report(
            report, actor=user, analysis=analysis, note="Report submitted via Telegram"
        )
    except LocationRequired as exc:
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.confirm_location_missing(str(exc))]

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

    return [
        messages.report_submitted(
            report.id,
            report.get_category_display(),
            report.get_priority_display(),
        )
    ]


def _format_summary_for_display(draft: dict) -> str:
    """Format a report dict into a human-readable summary for the Telegram user."""
    return messages.format_summary(draft)


def _get_extract_callback_query(update: dict[str, Any]) -> dict[str, Any] | None:
    """Extract callback_query from a Telegram update dict."""
    from reports.channels.telegram import extract_callback_query

    return extract_callback_query(update)


def _unsupported_message_kind(message: dict[str, Any]) -> str | None:
    """Name the first message kind the bot cannot use, if any."""
    for key in (
        "sticker",
        "voice",
        "video",
        "video_note",
        "document",
        "contact",
        "poll",
        "audio",
        "animation",
    ):
        if message.get(key):
            return key
    return None


def process_webhook_update(update: dict[str, Any]) -> list[str]:
    """Process one Telegram update through the core state machine.

    Every update returns at least one visible reply. Duplicate ``update_id``
    filtering happens in the webhook view, before this function is called.
    """
    user_id = _get_extract_user_id(update)
    chat_id = _get_extract_chat_id(update)
    external_id = chat_id or user_id or "unknown"

    callback_query = _get_extract_callback_query(update)
    if callback_query:
        return handle_incoming(
            channel="telegram",
            external_id=str(external_id),
            callback_data=_get_extract_callback_data(update),
        )

    if isinstance(update, dict) and update.get("edited_message"):
        return [messages.edited_message()]

    message = _get_extract_message(update)
    if not message:
        return [messages.empty_message()]

    chat = message.get("chat") or {}
    if chat.get("type") in ("group", "supergroup", "channel"):
        return [messages.group_chat()]

    kind = _unsupported_message_kind(message)
    if kind:
        return [messages.unsupported_content(kind)]

    photo_list = _get_extract_photo(update)
    location = _get_extract_location(update)
    text = message.get("text")
    caption = _get_extract_caption(update)

    if not photo_list and not location and not text and not caption:
        return [messages.empty_message()]

    forwarded = bool(
        message.get("forward_origin")
        or message.get("forward_from")
        or message.get("forward_from_chat")
        or message.get("forward_date")
    )
    if forwarded and not photo_list:
        return [messages.forwarded_message()]

    photo_bytes = None
    if photo_list:
        from .telegram import MAX_PHOTO_BYTES

        largest = photo_list[-1]
        size = largest.get("file_size", 0)
        try:
            too_large = int(size) > MAX_PHOTO_BYTES
        except (TypeError, ValueError):
            too_large = False
        if too_large:
            return [messages.photo_too_large()]
        photo_bytes = _get_download_photo(largest.get("file_id"), size)
        if photo_bytes is None:
            return [messages.photo_invalid()]

    return handle_incoming(
        channel="telegram",
        external_id=str(external_id),
        text=text or caption,
        photo_bytes=photo_bytes,
        location=location,
        callback_data=None,
    )
