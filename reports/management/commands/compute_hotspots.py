from django.core.management.base import BaseCommand
from django.db import transaction

from reports import prediction
from reports.ai.flags import feature_enabled
from reports.models import HotspotSnapshot


class Command(BaseCommand):
    help = (
        "Store the top 20 historical 0.01-degree drainage/waterlogging cells per "
        "month over the previous 3 years. Historical pattern, not a forecast."
    )

    def handle(self, *args, **options):
        if not feature_enabled("PREDICTION"):
            self.stdout.write("AI_FEATURE_PREDICTION is disabled; hotspots not computed.")
            return
        rows = prediction.hotspot_cells()
        snapshots = [HotspotSnapshot(**row) for row in rows]
        with transaction.atomic():
            HotspotSnapshot.objects.all().delete()
            if snapshots:
                HotspotSnapshot.objects.bulk_create(snapshots)
        self.stdout.write(f"Stored {len(snapshots)} hotspot snapshot(s).")
