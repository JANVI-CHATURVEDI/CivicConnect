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
import re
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
    "pending_location_source",
)
MAX_ADDRESS_AI_CALLS = 4
MAX_ADDRESS_ROUNDS = 3
MAX_ADDRESS_ANSWERS = 5
MAX_ADDRESS_TEXT_CHARS = 500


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


def _offer_location_confirmation(
    session: ChannelSession,
    draft: dict,
    coords,
    source: str = "exif",
    enforce_state: bool = False,
):
    """Ask the resident to confirm a candidate location before saving it."""
    lat, lon = coords
    try:
        from reports.geocode import _inside_india_bounds, reverse_geocode

        if not _inside_india_bounds(lat, lon):
            session.draft = draft
            session.state = "awaiting_location"
            session.save(update_fields=["draft", "state", "updated_at"])
            return [messages.location_coords_invalid()]
        geo_result, status = reverse_geocode(lat, lon)
    except Exception:
        geo_result, status = {}, 0
    if status == 200 and isinstance(geo_result, dict) and geo_result.get("success"):
        address = str(geo_result.get("address") or f"{lat:.6f}, {lon:.6f}")[:255]
        state_code = str(geo_result.get("state") or "")
    else:
        address = f"{lat:.6f}, {lon:.6f}"
        state_code = ""
    expected_state = match_state(draft.get("state") or draft.get("address_state") or "")
    candidate_state = match_state(state_code) if state_code else ""
    if enforce_state and expected_state and candidate_state != expected_state:
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.location_wrong_state()]
    draft["pending_exif_latitude"] = lat
    draft["pending_exif_longitude"] = lon
    draft["pending_exif_address"] = address
    draft["pending_exif_state"] = state_code
    draft["pending_location_source"] = source
    session.draft = draft
    session.state = "awaiting_location_confirm"
    session.save(update_fields=["draft", "state", "updated_at"])
    if source == "exif":
        return [messages.exif_offer(address)]
    return [messages.location_confirm_offer(address, source)]


def _offer_exif_location(session: ChannelSession, draft: dict, coords):
    """Ask the resident to confirm a photo-EXIF location before using it."""
    return _offer_location_confirmation(session, draft, coords, source="exif")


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
    pending_source = str(draft.get("pending_location_source") or "exif").strip().lower()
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
        confirmed_source = {
            "exif": "exif_confirmed",
            "link": "link_confirmed",
            "coords": "coords_confirmed",
        }.get(pending_source, "exif_confirmed")
        _clear_pending_exif(draft)
        draft["latitude"] = lat
        draft["longitude"] = lon
        draft["location_text"] = address
        if state_code:
            draft["state"] = state_code
        draft["location_source"] = confirmed_source
        if not state_code and pending_source != "exif":
            draft.pop("state", None)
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
        if pending_source == "exif":
            return [messages.exif_declined()]
        return [messages.location_declined(pending_source)]

    if text:
        _clear_pending_exif(draft)
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return _handle_awaiting_location(session, text, None)

    if draft.get("pending_exif_latitude") is not None:
        address = draft.get("pending_exif_address") or messages.EXIF_ADDRESS_FALLBACK
        if pending_source == "exif":
            return [messages.exif_offer(address)]
        return [messages.location_confirm_offer(address, pending_source)]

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
        from reports.ai.flags import feature_enabled
        from reports.ai.quick_draft import clean_location_hints

        _merge_suggestion(draft, result.get("draft") or {})
        draft["image_check"] = "match"
        draft["photo_results"] = result.get("photo_results") or ["match"] * len(photos)
        hints = result.get("photo_location_hints")
        if hints is None:
            hints = result.get("location_hints")
        draft["photo_location_hints"] = (
            clean_location_hints(hints) if feature_enabled("PHOTO_LOCATION_HINTS") else []
        )
        draft.pop("failed_index", None)
        session.draft = draft
        session.save(update_fields=["draft", "updated_at"])
        return True, []

    draft["image_check"] = image_check
    draft["photo_location_hints"] = []
    if image_check in ("mismatch", "unclear"):
        draft["failed_index"] = result.get("failed_index")
    session.draft = draft
    session.save(update_fields=["draft", "updated_at"])

    failed = (result.get("failed_index") or 0) + 1
    if image_check == "mismatch":
        return False, [messages.photo_mismatch(failed)]
    if image_check == "unclear":
        return False, [messages.photo_unclear(failed)]
    return False, [messages.photo_error_retry(allow_continue=True)]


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
    _reset_if_needed(channel)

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

    if state == "awaiting_state":
        return _handle_awaiting_state(session, text_value or None)

    if state == "awaiting_photo":
        return _handle_awaiting_photo(session, text_value or callback_data or None, photo_bytes)

    if state == "awaiting_location":
        if callback_data and not text_value:
            return [messages.unknown_callback()]
        return _handle_awaiting_location(session, text_value or None, location, photo_bytes=photo_bytes)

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


_LINK_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_GOOGLE_LINK_TOKENS = ("google.", "maps.google.", "maps.app.goo.gl", "goo.gl/maps")
_LINK_COORD_PATTERNS = (
    re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)", re.IGNORECASE),
    re.compile(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"),
    re.compile(
        r"[?&](?:q|ll|center|destination|viewpoint)=(-?\d+(?:\.\d+)?)"
        r"(?:,|%2C|\s+)(-?\d+(?:\.\d+)?)",
        re.IGNORECASE,
    ),
    re.compile(r"/(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)"),
)
_TYPED_COORD_PATTERNS = (
    re.compile(r"^\s*(-?\d{1,2}\.\d+)\s*[,;]\s*(-?\d{1,3}\.\d+)\s*$"),
    re.compile(r"^\s*(-?\d{1,2}\.\d+)\s+(-?\d{1,3}\.\d+)\s*$"),
    re.compile(
        r"^\s*(?:lat(?:itude)?\s*[:=]?\s*)?(-?\d{1,2}\.\d+)"
        r"\s*[,; ]\s*(?:lon(?:gitude)?|lng)\s*[:=]?\s*(-?\d{1,3}\.\d+)\s*$",
        re.IGNORECASE,
    ),
)


def _valid_typed_coordinates(lat_value, lon_value):
    """Return India-bounded ``(lat, lon)`` from user-typed values, or None."""
    try:
        lat, lon = parse_coordinates(lat_value, lon_value)
    except LocationRequired:
        return None
    from reports.geocode import _inside_india_bounds

    if not _inside_india_bounds(lat, lon):
        return None
    return lat, lon


def _parse_maps_coordinates(url: str):
    for pattern in _LINK_COORD_PATTERNS:
        match = pattern.search(url)
        if match:
            coords = _valid_typed_coordinates(match.group(1), match.group(2))
            if coords:
                return coords
    return None


def _extract_location_coordinates(text: str):
    """Return ``((lat, lon), source)`` for a Maps link or typed coordinates."""
    value = str(text or "").strip()
    url_match = _LINK_URL_RE.search(value)
    if url_match:
        url = url_match.group(0).rstrip(").,;")
        lower = url.lower()
        if any(token in lower for token in _GOOGLE_LINK_TOKENS):
            coords = _parse_maps_coordinates(url)
            if coords:
                return coords, "link"
            try:
                from reports.geocode import expand_maps_link

                expanded = expand_maps_link(url)
            except Exception:
                expanded = url
            if expanded and expanded != url:
                coords = _parse_maps_coordinates(expanded)
                if coords:
                    return coords, "link"
            return None, "link"
        return None, ""
    for pattern in _TYPED_COORD_PATTERNS:
        match = pattern.match(value)
        if match:
            coords = _valid_typed_coordinates(match.group(1), match.group(2))
            if coords:
                return coords, "coords"
            return None, "coords"
    return None, ""


def _filter_address_candidates(results, state_filter: str = ""):
    """Keep only deduplicated, India-bounded candidates inside a known state."""
    from reports.geocode import _inside_india_bounds

    known_state = match_state(state_filter) if state_filter else ""
    filtered = []
    seen = set()
    for item in results or []:
        if not isinstance(item, dict):
            continue
        try:
            lat, lon = parse_coordinates(item.get("latitude"), item.get("longitude"))
        except LocationRequired:
            continue
        if not _inside_india_bounds(lat, lon):
            continue
        country = str(item.get("country_code") or item.get("country") or "").strip().lower()
        if country and country not in {"in", "ind", "india"}:
            continue
        raw_state = item.get("state")
        candidate_state = match_state(raw_state)
        if known_state and candidate_state != known_state:
            continue
        address = str(item.get("address") or "").strip()[:255] or f"{lat:.6f}, {lon:.6f}"
        coord_key = (round(lat, 4), round(lon, 4))
        addr_key = "addr:" + address.lower()
        if coord_key in seen or addr_key in seen:
            continue
        seen.add(coord_key)
        seen.add(addr_key)
        filtered.append(
            {
                "latitude": lat,
                "longitude": lon,
                "address": address,
                "state": candidate_state or str(raw_state or "").strip()[:30],
            }
        )
        if len(filtered) >= 3:
            break
    return filtered


def _address_prior_answers(draft: dict) -> list[str]:
    raw = draft.get("address_answers")
    if not isinstance(raw, list):
        return []
    return [str(answer).strip() for answer in raw if str(answer or "").strip()][-MAX_ADDRESS_ANSWERS:]


def _append_address_answer(draft: dict, text: str) -> None:
    from reports.ai.privacy import scrub_text

    cleaned = " ".join(scrub_text(text or "").split())[:MAX_ADDRESS_TEXT_CHARS]
    if not cleaned:
        return
    answers = (
        list(draft.get("address_answers") or []) if isinstance(draft.get("address_answers"), list) else []
    )
    answers.append(cleaned)
    draft["address_answers"] = answers[-MAX_ADDRESS_ANSWERS:]


def _address_language(value) -> str:
    language = str(value or "").strip().lower()
    return language if language in ("en", "hi", "hinglish", "other") else "en"


def _template_language(language: str) -> str:
    return "en" if language == "other" else language


def _ask_address_question_text(draft: dict, result: dict, round_no: int = 1) -> str:
    language = _address_language(result.get("language") or draft.get("address_language"))
    missing_raw = result.get("missing")
    missing = (
        [item for item in missing_raw if item in ("city", "area", "landmark")][:3]
        if isinstance(missing_raw, list)
        else []
    )
    if not missing and isinstance(draft.get("address_missing"), list):
        missing = [item for item in draft["address_missing"] if item in ("city", "area", "landmark")][:3]
    model_question = str(result.get("next_question") or "")[:220]
    if language == "other":
        model_question = ""
    last_question = str(draft.get("last_address_question") or "")
    question = messages.address_question_text(
        missing[0] if missing else "",
        _template_language(language),
        variant=max(0, int(round_no or 1) - 1),
        model_question=model_question,
        last_question=last_question,
    )
    draft["last_address_question"] = question
    draft["address_language"] = language
    draft["address_missing"] = missing
    draft["address_model_question"] = model_question
    return question


def _call_address_assistant(text, prior, state, city):
    from reports.ai.address_assistant import analyze_address, fallback_address_result

    try:
        result = analyze_address(
            text,
            prior_answers=prior,
            state=state,
            city=city,
        )
        if not isinstance(result, dict):
            raise ValueError("invalid address result")
        return result
    except Exception:
        log.warning("Address assistant fallback reason=error")
        return fallback_address_result(text, prior, state, city, reason="error")


def _handle_address_text(session: ChannelSession, draft: dict, text: str) -> list[str]:
    """Ask the address assistant, geocode its queries and offer candidates."""
    from reports.geocode import search_address_queries

    prior = _address_prior_answers(draft)
    known_state = str(draft.get("state") or draft.get("address_state") or "").strip()
    known_city = str(draft.get("address_city") or "").strip()
    try:
        call_count = int(draft.get("address_ai_calls") or 0)
    except (TypeError, ValueError):
        call_count = 0

    if call_count < MAX_ADDRESS_AI_CALLS:
        draft["address_ai_calls"] = call_count + 1
        result = _call_address_assistant(text, prior, known_state, known_city)
    else:
        from reports.ai.address_assistant import fallback_address_result

        result = fallback_address_result(text, prior, known_state, known_city, reason="session_limit")

    language = _address_language(result.get("language"))
    result["language"] = language
    draft["address_language"] = language
    missing_raw = result.get("missing")
    draft["address_missing"] = (
        [item for item in missing_raw if item in ("city", "area", "landmark")][:3]
        if isinstance(missing_raw, list)
        else []
    )
    draft["address_model_question"] = str(result.get("next_question") or "")[:220]
    if language == "other":
        draft["address_model_question"] = ""
    _append_address_answer(draft, text)
    city_value = str(result.get("city") or "").strip()[:120]
    if city_value:
        draft["address_city"] = city_value
    state_value = match_state(result.get("state")) or ""
    if state_value:
        draft["address_state"] = state_value

    raw_queries = result.get("search_queries")
    queries = []
    from reports.ai.privacy import scrub_text

    for query in raw_queries if isinstance(raw_queries, list) else []:
        cleaned = " ".join(scrub_text(str(query or "")).split())[:240]
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
        if len(queries) >= 5:
            break

    state_filter = str(draft.get("state") or state_value or known_state or "").strip()
    try:
        found = search_address_queries(
            queries,
            state=state_filter,
            limit=3,
            city=city_value or known_city,
        )
    except Exception:
        log.warning("Address query search failed")
        found = []
    candidates = _filter_address_candidates(found, state_filter)
    draft["address_context"] = True

    if candidates:
        draft["address_suggestions"] = candidates
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        labels = [candidate["address"] for candidate in candidates]
        return [
            messages.address_suggestions(
                labels,
                language=_template_language(language),
                variant=int(draft.get("address_round") or 0),
            )
        ]

    draft.pop("address_suggestions", None)
    try:
        round_no = int(draft.get("address_round") or 0) + 1
    except (TypeError, ValueError):
        round_no = 1
    draft["address_round"] = round_no
    if round_no >= MAX_ADDRESS_ROUNDS:
        draft["address_fallback_offered"] = True
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.address_fallback(language)]

    question = _ask_address_question_text(draft, result, round_no)
    session.draft = draft
    session.state = "awaiting_location"
    session.save(update_fields=["draft", "state", "updated_at"])
    return [messages.address_question(question)]


def _handle_address_none(session: ChannelSession) -> list[str]:
    """Handle None of these: continue the same search round without guessing."""
    if session.state != "awaiting_location":
        return [messages.unknown_callback()]
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    if not draft.get("address_context") and not draft.get("address_suggestions"):
        return [messages.unknown_callback()]
    draft.pop("address_suggestions", None)
    try:
        round_no = int(draft.get("address_round") or 0) + 1
    except (TypeError, ValueError):
        round_no = 1
    draft["address_round"] = round_no
    language = _address_language(draft.get("address_language"))
    if round_no >= MAX_ADDRESS_ROUNDS:
        draft["address_fallback_offered"] = True
        session.draft = draft
        session.state = "awaiting_location"
        session.save(update_fields=["draft", "state", "updated_at"])
        return [messages.address_fallback(language)]

    missing_raw = draft.get("address_missing")
    missing = (
        [item for item in missing_raw if item in ("city", "area", "landmark")][:3]
        if isinstance(missing_raw, list)
        else []
    )
    last_question = str(draft.get("last_address_question") or "")
    model_question = str(draft.get("address_model_question") or "")
    if language == "other":
        model_question = ""
    question = messages.address_question_text(
        missing[0] if missing else "",
        _template_language(language),
        variant=max(0, round_no - 1),
        model_question=model_question,
        last_question=last_question,
    )
    draft["last_address_question"] = question
    session.draft = draft
    session.state = "awaiting_location"
    session.save(update_fields=["draft", "state", "updated_at"])
    return [messages.address_question(question)]


def _offer_photo_hint(session: ChannelSession):
    """Offer one short visible-signage hint when the feature flag is on."""
    from reports.ai.flags import feature_enabled
    from reports.ai.quick_draft import clean_location_hints

    if not feature_enabled("PHOTO_LOCATION_HINTS"):
        return None
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    hints = clean_location_hints(draft.get("photo_location_hints"))
    if not hints:
        return None
    asked = str(draft.get("photo_location_hint_asked") or "")
    for hint in hints:
        if hint != asked:
            draft["photo_location_hint_asked"] = hint
            session.draft = draft
            session.save(update_fields=["draft", "updated_at"])
            return messages.photo_location_hint(hint)
    return None


def _handle_awaiting_location(
    session: ChannelSession,
    text: str | None,
    location: dict[str, float] | None,
    photo_bytes: bytes | None = None,
) -> list[str]:
    """Collect a verified location: a pin, link, coordinates or typed address."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    if (text or "").strip().lower() == "continue" and draft.get("image_check") == "error":
        return _continue_pending_photo(session, draft)

    if photo_bytes is not None:
        if not _store_incoming_photo(draft, photo_bytes):
            return [messages.too_many_photos()]
        draft.pop("image_check", None)
        draft.pop("defer_photo_check", None)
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
        session.state = "awaiting_location"
        session.save(update_fields=["state", "updated_at"])
        if _draft_has_valid_location(session.draft):
            return _show_summary_after_location(session)
        exif_replies = _offer_exif_if_available(session, dict(session.draft or {}))
        if exif_replies:
            return exif_replies
        hint = _offer_photo_hint(session)
        if hint:
            return [hint]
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
        if lowered == messages.CB_ADDRESS_NONE or lowered == messages.BTN_ADDRESS_NONE.lower():
            return _handle_address_none(session)

        coords, source = _extract_location_coordinates(text)
        if source:
            if not coords:
                if source == "coords":
                    return [messages.location_coords_invalid()]
                return [messages.location_link_unresolved()]
            return _offer_location_confirmation(session, draft, coords, source=source, enforce_state=True)

        return _handle_address_text(session, draft, text)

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
    parts = text.strip().split()
    if len(parts) < 2:
        return [messages.status_missing_id()]

    report_id = parts[1]
    if not report_id.isdigit():
        return [messages.status_invalid_id()]

    try:
        from reports.models import ChannelLink

        link = ChannelLink.objects.get(channel=session.channel, external_id=session.external_id)
    except ChannelLink.DoesNotExist:
        return [messages.link_first_status()]

    try:
        from reports.models import Report as ReportModel

        report = ReportModel.objects.get(pk=report_id, citizen=link.user)
    except ReportModel.DoesNotExist:
        return [messages.report_not_found()]
    if report.status == "confirmed":
        return [messages.report_closed(report.id)]

    from django.conf import settings

    status_label = report.get_status_display()
    site_url = getattr(settings, "SITE_URL", "").rstrip("/")
    return [messages.status_report(report.id, status_label, report.title, site_url=site_url)]


def _handle_myreports(session: ChannelSession) -> list[str]:
    """Handle /myreports — list user's reports."""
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
    if lower == messages.CB_ADDRESS_NONE:
        return _handle_address_none(session)
    if lower.startswith(messages.CB_VIEW_STATUS_PREFIX):
        return _handle_view_status(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_ADD_PHOTO_PREFIX):
        return _handle_add_photo(session, action.split(":", 1)[1])
    if lower.startswith(messages.CB_RESOLUTION_YES_PREFIX):
        return _handle_resolution(session, action.split(":", 1)[1], fixed=True)
    if lower.startswith(messages.CB_RESOLUTION_PARTLY_PREFIX):
        return _handle_resolution(session, action.split(":", 1)[1], fixed=False, partly=True)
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
    """Apply one of the address suggestions kept in the draft after an explicit tap."""
    if session.state != "awaiting_location":
        return [messages.unknown_callback()]
    draft = dict(session.draft or {})
    suggestions = draft.get("address_suggestions")
    if not isinstance(suggestions, list):
        return [messages.unknown_callback()]
    try:
        chosen = suggestions[int(index)]
    except (IndexError, ValueError, TypeError):
        return [messages.unknown_callback()]
    state_filter = str(draft.get("state") or draft.get("address_state") or "").strip()
    filtered = _filter_address_candidates([chosen], state_filter)
    if not filtered:
        return [messages.address_verify_failed()]
    chosen = filtered[0]
    draft.pop("address_suggestions", None)
    _clear_pending_exif(draft)
    draft["latitude"] = chosen["latitude"]
    draft["longitude"] = chosen["longitude"]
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


def _handle_resolution(session: ChannelSession, report_id, fixed: bool, *, partly=False) -> list[str]:
    """Apply Yes, fixed / No, still broken from a status notification."""
    from reports.lifecycle import InvalidTransition, transition_report
    from reports.roles import get_profile

    user = _linked_user(session)
    if user is None:
        return [messages.link_first_status()]
    report = _owned_report(session, report_id)
    if report is None:
        return [messages.report_not_found()]
    if report.status == "confirmed" and fixed:
        return [messages.resolution_already_confirmed(report.id)]

    target = "confirmed" if fixed else "reopened"
    note = "Resident confirmed resolution" if fixed else "Resident reopened report"
    if partly:
        note = "Resident reported the issue was partly fixed"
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
    return _handle_menu()


def _continue_pending_photo(session, draft):
    draft["defer_photo_check"] = True
    session.draft = draft
    session.state = "awaiting_location"
    session.save(update_fields=["draft", "state", "updated_at"])
    if _draft_has_valid_location(draft):
        return _show_summary_after_location(session)
    return [messages.ask_location()]


def _handle_awaiting_photo(session: ChannelSession, text: str | None, photo_bytes: bytes | None) -> list[str]:
    """Store an incoming photo, check it with AI, then ask for the location."""
    draft = dict(session.draft) if isinstance(session.draft, dict) else {}
    if (text or "").strip().lower() == "continue" and draft.get("image_check") == "error":
        return _continue_pending_photo(session, draft)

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
        hint = _offer_photo_hint(session)
        if hint:
            return [hint]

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
        hint = _offer_photo_hint(session)
        if hint:
            return [hint]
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
        if not draft.get("defer_photo_check") and not _photos_already_checked(draft, len(entries)):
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

    pending = bool(draft.get("defer_photo_check") and draft.get("image_check") == "error")
    if not pending and not _photos_already_checked(draft, len(cleaned_photos)):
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
            pending = True
        else:
            _merge_suggestion(draft, result.get("draft") or {})

    report = Report(
        citizen=user,
        title=str(draft.get("title") or messages.DEFAULT_TITLE)[:160],
        description=str(draft.get("description") or messages.DEFAULT_DESCRIPTION),
        category=draft.get("category") if draft.get("category") in dict(Report.CATEGORIES) else "other",
        latitude=lat,
        longitude=lon,
        address=str(draft.get("location_text") or "")[:255],
        state=state_value[:30],
        photo_check_status="pending" if pending else "checked",
    )
    first_bytes = None
    if cleaned_photos:
        cleaned_photos[0].seek(0)
        first_bytes = cleaned_photos[0].read()
        cleaned_photos[0].seek(0)
        report.image = cleaned_photos[0]
        if pending:
            first_bytes = None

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
            report.image_thumb.save(f"thumb_{report.pk}.jpg", thumb, save=False)
            report.save(update_fields=["image_thumb"])
        for cleaned in cleaned_photos[1:]:
            cleaned.seek(0)
            photo = ReportPhoto(report=report, ai_status="" if pending else "match")
            photo.image.save(cleaned.name, cleaned, save=True)
            extra_thumb = make_thumbnail(photo.image)
            if extra_thumb:
                photo.image_thumb.save(f"thumb_photo_{photo.pk}.jpg", extra_thumb, save=True)
        if not pending:
            privacy_blur.schedule_public_image(report.pk)

    session.state = "start"
    session.draft = {}
    session.save(update_fields=["state", "draft", "updated_at"])

    return [
        messages.report_submitted(
            report.id,
            report.get_category_display(),
            report.get_priority_display(),
            photo_pending=pending,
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
