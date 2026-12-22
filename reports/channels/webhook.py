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

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseNotFound
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from reports.ai.flags import feature_enabled
from reports.channels.core import process_webhook_update, reply_markup_for_session
from reports.channels.telegram import extract_chat_id, send_message

log = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def telegram_webhook(request, webhook_path_secret: str):
    """Handle incoming Telegram updates.

    URL pattern: /channels/telegram/webhook/<TELEGRAM_WEBHOOK_PATH_SECRET>/
    """
    # If no webhook secret is configured, the feature is off → 404
    expected_secret = getattr(
        settings, "TELEGRAM_WEBHOOK_SECRET", ""
    )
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
            log.info("Ignoring duplicate Telegram update_id: %s", update_id)
            return HttpResponse("OK", status=200)

    # Process the update through the core state machine
    replies = process_webhook_update(update_body)

    # Send each reply back to the chat; a send failure must not fail the webhook.
    if replies:
        chat_id = extract_chat_id(update_body)
        markup = reply_markup_for_session("telegram", str(chat_id)) if chat_id is not None else None
        for index, reply in enumerate(replies):
            if reply and str(reply).strip():
                is_last = index == len(replies) - 1
                send_message(chat_id, reply, reply_markup=markup if is_last else None)

    # Always return 200 immediately
    return HttpResponse("OK", status=200)


# For backwards compatibility / alternative import path
telegram_webhook_view = telegram_webhook
