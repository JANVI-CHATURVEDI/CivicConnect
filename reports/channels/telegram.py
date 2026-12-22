"""Telegram adapter: the only module in ``reports.channels`` that talks HTTP.

All other channel code depends on the small extraction/helper functions here,
which are pure (or cache/HTTP) and easy to test with ``requests`` mocked.
"""

import logging

import requests
from django.conf import settings

log = logging.getLogger(__name__)

HTTP_TIMEOUT = 10
MAX_PHOTO_BYTES = 5 * 1024 * 1024
CHAT_RATE_LIMIT = "20/m"
DAILY_REPORT_LIMIT = "5/d"


def bot_token() -> str:
    """Return the configured Telegram bot token (empty string when unset)."""
    return getattr(settings, "TELEGRAM_BOT_TOKEN", "") or ""


def scrub_token(text) -> str:
    """Remove the bot token from a string before it is logged."""
    value = str(text)
    token = bot_token()
    return value.replace(token, "<bot-token>") if token else value


def _api_url(method: str) -> str:
    return f"https://api.telegram.org/bot{bot_token()}/{method}"


def extract_update_id(update):
    """Return the update's ``update_id``, or None."""
    return update.get("update_id") if isinstance(update, dict) else None


def extract_message(update):
    """Return the message dict from any message-like update, or None."""
    if not isinstance(update, dict):
        return None
    return update.get("message") or update.get("edited_message") or update.get("channel_post")


def extract_user_id(update):
    """Return the sender's Telegram user id, or None."""
    message = extract_message(update) or {}
    sender = message.get("from") or {}
    return sender.get("id")


def extract_chat_id(update):
    """Return the chat id for a message or callback query, or None."""
    message = extract_message(update) or {}
    chat = message.get("chat") or {}
    if chat.get("id") is not None:
        return chat["id"]
    callback = extract_callback_query(update) or {}
    callback_message = callback.get("message") or {}
    return (callback_message.get("chat") or {}).get("id")


def extract_photo(update):
    """Return the photo size list (largest last), or None."""
    message = extract_message(update) or {}
    photos = message.get("photo")
    return photos if isinstance(photos, list) else None


def extract_caption(update):
    """Return the message caption, or None."""
    message = extract_message(update) or {}
    caption = message.get("caption")
    return caption if isinstance(caption, str) else None


def extract_location(update):
    """Return ``{"lat": float, "lng": float}`` from a location message, or None."""
    message = extract_message(update) or {}
    location = message.get("location")
    if not isinstance(location, dict):
        return None
    lat, lng = location.get("latitude"), location.get("longitude")
    if lat is None or lng is None:
        return None
    return {"lat": float(lat), "lng": float(lng)}


def extract_callback_query(update):
    """Return the callback query dict from a button press, or None."""
    callback = update.get("callback_query") if isinstance(update, dict) else None
    return callback if isinstance(callback, dict) else None


def extract_callback_data(update):
    """Return the pressed button's payload, or None."""
    callback = extract_callback_query(update) or {}
    data = callback.get("data")
    return data if isinstance(data, str) else None


def download_photo(file_id, file_size=0):
    """Download a Telegram photo (5 MB cap, 10 s timeout).

    Returns the raw bytes, or None when the token/file_id is missing, the
    photo is too large, or the HTTP call fails. The bot token is never logged.
    """
    if not file_id or not bot_token():
        return None
    try:
        if file_size and int(file_size) > MAX_PHOTO_BYTES:
            return None
    except (TypeError, ValueError):
        file_size = 0
    try:
        response = requests.get(_api_url("getFile"), params={"file_id": file_id}, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        payload = response.json() or {}
        file_path = (payload.get("result") or {}).get("file_path")
        if not file_path:
            return None
        file_response = requests.get(
            f"https://api.telegram.org/file/bot{bot_token()}/{file_path}",
            timeout=HTTP_TIMEOUT,
        )
        file_response.raise_for_status()
        data = file_response.content
        if not data or len(data) > MAX_PHOTO_BYTES:
            return None
        return data
    except Exception as exc:
        log.warning("Telegram photo download failed: %s", scrub_token(exc))
        return None


def send_message(chat_id, text, reply_markup=None):
    """Send a text message to a chat.

    Returns the Telegram ``message_id`` on success, ``True`` when the API
    response has no id, and ``False`` on failure.
    """
    if not chat_id or not bot_token():
        return False
    try:
        payload = {"chat_id": chat_id, "text": str(text)[:4096]}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        response = requests.post(
            _api_url("sendMessage"),
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        body = response.json() or {}
        return (body.get("result") or {}).get("message_id") or True
    except Exception as exc:
        log.warning("Failed to send Telegram message: %s", scrub_token(exc))
        return False


def edit_message_text(chat_id, message_id, text, reply_markup=None):
    """Edit a previously sent message. Returns True on success."""
    if not chat_id or not message_id or not bot_token():
        return False
    try:
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": str(text)[:4096],
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        response = requests.post(
            _api_url("editMessageText"),
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Failed to edit Telegram message: %s", scrub_token(exc))
        return False


def edit_message_reply_markup(chat_id, message_id, reply_markup=None):
    """Replace a message's inline keyboard, or remove it when omitted."""
    if not chat_id or not message_id or not bot_token():
        return False
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reply_markup": reply_markup if reply_markup is not None else {"inline_keyboard": []},
    }
    try:
        response = requests.post(
            _api_url("editMessageReplyMarkup"),
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Failed to edit Telegram reply markup: %s", scrub_token(exc))
        return False


def send_chat_action(chat_id, action="typing"):
    """Show a chat action (typing by default) so the user sees progress."""
    if not chat_id or not bot_token():
        return False
    try:
        response = requests.post(
            _api_url("sendChatAction"),
            json={"chat_id": chat_id, "action": action},
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Failed to send Telegram chat action: %s", scrub_token(exc))
        return False


def answer_callback_query(callback_query_id, text=None):
    """Stop the button spinner and optionally show a short notice."""
    if not callback_query_id or not bot_token():
        return False
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = str(text)[:200]
    try:
        response = requests.post(
            _api_url("answerCallbackQuery"),
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Failed to answer Telegram callback: %s", scrub_token(exc))
        return False


def set_my_commands(commands=None):
    """Register the bot's command list with Telegram. Returns True on success."""
    if not bot_token():
        return False
    if commands is None:
        from . import messages

        commands = messages.COMMANDS
    payload = {
        "commands": [{"command": command, "description": description} for command, description in commands]
    }
    try:
        response = requests.post(
            _api_url("setMyCommands"),
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return True
    except Exception as exc:
        log.warning("Failed to set Telegram commands: %s", scrub_token(exc))
        return False


def check_chat_rate_limit(chat_id):
    """Return True while the chat stays under 20 messages/minute."""
    from reports.ratelimit import exceeded

    return not exceeded(f"telegram:chat:{chat_id}", CHAT_RATE_LIMIT)


def check_user_daily_report_limit(user_id):
    """Return True while the user stays under 5 new reports/day."""
    from reports.ratelimit import exceeded

    return not exceeded(f"report:{user_id}", DAILY_REPORT_LIMIT)


class TelegramAdapter:
    """Telegram-specific adapter implementing the ChannelAdapter interface."""

    name = "telegram"

    def _get_channel_adapter(self):
        from reports.channels.base import ChannelAdapter

        return ChannelAdapter

    def send_text(self, inp: dict) -> None:
        """Send a plain text message to the Telegram chat."""
        send_message(inp.get("external_id", ""), inp.get("text", ""))

    def send_buttons(self, inp: dict) -> None:
        """Send a text message listing reply buttons."""
        buttons = inp.get("buttons", [])
        labels = " | ".join(buttons) if buttons else ""
        send_message(
            inp.get("external_id", ""),
            f"{inp.get('text', '')}\n\nButtons: {labels}" if labels else inp.get("text", ""),
        )

    def download_photo(self, inp: dict) -> bytes:
        """Download a photo by Telegram file_id (5 MB cap, 10 s timeout)."""
        return download_photo(inp.get("file_id", ""), inp.get("file_size", 0))
