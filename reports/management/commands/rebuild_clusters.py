"""Backfill cluster suggestions for existing reports (supports --limit)."""

from django.core.management.base import BaseCommand

from reports import clustering
from reports.ai.flags import feature_enabled
from reports.models import Report


class Command(BaseCommand):
    help = (
        "Run duplicate/root-cause cluster detection over existing reports so "
        "staff can review proposed issue groups."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maximum number of reports to process (0 means all).",
        )

    def handle(self, *args, **options):
        if not feature_enabled("CLUSTERING"):
            self.stdout.write("AI_FEATURE_CLUSTERING is off; nothing to rebuild.")
            return
        limit = max(0, int(options.get("limit") or 0))
        report_ids = Report.objects.order_by("created_at", "id").values_list("pk", flat=True)
        if limit:
            report_ids = report_ids[:limit]
        processed = 0
        created = 0
        for report_id in report_ids.iterator():
            suggestions = clustering.suggest_clusters(report_id) or []
            created += len(suggestions)
            processed += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {processed} report(s); created {created} suggestion(s)."
            )
        )
