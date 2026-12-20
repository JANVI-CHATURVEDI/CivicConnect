from django.core.management.base import BaseCommand

from reports import equity
from reports.ai.flags import feature_enabled


class Command(BaseCommand):
    help = (
        "Compute public fix-time equity snapshots for states and coarse "
        "0.05-degree grid cells. Intended for a nightly schedule."
    )

    def handle(self, *args, **options):
        if not feature_enabled("EQUITY"):
            self.stdout.write("AI_FEATURE_EQUITY is disabled; equity snapshots not computed.")
            return
        stored = equity.compute_equity()
        self.stdout.write(
            self.style.SUCCESS(
                f"Stored {stored} equity area snapshot(s); kept the latest "
                f"{equity.SNAPSHOT_RETENTION} daily batches."
            )
        )
