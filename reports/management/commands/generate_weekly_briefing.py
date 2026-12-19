from datetime import date

from django.core.management.base import BaseCommand, CommandError

from reports import briefing
from reports.ai.flags import feature_enabled


class Command(BaseCommand):
    help = "Generate or update the public weekly Civic Pulse briefing."

    def add_arguments(self, parser):
        parser.add_argument(
            "--week-start",
            dest="week_start",
            default="",
            help="Optional Monday date in YYYY-MM-DD form (defaults to this week).",
        )

    def handle(self, *args, **options):
        if not feature_enabled("ANALYST"):
            self.stdout.write("AI_FEATURE_ANALYST is disabled; no briefing generated.")
            return
        week_start = None
        raw = (options.get("week_start") or "").strip()
        if raw:
            try:
                week_start = date.fromisoformat(raw)
            except ValueError as exc:
                raise CommandError("--week-start must be a date in YYYY-MM-DD form.") from exc
        record = briefing.generate_briefing(week_start)
        self.stdout.write(
            f"Generated weekly briefing for {record.week_start.isoformat()} ({record.source})."
        )
