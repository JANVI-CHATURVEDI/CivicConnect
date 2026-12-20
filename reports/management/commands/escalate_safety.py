"""Escalate unacknowledged safety-critical reports.

Run every 5 minutes from cron / Windows Task Scheduler, for example:

    */5 * * * * cd /srv/civicconnect && venv/bin/python manage.py escalate_safety

Stage 1: unacknowledged after SAFETY_ACK_MINUTES (default 30) notifies the
state admins and superadmins once and sets safety_escalated_at.
Stage 2: still unacknowledged after double that time notifies superadmins
once again.
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from reports import safety
from reports.ai.flags import feature_enabled
from reports.models import Report


class Command(BaseCommand):
    help = (
        "Escalates unacknowledged safety-critical reports. Intended to run "
        "every 5 minutes via cron or Windows Task Scheduler."
    )

    def handle(self, *args, **options):
        if not feature_enabled("SAFETY_LANE"):
            self.stdout.write("Safety lane is disabled; skipping escalation.")
            return

        ack_minutes = getattr(settings, "SAFETY_ACK_MINUTES", 30)
        try:
            ack_minutes = float(ack_minutes)
        except (TypeError, ValueError):
            ack_minutes = 30.0
        if ack_minutes <= 0:
            ack_minutes = 30.0

        now = timezone.now()
        first_cutoff = now - timedelta(minutes=ack_minutes)
        second_cutoff = now - timedelta(minutes=2 * ack_minutes)
        base = (
            Report.objects.filter(safety_critical=True, safety_ack_at__isnull=True)
            .exclude(status__in=("resolved", "confirmed"))
        )

        first_count = 0
        for report in base.filter(
            safety_escalated_at__isnull=True,
            created_at__lte=first_cutoff,
        ).only("pk"):
            with transaction.atomic():
                locked = Report.objects.select_for_update().get(pk=report.pk)
                if locked.safety_ack_at or locked.safety_escalated_at:
                    continue
                locked.safety_escalated_at = now
                locked.save(update_fields=["safety_escalated_at", "updated_at"])
                report_pk = locked.pk
            safety.escalate_report(report_pk, 1)
            first_count += 1

        second_count = 0
        for report in base.filter(
            safety_escalated_at__isnull=False,
            safety_escalated_again_at__isnull=True,
            created_at__lte=second_cutoff,
        ).only("pk"):
            with transaction.atomic():
                locked = Report.objects.select_for_update().get(pk=report.pk)
                if (
                    locked.safety_ack_at
                    or locked.safety_escalated_again_at
                    or not locked.safety_escalated_at
                ):
                    continue
                locked.safety_escalated_again_at = now
                locked.save(update_fields=["safety_escalated_again_at", "updated_at"])
                report_pk = locked.pk
            safety.escalate_report(report_pk, 2)
            second_count += 1

        self.stdout.write(
            f"Escalated {first_count} safety report(s) to state admins/superadmins; "
            f"{second_count} to superadmins."
        )
