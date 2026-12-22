"""Telegram webhook entry point.

This module exposes the webhook endpoint that Telegram uses to send updates.
It is deliberately standalone so it can be wired into django.urls with minimal
configuration.

Webhook requirements:
  • POST-only, @csrf_exempt
  • Verify X-Telegram-Bot-Api-Secret-Token header via hmac.compare_digest
  • Return 403 if secret doesn't match TELEGRAM_WEBHOOK_SECRET
  • If TELEGRAM_WEBHOOK_SECRET is not set, return 404 (feature off)
  • Cache update_id for 1 day to ignore duplicates
  • Return 200 immediately, do work via enqueue(..., queue="default")
"""

import hmac
import json
import logging
import threading

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseNotFound
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from reports.ai.flags import feature_enabled
from reports.channels import messages
from reports.channels.core import process_webhook_update
from reports.channels.telegram import (
    answer_callback_query,
    edit_message_reply_markup,
    edit_message_text,
    extract_callback_query,
    extract_chat_id,
    extract_photo,
    scrub_token,
    send_chat_action,
    send_message,
)

log = logging.getLogger(__name__)

WATCHDOG_SECONDS = 20
BUTTON_MESSAGES_KEY = "telegram:button_messages:{chat_id}"
MAX_REMEMBERED_MESSAGES = 5


def _remember_button_message(chat_id, message_id):
    """Keep the ids of recent messages that still have tappable buttons."""
    if not chat_id or not isinstance(message_id, int):
        return
    key = BUTTON_MESSAGES_KEY.format(chat_id=chat_id)
    ids = cache.get(key) or []
    ids.append(message_id)
    cache.set(key, ids[-MAX_REMEMBERED_MESSAGES:], 24 * 60 * 60)


def _clear_button_messages(chat_id, skip=()):
    """Remove inline keyboards from older messages so they cannot be tapped twice."""
    if not chat_id:
        return
    key = BUTTON_MESSAGES_KEY.format(chat_id=chat_id)
    for message_id in cache.get(key) or []:
        if message_id not in skip:
            edit_message_reply_markup(chat_id, message_id)
    cache.delete(key)


def _markup_for(reply):
    """Convert a reply's inline keyboard metadata into Telegram markup."""
    keyboard = getattr(reply, "keyboard", None)
    if not keyboard:
        return None
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": data} for label, data in row] for row in keyboard
        ]
    }


class UpdateWatchdog:
    """Send one 'still working' notice when an update takes too long.

    The webhook processes updates synchronously, so a timer runs alongside the
    work. ``mark_sent`` is called after every outbound message; once anything
    was sent the watchdog stays quiet. ``_fire`` sends at most one notice.
    """

    def __init__(
        self,
        chat_id,
        seconds=WATCHDOG_SECONDS,
        send=send_message,
        timer_factory=threading.Timer,
    ):
        self.chat_id = chat_id
        self.seconds = seconds
        self._send = send
        self._timer_factory = timer_factory
        self._timer = None
        self._sent = False
        self._fired = False

    def start(self):
        if not self.chat_id:
            return
        self._timer = self._timer_factory(self.seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def mark_sent(self):
        self._sent = True

    def _fire(self):
        if self._sent or self._fired:
            return
        self._fired = True
        self._send(self.chat_id, messages.watchdog())

    def cancel(self):
        if self._timer is not None:
            self._timer.cancel()


def _send_replies(chat_id, replies, placeholder_id=None, watchdog=None):
    """Send replies, editing the photo placeholder for the first result.

    Returns True when at least one non-empty reply was delivered.
    """
    sent_any = False
    for index, reply in enumerate(replies):
        if not reply or not str(reply).strip():
            continue
        markup = _markup_for(reply)
        delivered = False
        delivered_id = None
        if index == 0 and isinstance(placeholder_id, int):
            delivered = edit_message_text(chat_id, placeholder_id, reply, reply_markup=markup)
            if delivered:
                delivered_id = placeholder_id
        if not delivered:
            delivered_id = send_message(chat_id, reply, reply_markup=markup)
        if markup:
            _remember_button_message(chat_id, delivered_id)
        sent_any = True
        if watchdog is not None:
            watchdog.mark_sent()
    return sent_any


@csrf_exempt
@require_POST
def telegram_webhook(request, webhook_path_secret: str):
    """Handle incoming Telegram updates.

    URL pattern: /channels/telegram/webhook/<TELEGRAM_WEBHOOK_PATH_SECRET>/
    """
    # If no webhook secret is configured, the feature is off → 404
    expected_secret = getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "")
    if (
        not feature_enabled("CHANNELS")
        or not getattr(settings, "TELEGRAM_BOT_TOKEN", "")
        or not expected_secret
    ):
        return HttpResponseNotFound("Telegram webhook not configured")

    # Verify the secret token from the header and the one in the URL path
    header_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(header_secret, expected_secret) or not hmac.compare_digest(
        webhook_path_secret, expected_secret
    ):
        return HttpResponseForbidden("Invalid webhook secret")

    # Parse the update body
    try:
        update_body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        log.warning("Failed to parse Telegram webhook JSON body")
        return HttpResponse("Invalid payload", status=400)

    # Check for duplicate update_id (cache for 1 day)
    update_id = update_body.get("update_id")
    if update_id is not None:
        cache_key = f"telegram:update_id:{update_id}"
        if not cache.add(cache_key, True, timeout=24 * 60 * 60):
            # Telegram retries deliveries. The first copy was already
            # answered, so staying silent here is the only allowed no-reply
            # case; answering again would double every message.
            log.info("Ignoring duplicate Telegram update_id: %s", update_id)
            return HttpResponse("OK", status=200)

    chat_id = extract_chat_id(update_body)
    watchdog = UpdateWatchdog(chat_id)
    placeholder_id = None
    try:
        watchdog.start()
        callback = extract_callback_query(update_body)
        if callback:
            # Stop the button spinner immediately, before any slow work.
            answer_callback_query(callback.get("id"))
        callback_message_id = ((callback or {}).get("message") or {}).get("message_id")
        if callback_message_id:
            # The tapped message must not keep working buttons.
            edit_message_reply_markup(chat_id, callback_message_id)
        _clear_button_messages(chat_id, skip=(callback_message_id,))
        if chat_id is not None:
            send_chat_action(chat_id)
        if extract_photo(update_body) and chat_id is not None:
            # One message per event: send the placeholder now and edit it
            # with the result instead of adding a second bubble.
            placeholder_id = send_message(chat_id, messages.photo_checking())
            watchdog.mark_sent()
        replies = process_webhook_update(update_body)
        if not _send_replies(chat_id, replies, placeholder_id=placeholder_id, watchdog=watchdog):
            # Every update must get a visible answer; never stay silent.
            _send_replies(chat_id, [messages.menu()], watchdog=watchdog)
    except Exception as exc:  # the webhook must always answer with 200
        # Log the real error type and text, with the bot token scrubbed and
        # no user identifiers or message contents.
        log.error(
            "Telegram update processing failed (%s): %s",
            type(exc).__name__,
            scrub_token(exc),
        )
        _send_replies(chat_id, [messages.generic_error()])
    finally:
        watchdog.cancel()

    # Always return 200 immediately
    return HttpResponse("OK", status=200)


# For backwards compatibility / alternative import path
telegram_webhook_view = telegram_webhook
