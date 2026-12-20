"""Management command to set the Telegram webhook URL and secret token."""

import json

from django.core.management.base import BaseCommand
from django.conf import settings


class Command(BaseCommand):
    help = "Set the Telegram webhook URL and secret token."

    def add_arguments(self, parser):
        parser.add_argument(
            "url",
            type=str,
            help="The public URL where the Telegram webhook should be set (e.g. https://example.com/channels/telegram/webhook/abc123/)",
        )
        parser.add_argument(
            "secret_token",
            type=str,
            help="The secret token to validate incoming webhook updates",
        )

    def handle(self, *args, **options):
        url = options["url"]
        secret_token = options["secret_token"]

        # Construct the full webhook URL with the secret token
        # Telegram's setWebhook expects the URL without the bot token embedded
        webhook_full_url = f"{url}"

        # Prepare the request to Telegram API
        token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
        if not token:
            self.stderr.write(
                "Error: TELEGRAM_BOT_TOKEN is not configured. "
                "Set it in .env or environment variables."
            )
            return

        api_url = f"https://api.telegram.org/bot{token}/setWebhook"

        payload = {
            "url": webhook_full_url,
            "secret_token": secret_token,
        }

        import requests

        try:
            response = requests.post(api_url, json=payload, timeout=10)
            response.raise_for_status()
            result = response.json()

            if result.get("ok"):
                # Update Django settings in memory (note: can't persist to .env at runtime)
                # We just update the module-level settings dict
                settings.TELEGRAM_WEBHOOK_SECRET = secret_token
                settings.TELEGRAM_WEBHOOK_PATH_SECRET = url.rstrip("/").split("/")[-1]
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Telegram webhook set successfully:\n"
                        f"  URL: {webhook_full_url}\n"
                        f"  Secret token: {secret_token}"
                    )
                )
            else:
                self.stderr.write(
                    f"Failed to set webhook: {result}"
                )
        except Exception as exc:
            self.stderr.write(f"Error setting webhook: {exc}")
