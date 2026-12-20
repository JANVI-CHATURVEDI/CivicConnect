from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from reports import notifications, prediction
from reports.ai.flags import feature_enabled
from reports.models import Report


class Command(BaseCommand):
    help = (
        "Notify assigned officers (or state admins when unassigned) once per open "
        f"report predicted to have {prediction.RISK_NOTIFY_THRESHOLD:.0f}% or higher "
        "SLA breach risk. Intended to run daily via cron or Task Scheduler."
    )

    def handle(self, *args, **options):
        if not feature_enabled("PREDICTION"):
            self.stdout.write("AI_FEATURE_PREDICTION is disabled; no risk alerts sent.")
            return
        now = timezone.now()
        tables = prediction.PredictionTables.load()
        candidates = (
            Report.objects.exclude(status__in=("resolved", "confirmed"))
            .filter(risk_notified_at__isnull=True)
            .select_related("assigned_to")
            .order_by("id")
        )
        notified = 0
        for report in candidates.iterator():
            risk = prediction.breach_risk(report, tables=tables, now=now)
            if not risk or risk["percent"] < prediction.RISK_NOTIFY_THRESHOLD:
                continue
            recipients = notifications.sla_risk_recipients(report)
            if not recipients:
                continue
            with transaction.atomic():
                locked = (
                    Report.objects.select_for_update()
                    .only("id", "risk_notified_at")
                    .get(pk=report.pk)
                )
                if locked.risk_notified_at is not None:
                    continue
                locked.risk_notified_at = now
                locked.save(update_fields=["risk_notified_at"])
            notifications.notify_sla_risk(report, recipients, risk)
            notified += 1
        self.stdout.write(f"Sent {notified} SLA risk notification(s).")
