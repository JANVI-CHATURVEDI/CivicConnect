"""Rebuild blurred public photos for existing reports (supports --limit)."""

from django.core.management.base import BaseCommand

from reports.ai.flags import feature_enabled
from reports.models import Report
from reports.privacy_blur import build_public_image


class Command(BaseCommand):
    help = "Build or rebuild blurred public photos for reports with an original image."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maximum number of reports to process (0 means all).",
        )

    def handle(self, *args, **options):
        if not feature_enabled("PUBLIC_BLUR"):
            self.stdout.write("AI_FEATURE_PUBLIC_BLUR is off; nothing to rebuild.")
            return
        limit = max(0, int(options.get("limit") or 0))
        queryset = (
            Report.objects.exclude(image="")
            .exclude(image__isnull=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        if limit:
            queryset = queryset[:limit]
        processed = 0
        ready = 0
        pending = 0
        withheld = 0
        for report_id in queryset.iterator():
            build_public_image(report_id)
            status = (
                Report.objects.filter(pk=report_id)
                .values_list("public_image_status", flat=True)
                .first()
            )
            if status == "ready":
                ready += 1
            elif status == "withheld":
                withheld += 1
            else:
                pending += 1
            processed += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {processed} public photo(s): "
                f"{ready} ready, {pending} pending, {withheld} withheld."
            )
        )
