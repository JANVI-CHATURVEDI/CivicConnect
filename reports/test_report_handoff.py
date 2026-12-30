from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from reports.test_upload_fixture import sample_report_photo

from . import views
from .lifecycle import transition_report
from .models import Report, StatusEvent
from .roles import get_profile


@override_settings(GEMINI_API_KEY="")
class ReportHandoffTests(TestCase):
    def setUp(self):
        self.resident = User.objects.create_user("handoff-resident")
        self.admin = User.objects.create_user("handoff-admin", is_staff=True)
        self.profile = get_profile(self.admin)
        self.profile.role = "admin"
        self.profile.state = "UP"
        self.profile.save()
        self.report = Report.objects.create(
            citizen=self.resident,
            title="Damaged public road",
            category="road",
            description="A pothole outside the public market",
            state="UP",
            latitude=26.85,
            longitude=80.95,
            priority="high",
        )
        self.client.force_login(self.resident)

    def edit_payload(self):
        return {
            "title": "Updated report title",
            "description": self.report.description,
            "category": "road",
            "state": "UP",
            "priority": "medium",
            "latitude": "26.85",
            "longitude": "80.95",
        }

    def test_staff_acknowledgement_during_edit_wins(self):
        run_analysis = views._run_analysis_and_apply

        def staff_accepts_before_edit_save(report, *args, **kwargs):
            transition_report(self.report, "acknowledged", self.admin, self.profile)
            return run_analysis(report, *args, **kwargs)

        with patch.object(views, "_run_analysis_and_apply", side_effect=staff_accepts_before_edit_save):
            response = self.client.post(reverse("edit_report", args=[self.report.pk]), self.edit_payload())

        self.assertRedirects(response, reverse("detail", args=[self.report.pk]))
        original_title = self.report.title
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "acknowledged")
        self.assertEqual(self.report.title, original_title)
        self.assertEqual(StatusEvent.objects.get(report=self.report).new_status, "acknowledged")

    def test_stale_delete_cannot_remove_acknowledged_report(self):
        get_report = views.get_object_or_404

        def staff_accepts_after_initial_read(queryset, *args, **kwargs):
            result = get_report(queryset, *args, **kwargs)
            if queryset is Report:
                transition_report(self.report, "acknowledged", self.admin, self.profile)
            return result

        with patch.object(views, "get_object_or_404", side_effect=staff_accepts_after_initial_read):
            response = self.client.post(reverse("delete_report", args=[self.report.pk]))

        self.assertRedirects(response, reverse("detail", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "acknowledged")

    def test_mismatched_state_waits_in_manual_routing(self):
        payload = self.edit_payload() | {
            "latitude": "19.076",
            "longitude": "72.8777",
            "image": sample_report_photo(),
        }
        with patch(
            "reports.services.geocode.reverse_geocode",
            return_value=({"state": "MH", "country_code": "in"}, 200),
        ):
            response = self.client.post(reverse("new"), payload)

        self.assertEqual(response.status_code, 302)
        report = Report.objects.exclude(pk=self.report.pk).get()
        self.assertEqual((report.state, report.routing_issue), ("UP", "mismatch"))
        preview = reverse("public_report_preview", args=[report.pk])
        self.assertEqual(self.client.get(preview).status_code, 404)
        self.client.force_login(self.admin)
        queue = self.client.get(reverse("dashboard"), {"attention": "routing"})
        self.assertContains(queue, report.title)
        self.assertNotContains(queue, self.report.title)
        officer = User.objects.create_user("routing-officer")
        profile = get_profile(officer)
        profile.role, profile.state = "officer", "UP"
        profile.save()
        self.client.post(reverse("assign_report", args=[report.pk]), {"officer": officer.pk})
        report.refresh_from_db()
        self.assertIsNone(report.assigned_to_id)

    def test_web_and_api_require_photo_for_new_reports(self):
        web = self.client.post(reverse("new"), self.edit_payload())
        self.assertContains(web, "Attach a photo")
        api = self.client.post(reverse("api-reports-list"), self.edit_payload())
        self.assertEqual(api.status_code, 400)
        self.assertIn("image", api.json())
        self.assertEqual(Report.objects.count(), 1)

    def test_submission_key_replays_receipt_without_another_photo(self):
        from uuid import uuid4

        payload = self.edit_payload() | {"submission_key": str(uuid4())}
        first = self.client.post(reverse("new"), payload | {"image": sample_report_photo()})
        self.assertEqual(first.status_code, 302)
        retry = self.client.post(reverse("new"), payload)
        self.assertRedirects(retry, first.url)
        report = Report.objects.get(submission_key=payload["submission_key"])
        self.assertEqual(StatusEvent.objects.filter(report=report).count(), 1)

    def test_duplicate_link_uses_public_preview(self):
        duplicate = Report.objects.create(
            citizen=self.admin,
            title="Another road report",
            category="road",
            latitude=26.85,
            longitude=80.95,
            state="UP",
        )
        self.report.duplicate_of = duplicate
        self.report.save(update_fields=["duplicate_of"])
        preview = reverse("public_report_preview", args=[duplicate.pk])
        self.assertContains(self.client.get(reverse("detail", args=[self.report.pk])), preview + "?view=page")
        self.client.logout()
        self.assertContains(self.client.get(preview + "?view=page"), duplicate.title)

    def test_resident_notified_on_assignment_and_reassignment_only(self):
        officers = [User.objects.create_user(f"new-officer-{i}") for i in range(2)]
        for officer in officers:
            profile = get_profile(officer)
            profile.role, profile.state = "officer", "UP"
            profile.save()
        self.client.force_login(self.admin)
        for officer in [officers[0], officers[1], officers[1]]:
            self.client.post(reverse("assign_report", args=[self.report.pk]), {"officer": officer.pk})
        notices = list(self.resident.notifications.filter(report=self.report).order_by("pk"))
        self.assertEqual(len(notices), 2)
        self.assertIn("was assigned", notices[0].message)
        self.assertIn("was reassigned", notices[1].message)

    def test_resident_urgency_does_not_set_sla_priority(self):
        response = self.client.post(
            reverse("new"),
            self.edit_payload() | {"resident_urgency": "critical", "image": sample_report_photo()},
        )
        self.assertEqual(response.status_code, 302)
        report = Report.objects.exclude(pk=self.report.pk).get()
        self.assertEqual(report.resident_urgency, "critical")
        self.assertNotEqual(report.priority, report.resident_urgency)
        self.assertIsNotNone(report.sla_due)

    def test_repair_outcome_controls_status_independently_of_rating(self):
        self.report.status = "resolved"
        self.report.save(update_fields=["status"])
        confirm = reverse("confirm_report", args=[self.report.pk])
        reopen = reverse("reopen_report", args=[self.report.pk])
        self.client.post(confirm, {"rating": "5"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "resolved")
        self.client.post(confirm, {"outcome": "partly", "rating": "5"})
        self.report.refresh_from_db()
        self.assertEqual((self.report.status, self.report.rating), ("reopened", 5))
        self.report.status = "resolved"
        self.report.save(update_fields=["status"])
        self.client.post(confirm, {"outcome": "fixed", "rating": "1"})
        self.report.refresh_from_db()
        self.assertEqual((self.report.status, self.report.rating), ("confirmed", 1))
        self.assertContains(self.client.get(reverse("detail", args=[self.report.pk])), reopen)

    def test_public_preview_redacts_private_contact_details(self):
        self.report.title = (
            "Water leak near the market, resident: Sample Name; example@example.test; +91 98765 43210"
        )
        self.report.save(update_fields=["title"])
        self.client.logout()
        preview = self.client.get(reverse("public_report_preview", args=[self.report.pk])).json()
        self.assertIn("Water leak near the market", preview["title"])
        for value in ("Sample Name", "example@example.test", "98765 43210"):
            self.assertNotIn(value, preview["title"])

    def test_resolved_last_30_days_uses_resolution_date(self):
        from datetime import timedelta

        from django.core.cache import cache
        from django.utils import timezone

        now = timezone.now()
        Report.objects.filter(pk=self.report.pk).update(
            status="resolved",
            created_at=now - timedelta(days=120),
            resolved_at=now - timedelta(days=2),
        )
        cache.clear()
        self.client.logout()
        page = self.client.get(reverse("public_reports"), {"period": "30d", "state": "UP"})
        self.assertEqual(page.context["summary"]["total"], 0)
        self.assertEqual(page.context["summary"]["resolved_last_30_days"], 1)
        self.assertContains(page, "Resolved in the last 30 days")

    def test_unassigned_queue_and_overdue_escalation_only_once(self):
        from datetime import timedelta
        from io import StringIO

        from django.core.management import call_command
        from django.utils import timezone

        superadmin = User.objects.create_superuser("queue-super")
        self.report.sla_due = timezone.now() - timedelta(hours=1)
        self.report.save(update_fields=["sla_due"])
        self.client.force_login(self.admin)
        queue = self.client.get(reverse("dashboard"), {"attention": "unassigned"})
        self.assertContains(queue, self.report.title)
        self.assertContains(queue, "Overdue")
        for _ in range(2):
            call_command("escalate_stale_reports", stdout=StringIO())
        self.assertEqual(
            superadmin.notifications.filter(report=self.report, message__contains="past its SLA").count(), 1
        )
        self.assertFalse(
            self.admin.notifications.filter(report=self.report, message__contains="past its SLA").exists()
        )

    def test_no_active_state_admin_routes_intake_notice_to_superadmin(self):
        superadmin = User.objects.create_superuser("intake-super")
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        payload = self.edit_payload() | {"image": sample_report_photo()}
        with patch(
            "reports.services.geocode.reverse_geocode",
            return_value=({"state": "UP", "country_code": "in"}, 200),
        ):
            self.assertEqual(self.client.post(reverse("new"), payload).status_code, 302)
        report = Report.objects.exclude(pk=self.report.pk).get()
        self.assertTrue(
            superadmin.notifications.filter(
                report=report, message__contains="waiting for an officer"
            ).exists()
        )
        self.assertFalse(self.admin.notifications.filter(report=report).exists())

    def test_uncertain_location_is_saved_and_reviewed_by_superadmin(self):
        superadmin = User.objects.create_superuser("routing-super")
        with patch("reports.services.geocode.reverse_geocode", return_value=({}, 503)):
            response = self.client.post(
                reverse("new"), self.edit_payload() | {"image": sample_report_photo()}
            )
        self.assertEqual(response.status_code, 302)
        report = Report.objects.exclude(pk=self.report.pk).get()
        self.assertEqual(report.routing_issue, "unclear")
        route = reverse("review_routing", args=[report.pk])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(route, {"state": "MH"}).status_code, 403)
        self.client.force_login(superadmin)
        self.assertEqual(self.client.post(route, {"state": "MH"}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual((report.state, report.routing_issue), ("MH", ""))

    def test_pending_photo_review_is_scoped_and_audited(self):
        self.report.photo_check_status = "pending"
        self.report.save(update_fields=["photo_check_status"])
        review = reverse("review_submission_photo", args=[self.report.pk])
        self.assertEqual(self.client.post(review, {"decision": "approve"}).status_code, 403)
        self.client.force_login(self.admin)
        self.client.post(review, {"decision": "reject", "reason": "Photo is too dark"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.photo_check_status, "rejected")
        self.assertEqual(self.report.photo_check_note, "Photo is too dark")
        self.assertTrue(
            StatusEvent.objects.filter(report=self.report, note__contains="Photo rejected").exists()
        )
