"""Management command to register the bot's command menu with Telegram."""

from django.conf import settings
from django.core.management.base import BaseCommand

from reports.channels import messages
from reports.channels.telegram import set_my_commands


class Command(BaseCommand):
    help = "Register the Telegram bot command menu (setMyCommands)."

    def handle(self, *args, **options):
        if not getattr(settings, "TELEGRAM_BOT_TOKEN", ""):
            self.stderr.write(
                "Error: TELEGRAM_BOT_TOKEN is not configured. Set it in .env or environment variables."
            )
            return

        if set_my_commands(messages.COMMANDS):
            self.stdout.write(self.style.SUCCESS("Telegram commands set successfully."))
        else:
            self.stderr.write("Failed to set Telegram commands.")
