"""Management command to delete the Telegram webhook."""

from django.core.management.base import BaseCommand
from django.conf import settings


class Command(BaseCommand):
    help = "Delete the Telegram webhook."

    def handle(self, *args, **options):
        token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")

        if not token:
            self.stderr.write(
                "Error: TELEGRAM_BOT_TOKEN is not configured. "
                "Set it in .env or environment variables."
            )
            return

        api_url = f"https://api.telegram.org/bot{token}/deleteWebhook"

        import requests

        try:
            response = requests.post(api_url, timeout=10)
            response.raise_for_status()
            result = response.json()

            if result.get("ok"):
                # Clear the Django settings
                if hasattr(settings, "TELEGRAM_WEBHOOK_SECRET"):
                    del settings.TELEGRAM_WEBHOOK_SECRET
                if hasattr(settings, "TELEGRAM_WEBHOOK_PATH_SECRET"):
                    del settings.TELEGRAM_WEBHOOK_PATH_SECRET
                self.stdout.write(
                    self.style.SUCCESS("Telegram webhook deleted successfully.")
                )
            else:
                self.stderr.write(f"Failed to delete webhook: {result}")
        except Exception as exc:
            self.stderr.write(f"Error deleting webhook: {exc}")
