from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core import mail
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from reports.test_upload_fixture import sample_report_photo

from . import public
from .ai import duplicates, gemini_client, rule_engine, service
from .models import Comment, Notification, Profile, Report, StatusEvent, Vote
from .permissions import staff_scope
from .roles import get_profile


@override_settings(GEMINI_API_KEY="")
class AiUtilsTests(TestCase):
    def test_gemini_analyze_returns_none_without_key(self):
        self.assertIsNone(gemini_client.gemini_analyze("Pothole", "Big pothole"))

    def test_rule_engine_priority_scoring(self):
        urgency, hits, _sensitive = rule_engine.text_urgency("Fire near electric pole", "urgent danger fire")
        _score, label, reasons = rule_engine.priority_score(severity=75, urgency=urgency, category="light")
        self.assertIn(label, ("high", "critical"))
        self.assertTrue(hits)
        self.assertTrue(reasons)

    def test_vague_report_flagged(self):
        analysis = service.analyze_report(title="x", description="")
        self.assertEqual(analysis["flag"], "vague")

    def test_good_report_not_flagged(self):
        analysis = service.analyze_report(
            title="Pothole on Main Street",
            description="Deep pothole causing traffic jams every morning",
        )
        self.assertEqual(analysis["flag"], "ok")

    @patch("reports.ai.gemini_client.requests.post")
    def test_gemini_vision_includes_image_in_payload(self, mock_post):
        mock_response = MagicMock()
        mock_response.raise_for_status = lambda: None
        mock_response.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": '{"category":"road","priority":"high","severity":78,'
                                '"department":"Roads Dept.","flag":"ok","caption":"Pothole",'
                                '"hazards":[],"photo_match":"match","confidence":0.8}'
                            }
                        ]
                    }
                }
            ]
        }
        mock_post.return_value = mock_response

        with patch("reports.ai.gemini_client.settings") as mock_settings:
            mock_settings.GEMINI_API_KEY = "TEST-key"
            mock_settings.GEMINI_MODEL = "gemini-2.0-flash"
            mock_settings.GEMINI_TIMEOUT_S = 12
            result = gemini_client.gemini_analyze(
                "Pothole", "desc", image_bytes=b"fakejpeg", image_mime_type="image/jpeg"
            )

        sent_payload = mock_post.call_args.kwargs["json"]
        parts = sent_payload["contents"][0]["parts"]
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "image/jpeg")
        self.assertEqual(result["category"], "road")

    def test_haversine_distance_is_small_for_nearby_points(self):
        distance = duplicates.haversine_distance_m(28.6139, 77.2090, 28.6140, 77.2091)
        self.assertLess(distance, 50)


class RoleHierarchyTests(TestCase):
    def test_superuser_auto_promoted_to_superadmin(self):
        superuser = User.objects.create_superuser("boss", "boss@example.com", "SuperPass123")
        self.assertEqual(get_profile(superuser).role, "superadmin")

    def test_regular_user_defaults_to_citizen(self):
        user = User.objects.create_user("plain", "plain@example.com", "PlainPass123")
        self.assertEqual(get_profile(user).role, "citizen")


@override_settings(GEMINI_API_KEY="")
class ReportWorkflowTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("citizen1", "c1@example.com", "CitizenPass123")
        self.up_admin = User.objects.create_user("up_admin", "up@example.com", "AdminPass123", is_staff=True)
        Profile.objects.update_or_create(user=self.up_admin, defaults={"role": "admin", "state": "UP"})
        self.mh_admin = User.objects.create_user("mh_admin", "mh@example.com", "AdminPass123", is_staff=True)
        Profile.objects.update_or_create(user=self.mh_admin, defaults={"role": "admin", "state": "MH"})
        self.superadmin = User.objects.create_superuser("boss", "boss@example.com", "SuperPass123")

    def _submit_report(self, **overrides):
        data = {
            "title": "Pothole on MG Road",
            "description": "Deep pothole causing accidents near the school",
            "category": "road",
            "priority": "medium",
            "other_issue": "",
            "latitude": "26.4515",
            "longitude": "80.3080",
            "address": "MG Road",
            "state": "UP",
        }
        data["image"] = sample_report_photo()
        data.update(overrides)
        self.client.login(username="citizen1", password="CitizenPass123")
        with patch("reports.services.routing_issue_for", return_value=""):
            return self.client.post("/report/new/", data)

    def test_report_without_location_is_rejected(self):
        resp = self._submit_report(latitude="", longitude="")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Location is required")
        self.assertFalse(Report.objects.filter(title="Pothole on MG Road").exists())

    def test_report_coordinates_are_required_at_database_level(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError), transaction.atomic():
            Report.objects.create(
                citizen=self.citizen,
                title="No location report",
                description="This row must not be stored without coordinates.",
                category="road",
                state="UP",
            )
        self.assertFalse(Report.objects.filter(title="No location report").exists())

    def test_report_submission_and_ai_enrichment(self):
        resp = self._submit_report()
        self.assertEqual(resp.status_code, 302)
        report = Report.objects.get(title="Pothole on MG Road")
        self.assertEqual(report.state, "UP")
        self.assertTrue(report.department)
        self.assertFalse(report.needs_review)

    def test_vague_report_needs_review(self):
        self._submit_report(title="test", description="", category="other", other_issue="bad")
        report = Report.objects.get(title="test")
        self.assertTrue(report.needs_review)

    def test_state_admin_only_sees_own_state(self):
        self._submit_report()
        self.client.logout()
        self.client.login(username="up_admin", password="AdminPass123")
        self.assertContains(self.client.get("/dashboard/"), "Pothole on MG Road")

        self.client.logout()
        self.client.login(username="mh_admin", password="AdminPass123")
        self.assertNotContains(self.client.get("/dashboard/"), "Pothole on MG Road")

    def test_cross_state_status_update_blocked(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        self.client.logout()
        self.client.login(username="mh_admin", password="AdminPass123")
        self.client.post(f"/reports/{report.id}/status/", {"status": "progress"})
        report.refresh_from_db()
        self.assertEqual(report.status, "reported")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_status_change_sends_email_and_sets_resolved_at(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        self.client.logout()
        self.client.login(username="up_admin", password="AdminPass123")

        mail.outbox = []
        self.client.post(f"/reports/{report.id}/status/", {"status": "resolved"})
        report.refresh_from_db()
        self.assertIsNotNone(report.resolved_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("c1@example.com", mail.outbox[0].to)

    def test_dashboard_links_to_reports_that_need_escalation(self):
        self._submit_report(title="Old dangerous manhole", category="manhole", priority="high")
        report = Report.objects.get(title="Old dangerous manhole")
        Report.objects.filter(pk=report.pk).update(created_at=timezone.now() - timedelta(hours=72))

        self.client.force_login(self.up_admin)
        dashboard = self.client.get("/dashboard/")
        self.assertContains(dashboard, "Needs escalation")
        self.assertContains(dashboard, "attention=escalated")
        self.assertEqual(dashboard.context["attention_counts"]["escalated"], 1)
        self.assertContains(self.client.get("/dashboard/", {"attention": "escalated"}), report.title)

    def test_citizen_can_edit_own_unactioned_report(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        resp = self.client.post(
            f"/reports/{report.id}/edit/",
            {
                "title": "Updated pothole title",
                "description": "Updated description of the same issue",
                "category": "road",
                "priority": "high",
                "other_issue": "",
                "latitude": "26.4515",
                "longitude": "80.3080",
                "address": "MG Road",
                "state": "UP",
            },
        )
        self.assertEqual(resp.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.title, "Updated pothole title")

    def test_citizen_cannot_edit_actioned_report(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        report.status = "progress"
        report.save()
        resp = self.client.get(f"/reports/{report.id}/edit/")
        self.assertRedirects(resp, f"/reports/{report.id}/")

    def test_citizen_can_delete_own_unactioned_report(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        resp = self.client.post(f"/reports/{report.id}/delete/")
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Report.objects.filter(pk=report.id).exists())

    def test_other_citizen_cannot_edit_or_delete(self):
        self._submit_report()
        report = Report.objects.get(title="Pothole on MG Road")
        User.objects.create_user("_other1", "o1@example.com", "OtherPass123")
        self.client.logout()
        self.client.login(username="_other1", password="OtherPass123")
        self.client.post(f"/reports/{report.id}/delete/")
        self.assertTrue(Report.objects.filter(pk=report.id).exists())

    def test_manage_admins_create_and_demote(self):
        self.client.login(username="boss", password="SuperPass123")
        resp = self.client.post(
            "/manage-admins/",
            {
                "username": "newadmin",
                "email": "na@example.com",
                "password1": "NewPass123",
                "password2": "NewPass123",
                "role": "admin",
                "state": "KL",
            },
        )
        self.assertEqual(resp.status_code, 302)
        new_admin = User.objects.get(username="newadmin")
        self.assertEqual(get_profile(new_admin).role, "admin")

        self.client.post(f"/manage-admins/{new_admin.id}/demote/")
        self.assertEqual(get_profile(new_admin).role, "citizen")

    def test_non_superadmin_blocked_from_manage_admins(self):
        self.client.login(username="up_admin", password="AdminPass123")
        resp = self.client.get("/manage-admins/")
        self.assertEqual(resp.status_code, 302)


@override_settings(GEMINI_API_KEY="")
class PublicPagesTests(TestCase):
    def test_home_category_links_preselect_the_matching_report_option(self):
        home = self.client.get("/")
        self.client.force_login(User.objects.create_user("category_reporter"))
        for code, label in Report.CATEGORIES:
            with self.subTest(category=code):
                url = f"/report/new/?category={code}"
                self.assertContains(home, f'href="{url}"')
                self.assertContains(home, f"<strong>{label}</strong>")
                response = self.client.get(url)
                self.assertEqual(response.context["form"]["category"].value(), code)

    def test_transparency_page_loads_without_login(self):
        resp = self.client.get("/transparency/")
        self.assertEqual(resp.status_code, 200)

    def test_public_map_data_loads_without_login(self):
        user = User.objects.create_user("citizen2", "c2@example.com", "CitizenPass123")
        Report.objects.create(
            citizen=user,
            title="Public one",
            description="desc",
            category="road",
            latitude=26.4,
            longitude=80.3,
            state="UP",
        )
        resp = self.client.get("/api/public-map-data/")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.json()["reports"]), 1)

    def test_analytics_requires_staff(self):
        User.objects.create_user("citizen3", "c3@example.com", "CitizenPass123")
        self.client.login(username="citizen3", password="CitizenPass123")
        resp = self.client.get("/analytics/")
        self.assertEqual(resp.status_code, 302)


@override_settings(GEMINI_API_KEY="")
class PermissionMatrixTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", "o@e.com", "Pass12345")
        self.other = User.objects.create_user("other", "ot@e.com", "Pass12345")
        self.admin = User.objects.create_user("adm", "a@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.rep = Report.objects.create(
            citizen=self.owner,
            title="T",
            description="Some real description here",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )

    def test_other_citizen_cannot_view(self):
        self.client.login(username="other", password="Pass12345")
        self.assertEqual(self.client.get(f"/reports/{self.rep.id}/").status_code, 302)

    def test_comment_requires_post_and_scope(self):
        self.client.login(username="other", password="Pass12345")
        resp = self.client.get(f"/reports/{self.rep.id}/comment/")
        self.assertEqual(resp.status_code, 405)
        n = Comment.objects.count()
        self.client.post(f"/reports/{self.rep.id}/comment/", {"text": "hi"})
        self.assertEqual(Comment.objects.count(), n)

    def test_vote_requires_post(self):
        self.client.login(username="other", password="Pass12345")
        resp = self.client.get(f"/reports/{self.rep.id}/vote/")
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(Vote.objects.count(), 0)

    def test_vote_post_works(self):
        self.client.login(username="other", password="Pass12345")
        self.client.post(f"/reports/{self.rep.id}/vote/")
        self.assertEqual(Vote.objects.count(), 1)

    def test_cross_state_admin_cannot_view(self):
        mh = User.objects.create_user("mha", "m@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=mh, defaults={"role": "admin", "state": "MH"})
        self.client.login(username="mha", password="Pass12345")
        self.assertEqual(self.client.get(f"/reports/{self.rep.id}/").status_code, 302)

    def test_ai_suggest_requires_login(self):
        resp = self.client.get("/api/ai-suggest/", {"title": "pothole"})
        self.assertEqual(resp.status_code, 302)

    def test_officer_scoped(self):
        off = User.objects.create_user("off", "off@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=off,
            defaults={"role": "officer", "state": "MH", "department": "Roads & Infrastructure Dept."},
        )
        self.client.login(username="off", password="Pass12345")
        self.assertEqual(self.client.get(f"/reports/{self.rep.id}/").status_code, 302)

    def test_staff_scope_denies_citizens_and_unknown_roles(self):
        for role in ("citizen", "unknown"):
            with self.subTest(role=role):
                profile = Profile(user=self.other, role=role, state="UP")
                self.assertFalse(staff_scope(profile).exists())

    def test_unknown_role_cannot_open_staff_pages(self):
        Profile.objects.filter(user=self.other).update(role="unknown", state="UP")
        self.client.force_login(self.other)
        for path in ("/dashboard/", "/analytics/"):
            with self.subTest(path=path):
                self.assertRedirects(self.client.get(path), "/reports/")
        self.assertEqual(self.client.get("/dashboard/map-data/").status_code, 403)

    def test_staff_scope_without_state_exposes_only_officer_assignments(self):
        Report.objects.filter(pk=self.rep.pk).update(state="")
        assignment = Report.objects.create(
            citizen=self.owner,
            assigned_to=self.other,
            title="Assigned pothole",
            description="Pothole assigned before the officer's state changed",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        admin = Profile(user=self.admin, role="admin", state="")
        officer = Profile(user=self.other, role="officer", state="")
        self.assertFalse(staff_scope(admin).exists())
        self.assertQuerySetEqual(staff_scope(officer), [assignment])


@override_settings(GEMINI_API_KEY="")
class AIFallbackTests(TestCase):
    @override_settings(GEMINI_API_KEY="test-key")
    def test_gemini_response_without_required_priority_falls_back(self):
        with patch("reports.ai.gemini_client.call_gemini", return_value={"category": "road"}) as gateway:
            analysis = service.analyze_report_full(
                title="Pothole", description="Big pothole near school", category="road"
            )
        gateway.assert_called_once()
        self.assertEqual(analysis["ai_source"], "rules")
        self.assertIn(analysis["suggested_priority"], ("low", "medium", "high", "critical"))

    def test_priority_score_transparent(self):
        from reports.ai.rule_engine import priority_score

        score, label, reasons = priority_score(
            severity=90, urgency=90, category="manhole", sensitive=True, upvotes=5, age_days=5, density=3
        )
        self.assertGreaterEqual(score, 80)
        self.assertEqual(label, "critical")
        self.assertTrue(reasons)

    def test_language_detection(self):
        from reports.ai.rule_engine import detect_language

        self.assertEqual(detect_language("sadak par bada gaddha hai"), "hinglish")
        self.assertEqual(detect_language("पानी लीक हो रहा है"), "hi")
        self.assertEqual(detect_language("Pothole on main road"), "en")

    def test_spam_flagged(self):
        from reports.ai.service import analyze_report_full

        full = analyze_report_full(title="Buy now", description="click here free money http://x")
        self.assertEqual(full["flag"], "spam")

    def test_duplicate_bbox_prefilter(self):
        from reports.ai.duplicates import find_possible_duplicates

        u = User.objects.create_user("du", "du@e.com", "Pass12345")
        r1 = Report.objects.create(
            citizen=u,
            title="Pothole here",
            description="big deep pothole",
            category="road",
            latitude=26.85,
            longitude=80.95,
            state="UP",
        )
        near = find_possible_duplicates("road", 26.8501, 80.9501, title="pothole", description="deep hole")
        far = find_possible_duplicates("road", 19.07, 72.87, title="pothole", description="deep hole")
        self.assertTrue(any(m[0].id == r1.id for m in near))
        self.assertEqual(far, [])


@override_settings(GEMINI_API_KEY="")
class WorkflowTests2(TestCase):
    def setUp(self):
        self.cit = User.objects.create_user("c1", "c1@e.com", "Pass12345")
        self.adm = User.objects.create_user("ad", "ad@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.adm, defaults={"role": "admin", "state": "UP"})
        self.rep = Report.objects.create(
            citizen=self.cit,
            title="Leak",
            description="water leaking for days",
            category="water",
            state="UP",
            status="resolved",
            latitude=26.85,
            longitude=80.95,
        )

    def test_status_event_logged(self):
        self.client.login(username="ad", password="Pass12345")
        self.client.post(f"/reports/{self.rep.id}/status/", {"status": "progress"})
        self.assertTrue(StatusEvent.objects.filter(report=self.rep).exists())

    def test_citizen_confirm_and_reopen(self):
        self.client.login(username="c1", password="Pass12345")
        self.client.post(
            f"/reports/{self.rep.id}/confirm/", {"outcome": "fixed", "rating": "5", "feedback": "great"}
        )
        self.rep.refresh_from_db()
        self.assertEqual(self.rep.status, "confirmed")
        self.client.post(f"/reports/{self.rep.id}/reopen/")
        self.rep.refresh_from_db()
        self.assertEqual(self.rep.status, "reopened")

    def test_sla_overdue_flag(self):
        from datetime import timedelta

        from django.utils import timezone

        self.rep.status = "reported"
        self.rep.sla_due = timezone.now() - timedelta(hours=1)
        self.rep.save()
        self.assertTrue(self.rep.is_overdue)

    def test_upload_rejects_non_image(self):
        from django.core.files.base import ContentFile

        from reports.uploads import validate_and_clean_image

        _, _, err = validate_and_clean_image(ContentFile(b"not an image", name="x.txt"))
        self.assertIsNotNone(err)

    def test_api_list_and_stats(self):
        self.client.login(username="c1", password="Pass12345")
        resp = self.client.get("/api/reports/")
        self.assertEqual(resp.status_code, 200)
        resp = self.client.get("/api/stats/")
        self.assertEqual(resp.status_code, 200)

    def test_healthz(self):
        self.assertEqual(self.client.get("/healthz").json()["ok"], True)

    def test_assistant_grounded(self):
        self.client.login(username="c1", password="Pass12345")
        resp = self.client.get("/api/assistant/", {"q": "where is my report"})
        self.assertIn("Leak", resp.json()["answer"])


@override_settings(GEMINI_API_KEY="")
class StaffToolsTests(TestCase):
    def setUp(self):
        self.cit = User.objects.create_user("sc1", "s@e.com", "Pass12345")
        self.adm = User.objects.create_user("sad", "sa@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.adm, defaults={"role": "admin", "state": "UP"})
        self.boss = User.objects.create_superuser("sboss", "sb@e.com", "Pass12345")
        self.r1 = Report.objects.create(
            citizen=self.cit,
            title="One",
            description="Real issue description",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.r2 = Report.objects.create(
            citizen=self.cit,
            title="Two",
            description="Another real description",
            category="water",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )

    def test_internal_notes_hidden_from_citizen(self):
        Comment.objects.create(report=self.r1, user=self.adm, text="staff only note", internal_only=True)
        self.client.login(username="sc1", password="Pass12345")
        resp = self.client.get(f"/reports/{self.r1.id}/")
        self.assertNotContains(resp, "staff only note")
        self.client.login(username="sad", password="Pass12345")
        self.assertContains(self.client.get(f"/reports/{self.r1.id}/"), "staff only note")

    def test_bulk_status_update(self):
        self.client.login(username="sad", password="Pass12345")
        self.client.post("/dashboard/bulk/", {"ids": [self.r1.id, self.r2.id], "action": "status:progress"})
        self.r1.refresh_from_db()
        self.r2.refresh_from_db()
        self.assertEqual((self.r1.status, self.r2.status), ("progress", "progress"))

    def test_bulk_requires_staff(self):
        self.client.login(username="sc1", password="Pass12345")
        self.client.post("/dashboard/bulk/", {"ids": [self.r1.id], "action": "status:progress"})
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.status, "reported")

    def test_csv_export_scoped(self):
        self.client.login(username="sad", password="Pass12345")
        resp = self.client.get("/dashboard/export/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        self.assertIn("One", resp.content.decode())

    def test_console_superadmin_only(self):
        self.client.login(username="sad", password="Pass12345")
        self.assertEqual(self.client.get("/console/").status_code, 302)
        self.client.login(username="sboss", password="Pass12345")
        resp = self.client.get("/console/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "UP")


@override_settings(GEMINI_API_KEY="")
class AuthFlowTests(TestCase):
    def test_staff_lands_on_dashboard(self):
        User.objects.create_user("stf", "s@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=User.objects.get(username="stf"), defaults={"role": "admin", "state": "UP"}
        )
        resp = self.client.post("/login/", {"username": "stf", "password": "Pass12345"})
        self.assertRedirects(resp, "/dashboard/")

    def test_citizen_lands_on_home(self):
        User.objects.create_user("ctz", "c@e.com", "Pass12345")
        resp = self.client.post("/login/", {"username": "ctz", "password": "Pass12345"})
        self.assertRedirects(resp, "/")

    def test_next_param_wins(self):
        User.objects.create_user("ctz2", "c2@e.com", "Pass12345")
        resp = self.client.post("/login/?next=/reports/", {"username": "ctz2", "password": "Pass12345"})
        self.assertRedirects(resp, "/reports/")

    def test_new_resident_returns_to_selected_report_category_after_signup(self):
        destination = "/report/new/?category=road"
        login = self.client.get(destination, follow=True)
        self.assertContains(login, "/signup/?next=%2Freport%2Fnew%2F%3Fcategory%3Droad")
        signup = self.client.get("/signup/", {"next": destination})
        self.assertContains(signup, f'name="next" value="{destination}"')

        response = self.client.post(
            "/signup/",
            {
                "username": "new_resident",
                "email": "resident@example.com",
                "password1": "Resident-demo-pass-9842",
                "password2": "Resident-demo-pass-9842",
                "next": destination,
            },
        )
        self.assertRedirects(response, destination)

    def test_signup_discards_external_destination(self):
        response = self.client.get("/signup/", {"next": "//external.example/path"})
        self.assertNotContains(response, 'name="next"')

    def test_remember_me_controls_expiry(self):
        User.objects.create_user("ctz3", "c3@e.com", "Pass12345")
        self.client.post("/login/", {"username": "ctz3", "password": "Pass12345"})
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        self.client.logout()
        self.client.post("/login/", {"username": "ctz3", "password": "Pass12345", "remember": "on"})
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(self.client.session.get_expiry_age(), 1209600)

    def test_reports_ordered_newest_first(self):
        u = User.objects.create_user("ord", "o@e.com", "Pass12345")
        Report.objects.create(
            citizen=u,
            title="Old",
            description="Some real description here",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        Report.objects.create(
            citizen=u,
            title="New",
            description="Another real description",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.assertEqual(list(Report.objects.values_list("title", flat=True)), ["New", "Old"])


class DashboardAccessTests(TestCase):
    def _make_user(self, username, role, *, staff=True, superuser=False):
        if superuser:
            user = User.objects.create_superuser(username, f"{username}@e.com", "Pass12345")
        else:
            user = User.objects.create_user(username, f"{username}@e.com", "Pass12345", is_staff=staff)
        Profile.objects.update_or_create(user=user, defaults={"role": role, "state": "UP"})
        return user

    def test_officer_state_admin_and_superadmin_open_dashboard(self):
        officer = self._make_user("dash_off", "officer")
        Profile.objects.filter(user=officer).update(department="Roads & Infrastructure Dept.")
        self._make_user("dash_admin", "admin")
        self._make_user("dash_super", "superadmin", superuser=True)
        for username in ("dash_off", "dash_admin", "dash_super"):
            self.client.logout()
            login = self.client.post("/login/", {"username": username, "password": "Pass12345"})
            self.assertRedirects(login, "/dashboard/")
            response = self.client.get("/dashboard/")
            self.assertEqual(response.status_code, 200, username)
            self.assertContains(response, "Work queue")

    def test_citizen_is_redirected_from_dashboard_to_my_reports(self):
        self._make_user("dash_cit", "citizen", staff=False)
        self.client.login(username="dash_cit", password="Pass12345")
        self.assertRedirects(self.client.get("/dashboard/"), "/reports/")


class ReportSummaryTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("sum_owner", "so@e.com", "Pass12345")
        self.other = User.objects.create_user("sum_other", "st@e.com", "Pass12345")
        self.rep = Report.objects.create(
            citizen=self.owner,
            title="Pothole",
            description="Deep pothole near the crossing",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )

    def test_anon_redirects_to_login(self):
        self.assertEqual(self.client.get(f"/reports/{self.rep.id}/summary/").status_code, 302)

    def test_owner_gets_summary_json(self):
        self.client.login(username="sum_owner", password="Pass12345")
        resp = self.client.get(f"/reports/{self.rep.id}/summary/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["id"], self.rep.id)
        self.assertEqual(data["title"], "Pothole")
        self.assertEqual(data["detail_url"], f"/reports/{self.rep.id}/")

    def test_other_citizen_forbidden(self):
        self.client.login(username="sum_other", password="Pass12345")
        resp = self.client.get(f"/reports/{self.rep.id}/summary/")
        self.assertEqual(resp.status_code, 403)

    def test_missing_report_404(self):
        self.client.login(username="sum_owner", password="Pass12345")
        self.assertEqual(self.client.get("/reports/999999/summary/").status_code, 404)


@override_settings(GEMINI_API_KEY="")
class LifecycleAndAssignmentTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("lc_cit", "lc@e.com", "Pass12345")
        self.other = User.objects.create_user("lc_other", "lco@e.com", "Pass12345")
        self.admin = User.objects.create_user("lc_admin", "lca@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.mh_admin = User.objects.create_user("lc_mh", "lcm@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.mh_admin, defaults={"role": "admin", "state": "MH"})
        self.officer = User.objects.create_user("lc_off", "lcf@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=self.officer,
            defaults={"role": "officer", "state": "UP", "department": "Roads"},
        )
        self.other_officer = User.objects.create_user("lc_off2", "lcf2@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=self.other_officer,
            defaults={"role": "officer", "state": "UP", "department": "Water"},
        )
        self.report = Report.objects.create(
            citizen=self.citizen,
            title="Lifecycle pothole",
            description="A real description of a road problem",
            category="road",
            state="UP",
            department="Roads",
            latitude=26.85,
            longitude=80.95,
        )

    def test_invalid_direct_transition_is_rejected(self):
        self.client.login(username="lc_admin", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/status/", {"status": "confirmed"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "reported")
        self.assertFalse(StatusEvent.objects.filter(report=self.report).exists())

    def test_admin_transition_logs_event(self):
        self.client.login(username="lc_admin", password="Pass12345")
        resp = self.client.post(
            f"/reports/{self.report.id}/status/", {"status": "acknowledged", "note": "Seen"}
        )
        self.assertEqual(resp.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "acknowledged")
        self.assertTrue(StatusEvent.objects.filter(report=self.report, new_status="acknowledged").exists())

    def test_unassigned_officer_cannot_transition(self):
        self.client.login(username="lc_off", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/status/", {"status": "progress"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "reported")

    def test_assigned_officer_can_transition(self):
        self.report.assigned_to = self.officer
        self.report.status = "assigned"
        self.report.save()
        self.client.login(username="lc_off", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/status/", {"status": "progress"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "progress")

    def test_confirm_keeps_first_resolution_timestamp(self):
        old_time = timezone.now() - timedelta(days=2)
        self.report.status = "resolved"
        self.report.resolved_at = old_time
        self.report.save()
        self.client.login(username="lc_cit", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/confirm/", {"outcome": "fixed", "rating": "4"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "confirmed")
        self.assertAlmostEqual(self.report.resolved_at, old_time, delta=timedelta(seconds=1))

    def test_only_owner_can_confirm(self):
        self.report.status = "resolved"
        self.report.save()
        self.client.login(username="lc_other", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/confirm/", {"outcome": "fixed", "rating": "5"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "resolved")

    def test_assignment_requires_post_and_matching_scope(self):
        self.client.login(username="lc_admin", password="Pass12345")
        self.assertEqual(self.client.get(f"/reports/{self.report.id}/assign/").status_code, 405)
        self.client.post(f"/reports/{self.report.id}/assign/", {"officer": self.other_officer.id})
        self.report.refresh_from_db()
        self.assertIsNone(self.report.assigned_to)
        self.client.post(f"/reports/{self.report.id}/assign/", {"officer": self.officer.id})
        self.report.refresh_from_db()
        self.assertEqual(self.report.assigned_to_id, self.officer.id)

    def test_cross_state_admin_assignment_blocked(self):
        self.client.login(username="lc_mh", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/assign/", {"officer": self.officer.id})
        self.report.refresh_from_db()
        self.assertIsNone(self.report.assigned_to)

    def test_bulk_transition_respects_lifecycle(self):
        self.client.login(username="lc_admin", password="Pass12345")
        self.client.post(
            "/dashboard/bulk/",
            {"ids": [self.report.id], "action": "status:confirmed"},
        )
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "reported")


@override_settings(GEMINI_API_KEY="")
class PublicDataPrivacyTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.user = User.objects.create_user("pub_user", "secret@example.com", "Pass12345")
        self.public = Report.objects.create(
            citizen=self.user,
            title="Public pothole",
            description="Secret long description",
            category="road",
            state="UP",
            address="12 Secret Lane",
            latitude=26.4515123,
            longitude=80.3080123,
            status="reported",
        )
        self.flagged = Report.objects.create(
            citizen=self.user,
            title="Flagged one",
            description="Flagged",
            category="road",
            state="UP",
            latitude=26.45,
            longitude=80.30,
            needs_review=True,
        )
        self.spam = Report.objects.create(
            citizen=self.user,
            title="Spam one",
            description="Spam",
            category="road",
            state="UP",
            latitude=26.44,
            longitude=80.29,
            flag_reason="spam",
        )

    def test_homepage_map_only_includes_rounded_public_points(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        points = response.context["home_map_points"]
        self.assertEqual([point["id"] for point in points], [self.public.pk])
        point = points[0]
        self.assertEqual((point["lat"], point["lng"]), (26.452, 80.308))
        self.assertNotIn("address", point)
        self.assertNotIn("description", point)
        self.assertNotContains(response, "12 Secret Lane")
        self.assertNotContains(response, "secret@example.com")

    def test_public_map_is_safe_and_rounded(self):
        from django.core.cache import cache

        cache.clear()
        data = self.client.get("/api/public-map-data/").json()
        ids = {point["id"] for point in data["reports"]}
        self.assertIn(self.public.id, ids)
        self.assertNotIn(self.flagged.id, ids)
        self.assertNotIn(self.spam.id, ids)
        point = next(item for item in data["reports"] if item["id"] == self.public.id)
        self.assertEqual(
            set(point),
            {
                "id",
                "title",
                "category",
                "category_label",
                "status",
                "status_label",
                "state",
                "lat",
                "lng",
                "created",
            },
        )
        self.assertEqual(round(point["lat"], 3), 26.452)
        self.assertEqual(round(point["lng"], 3), 80.308)
        raw = self.client.get("/api/public-map-data/").content.decode()
        self.assertNotIn("secret@example.com", raw)
        self.assertNotIn("12 Secret Lane", raw)
        self.assertNotIn("Secret long description", raw)

    def test_public_preview_has_no_private_fields(self):
        resp = self.client.get(f"/transparency/report/{self.public.id}/")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(
            set(payload),
            {
                "id",
                "title",
                "category",
                "category_label",
                "status",
                "status_label",
                "state",
                "created",
                "updated",
                "has_resolution",
                "image",
            },
        )
        self.assertNotIn("Secret long description", resp.content.decode())
        self.assertNotIn("12 Secret Lane", resp.content.decode())
        self.assertEqual(payload["image"], "")

    def test_civic_pulse_lists_public_reports_independently_of_map_points(self):
        from django.core.cache import cache

        from reports import public

        cache.clear()
        payload = public.public_dashboard_payload(period="90d")
        self.assertEqual(payload["summary"]["total"], 1)
        self.assertEqual([point["id"] for point in payload["points"]], [self.public.id])
        titles = [row["title"] for row in payload["latest_reports"]]
        self.assertEqual(titles, ["Public pothole"])
        self.assertNotIn("Flagged one", titles)
        self.assertNotIn("Spam one", titles)
        self.assertEqual(
            set(payload["latest_reports"][0]),
            {
                "id",
                "title",
                "category",
                "category_label",
                "status",
                "status_label",
                "state",
                "created",
            },
        )

        resp = self.client.get("/transparency/")
        body = resp.content.decode()
        self.assertIn("Public pothole", body)
        self.assertIn(f'data-preview-id="{self.public.id}"', body)
        self.assertNotIn("Flagged one", body)
        self.assertNotIn("Secret long description", body)

        map_data = self.client.get("/api/public-map-data/").json()
        map_ids = {point["id"] for point in map_data["reports"]}
        self.assertEqual(map_ids, {self.public.id})

    def test_flagged_report_preview_404(self):
        self.assertEqual(self.client.get(f"/transparency/report/{self.flagged.id}/").status_code, 404)

    def test_civic_pulse_shows_only_five_latest_matching_public_reports(self):
        Report.objects.bulk_create(
            [
                Report(
                    citizen=self.user,
                    title=f"Road report {number}",
                    category="road",
                    state="UP",
                    latitude=26.45,
                    longitude=80.30,
                )
                for number in range(12)
            ]
        )
        response = self.client.get(
            "/transparency/", {"state": "UP", "category": "road", "period": "all", "page": 2}
        )
        self.assertEqual(
            [row["title"] for row in response.context["latest_reports"]],
            [f"Road report {number}" for number in range(11, 6, -1)],
        )
        self.assertContains(response, "5 most recent of 13 matching reports")
        self.assertContains(response, "/transparency/reports/?state=UP&amp;category=road")
        self.assertNotContains(response, 'aria-label="Public report pages"')

    def test_public_directory_searches_public_fields_and_hides_private_details(self):
        response = self.client.get("/transparency/reports/", {"q": "pothole Uttar Pradesh"})
        self.assertEqual([row["id"] for row in response.context["report_page"]], [self.public.id])
        self.assertContains(response, f'data-preview-url="/transparency/report/{self.public.id}/"')
        self.assertNotContains(response, "12 Secret Lane")
        for search in ("Secret Lane", "Secret long description", "Flagged one", "Spam one"):
            with self.subTest(search=search):
                response = self.client.get("/transparency/reports/", {"q": search})
                self.assertEqual(response.context["report_page"].paginator.count, 0)
                self.assertContains(response, "No reports match your filters.")

    def test_directory_pagination_preserves_filters_and_sort(self):
        Report.objects.bulk_create(
            [
                Report(
                    citizen=self.user,
                    title=f"Road report {index}",
                    category="road",
                    state="UP",
                    latitude=26.45,
                    longitude=80.30,
                )
                for index in range(13)
            ]
        )
        filters = {"q": "road", "state": "UP", "category": "road", "period": "all", "sort": "oldest"}
        with self.assertNumQueries(2):
            public.public_report_page(public.public_reports(), 1)
        first = self.client.get("/transparency/reports/", filters)
        page = first.context["report_page"]
        self.assertEqual(page.paginator.count, 14)
        self.assertEqual(page[0]["id"], self.public.id)
        self.assertEqual(len(page), 12)
        self.assertContains(
            first, "q=road&amp;state=UP&amp;category=road&amp;period=all&amp;sort=oldest&amp;page=2"
        )
        second = self.client.get("/transparency/reports/", {**filters, "page": 2})
        self.assertEqual(
            [row["title"] for row in second.context["report_page"]], ["Road report 11", "Road report 12"]
        )

    def test_directory_only_shows_ready_public_photos(self):
        Report.objects.filter(pk=self.public.pk).update(
            image="reports/private-original.jpg",
            public_image="public/approved.jpg",
            public_image_status="ready",
        )
        self.assertContains(self.client.get("/transparency/reports/"), "/media/public/approved.jpg")
        Report.objects.filter(pk=self.public.pk).update(public_image_status="withheld")
        response = self.client.get("/transparency/reports/")
        self.assertNotContains(response, "/media/public/approved.jpg")
        self.assertNotContains(response, "private-original.jpg")

    def test_directory_database_error_renders_retry_state(self):
        from unittest.mock import patch

        from django.db import OperationalError

        with patch("reports.views.public.public_report_page", side_effect=OperationalError):
            response = self.client.get("/transparency/reports/", {"q": "pothole"})
        self.assertContains(response, "The report directory is temporarily unavailable.", status_code=503)
        self.assertContains(response, 'href="/transparency/reports/?q=pothole"', status_code=503)

    def test_civic_pulse_removes_flagged_report_even_with_cached_totals(self):
        self.assertContains(self.client.get("/transparency/"), self.public.title)
        Report.objects.filter(pk=self.public.pk).update(needs_review=True)

        self.assertNotContains(self.client.get("/transparency/"), self.public.title)
        self.assertEqual(self.client.get("/api/public-map-data/").json()["reports"], [])
        self.assertEqual(self.client.get(f"/transparency/report/{self.public.pk}/").status_code, 404)

    def test_public_payload_is_cached(self):
        from unittest.mock import patch

        from django.core.cache import cache

        from reports import public

        cache.clear()
        with patch.object(public, "summary_metrics", wraps=public.summary_metrics) as mocked:
            public.public_dashboard_payload(period="90d")
            public.public_dashboard_payload(period="90d")
            self.assertEqual(mocked.call_count, 1)

    def test_anonymous_cannot_open_report_detail(self):
        resp = self.client.get(f"/reports/{self.public.id}/")
        self.assertEqual(resp.status_code, 302)


@override_settings(GEMINI_API_KEY="")
class UploadHardeningTests(TestCase):
    def _image(self, size=(64, 64), fmt="PNG", name="photo.png"):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", size, (30, 60, 90)).save(buffer, format=fmt)
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def test_valid_image_is_reencoded_with_safe_name(self):
        from reports.uploads import validate_and_clean_image

        cleaned, gps, error = validate_and_clean_image(self._image())
        self.assertIsNone(error)
        self.assertIsNotNone(cleaned)
        self.assertTrue(cleaned.name.endswith(".jpg"))
        self.assertGreater(len(cleaned.name), 20)
        self.assertIsNone(gps)

    def test_tiny_image_rejected(self):
        from reports.uploads import validate_and_clean_image

        _, _, error = validate_and_clean_image(self._image(size=(16, 16)))
        self.assertIsNotNone(error)

    def test_oversized_file_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from reports.uploads import MAX_UPLOAD_BYTES, validate_and_clean_image

        upload = SimpleUploadedFile("big.jpg", b"x" * (MAX_UPLOAD_BYTES + 1), content_type="image/jpeg")
        _, _, error = validate_and_clean_image(upload)
        self.assertIn("too large", error.lower())

    def test_non_image_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from reports.uploads import validate_and_clean_image

        _, _, error = validate_and_clean_image(
            SimpleUploadedFile("x.txt", b"hello", content_type="text/plain")
        )
        self.assertIsNotNone(error)


@override_settings(GEMINI_API_KEY="")
class ApiLifecycleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("api_user", "api@e.com", "Pass12345")
        self.admin = User.objects.create_user("api_admin", "apia@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})

    def test_api_rejects_missing_location(self):
        self.client.login(username="api_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            data=('{"title":"Broken pipe","description":"Water is leaking","category":"water","state":"UP"}'),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("latitude", resp.json())
        self.assertFalse(Report.objects.filter(title="Broken pipe").exists())

    def test_api_rejects_invalid_coordinate_pair(self):
        self.client.login(username="api_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            data=(
                '{"title":"Broken pipe","description":"Water is leaking",'
                '"category":"water","latitude":"26.4"}'
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_api_rejects_short_title_and_marks_read_only(self):
        self.client.login(username="api_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            data='{"title":"bad","description":"Water leak","category":"water"}',
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_api_rejects_missing_state(self):
        self.client.login(username="api_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            data=(
                '{"title":"No state report","description":"Water is leaking",'
                '"category":"water","latitude":"26.4","longitude":"80.3"}'
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("state", resp.json())

    def test_api_create_applies_triage_and_status_event(self):
        from reports.models import AIAnalysis

        self.client.login(username="api_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            {
                "title": "Deep water leak",
                "description": "Water is pouring across the road",
                "category": "water",
                "state": "UP",
                "latitude": "26.45",
                "longitude": "80.31",
                "status": "resolved",
                "image": sample_report_photo(),
            },
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        report = Report.objects.get(title="Deep water leak")
        self.assertEqual(report.status, "reported")
        self.assertEqual(report.citizen, self.user)
        self.assertTrue(report.department)
        self.assertTrue(AIAnalysis.objects.filter(report=report).exists())
        self.assertTrue(StatusEvent.objects.filter(report=report, new_status="reported").exists())

    def test_api_does_not_allow_cross_state_detail(self):
        report = Report.objects.create(
            citizen=self.user,
            title="Another report",
            description="Something real",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.client.login(username="api_admin", password="Pass12345")
        self.assertEqual(self.client.get(f"/api/reports/{report.id}/").status_code, 200)


@override_settings(GEMINI_API_KEY="")
class AiProvenanceTests(TestCase):
    def test_fallback_records_reason(self):
        from reports.ai.service import analyze_report_full

        full = analyze_report_full(title="Pothole", description="big pothole near school", category="road")
        self.assertEqual(full["ai_source"], "rules")
        self.assertTrue(full["failure_reason"])
        self.assertIn(full["suggested_priority"], {"low", "medium", "high", "critical"})

    def test_normalizer_rejects_bad_schema_and_sanitises(self):
        from reports.ai import gemini_client

        self.assertIsNone(gemini_client._normalize({"category": "roads!", "priority": "high"}))
        normal = gemini_client._normalize(
            {
                "category": "road",
                "priority": "HIGH",
                "severity": 500,
                "confidence": 9,
                "hazards": ["deep hole", "", "x" * 200],
                "caption": "c" * 500,
            }
        )
        self.assertEqual(normal["severity"], 100)
        self.assertEqual(normal["confidence"], 1.0)
        self.assertEqual(len(normal["hazards"]), 2)
        self.assertLessEqual(len(normal["caption"]), gemini_client.MAX_CAPTION)


@override_settings(GEMINI_API_KEY="")
class PageRenderingTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("page_cit", "pc@e.com", "Pass12345")
        self.admin = User.objects.create_user("page_admin", "pa@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.officer = User.objects.create_user("page_off", "po@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=self.officer, defaults={"role": "officer", "state": "UP", "department": "Roads"}
        )
        self.boss = User.objects.create_superuser("page_boss", "pb@e.com", "Pass12345")
        self.report = Report.objects.create(
            citizen=self.citizen,
            title="Page render report",
            description="A valid description for rendering",
            category="road",
            state="UP",
            assigned_to=self.officer,
            status="assigned",
            latitude=26.85,
            longitude=80.95,
        )

    def test_public_pages_render(self):
        for url in ("/", "/transparency/", "/login/", "/signup/", "/faq/", "/privacy/", "/terms/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_citizen_pages_render(self):
        self.client.login(username="page_cit", password="Pass12345")
        for url in ("/", "/reports/", f"/reports/{self.report.id}/", "/report/new/", "/notifications/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_my_reports_filters_are_scoped_to_the_signed_in_resident(self):
        completed = Report.objects.create(
            citizen=self.citizen,
            title="Completed report",
            category="road",
            status="resolved",
            latitude=26.85,
            longitude=80.95,
        )
        Report.objects.create(
            citizen=self.admin,
            title="Another person's report",
            category="road",
            status="resolved",
            latitude=26.85,
            longitude=80.95,
        )
        self.client.force_login(self.citizen)
        response = self.client.get("/reports/?view=completed")
        self.assertEqual(list(response.context["reports"]), [completed])
        self.assertEqual(response.context["counts"], {"total": 2, "open": 1, "completed": 1})
        self.assertEqual(list(self.client.get("/reports/?view=open").context["reports"]), [self.report])

    def test_unread_notification_filter_and_pagination_links(self):
        Notification.objects.bulk_create(
            [Notification(user=self.citizen, message=f"Update {index}") for index in range(21)]
            + [Notification(user=self.citizen, message="Read update", read=True)]
            + [Notification(user=self.admin, message="Private staff update")]
        )
        self.client.force_login(self.citizen)
        response = self.client.get("/notifications/?view=unread")
        self.assertEqual(response.context["unread"], 21)
        self.assertEqual(len(response.context["notifications"]), 20)
        self.assertContains(response, 'href="?view=unread&amp;page=2"')
        self.assertNotContains(response, "Read update")
        self.assertNotContains(response, "Private staff update")

    def test_staff_pages_render(self):
        self.client.login(username="page_admin", password="Pass12345")
        for url in ("/dashboard/", "/analytics/", f"/reports/{self.report.id}/", "/notifications/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_queue_attention_filters_match_counts_and_respect_staff_scope(self):
        overdue = self.report
        overdue.sla_due = timezone.now() - timedelta(hours=1)
        overdue.save(update_fields=["sla_due"])
        review = Report.objects.create(
            citizen=self.citizen,
            title="Flagged report",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
            needs_review=True,
        )
        escalated = Report.objects.create(
            citizen=self.citizen,
            title="Escalation candidate",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
            priority="high",
        )
        Report.objects.filter(pk=escalated.pk).update(created_at=timezone.now() - timedelta(hours=49))
        Report.objects.create(
            citizen=self.citizen,
            title="Out of scope flagged report",
            category="road",
            state="DL",
            latitude=28.61,
            longitude=77.21,
            needs_review=True,
        )
        self.client.force_login(self.admin)
        for key, report in (("overdue", overdue), ("review", review), ("escalated", escalated)):
            with self.subTest(attention=key):
                response = self.client.get("/dashboard/", {"attention": key})
                self.assertEqual(response.context["attention_counts"][key], 1)
                self.assertEqual(list(response.context["reports"]), [report])
                self.assertContains(response, f"?attention={key}#bulkForm")

        response = self.client.get("/dashboard/export/", {"attention": "review"})
        self.assertContains(response, "Flagged report")
        self.assertNotContains(response, "Out of scope flagged report")
        self.assertNotContains(response, "Escalation candidate")

    def test_analytics_renders_values_and_groups_legacy_telangana_codes(self):
        for state in ("TG", "TS"):
            Report.objects.create(
                citizen=self.citizen,
                title=state,
                category="road",
                state=state,
                latitude=17.39,
                longitude=78.49,
            )
        self.client.force_login(self.boss)
        response = self.client.get("/analytics/")
        self.assertContains(
            response,
            '<meter class="analytics-meter" min="0" max="3" value="2" aria-hidden="true"></meter>',
            html=True,
        )
        self.assertEqual(
            response.context["by_state"],
            [
                {"key": "TG", "label": "Telangana", "count": 2},
                {"key": "UP", "label": "Uttar Pradesh", "count": 1},
            ],
        )
        trend = response.context["trend"]
        self.assertEqual(len(trend), 30)
        self.assertEqual(sum(point["count"] for point in trend), 3)
        self.assertEqual(trend[0]["count"], 0)
        self.assertEqual(trend[-1]["day"], timezone.localdate())

    def test_officer_and_superadmin_pages_render(self):
        self.client.login(username="page_off", password="Pass12345")
        for url in ("/my-tasks/", f"/reports/{self.report.id}/", "/dashboard/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.login(username="page_boss", password="Pass12345")
        for url in ("/console/", "/manage-admins/", "/analytics/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)


@override_settings(GEMINI_API_KEY="")
class DuplicatePrivacyAndFlagMergeTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.user = User.objects.create_user("dup_user", "du@e.com", "Pass12345")

    def _report(self, title, **extra):
        defaults = {
            "citizen": self.user,
            "description": "big deep pothole on the road",
            "category": "road",
            "state": "UP",
            "latitude": 26.85,
            "longitude": 80.95,
        }
        defaults.update(extra)
        return Report.objects.create(title=title, **defaults)

    def test_duplicate_hints_exclude_flagged_and_spam_reports(self):
        from reports.ai.duplicates import find_possible_duplicates

        public = self._report("Public pothole near school")
        flagged = self._report("Flagged pothole", needs_review=True)
        spam = self._report("Spam pothole", flag_reason="spam")
        ids = [
            match[0].id
            for match in find_possible_duplicates(
                "road", 26.8501, 80.9501, title="Pothole near school", description="big deep pothole"
            )
        ]
        self.assertIn(public.id, ids)
        self.assertNotIn(flagged.id, ids)
        self.assertNotIn(spam.id, ids)

    def test_duplicate_payload_is_bounded_and_safe(self):
        from reports.ai.service import analyze_report_full

        self._report("Pothole near school")
        full = analyze_report_full(
            title="Pothole near school",
            description="big deep pothole on the road",
            category="road",
            latitude=26.8501,
            longitude=80.9501,
        )
        self.assertTrue(full["duplicates"])
        for duplicate in full["duplicates"]:
            self.assertEqual(
                set(duplicate),
                {"id", "title", "status", "distance_m", "similarity"},
            )
            self.assertLessEqual(len(duplicate["title"]), 80)

    def test_rule_engine_flag_overrides_optimistic_model(self):
        from reports.ai.service import analyze_report_full

        fake = {
            "category": "road",
            "priority": "low",
            "severity": 10,
            "department": "",
            "flag": "ok",
            "caption": "",
            "hazards": [],
            "photo_match": "unclear",
            "confidence": 0.9,
            "_model": "fake-model",
        }
        with patch("reports.ai.service.gemini_analyze", return_value=fake):
            full = analyze_report_full(
                title="Buy now",
                description="click here free money http://x",
                category="road",
            )
        self.assertEqual(full["ai_source"], "gemini")
        self.assertEqual(full["flag"], "spam")


@override_settings(GEMINI_API_KEY="")
class StaffNotificationTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("rn_cit", "rnc@e.com", "Pass12345")
        self.admin = User.objects.create_user("rn_admin", "rna@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.report = Report.objects.create(
            citizen=self.citizen,
            title="Resolved leak on main road",
            description="Water was leaking across the road",
            category="water",
            state="UP",
            status="resolved",
            resolved_at=timezone.now(),
            latitude=26.85,
            longitude=80.95,
        )

    def test_reopen_notifies_staff_not_citizen(self):
        from reports.models import Notification

        mail.outbox = []
        self.client.login(username="rn_cit", password="Pass12345")
        resp = self.client.post(f"/reports/{self.report.id}/reopen/")
        self.assertEqual(resp.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "reopened")
        self.assertFalse(Notification.objects.filter(user=self.citizen, report=self.report).exists())
        self.assertTrue(Notification.objects.filter(user=self.admin, report=self.report).exists())
        self.assertTrue(any("rna@e.com" in message.to for message in mail.outbox))
        self.assertFalse(any("rnc@e.com" in message.to for message in mail.outbox))


@override_settings(GEMINI_API_KEY="")
class ConcurrencyAndBulkAuditTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("cb_cit", "cbc@e.com", "Pass12345")
        self.other = User.objects.create_user("cb_other", "cbo@e.com", "Pass12345")
        self.admin = User.objects.create_user("cb_admin", "cba@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.report = Report.objects.create(
            citizen=self.citizen,
            title="Pothole outside gate",
            description="A deep pothole outside the school gate",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )

    def test_vote_toggles_without_duplicates(self):
        self.client.login(username="cb_other", password="Pass12345")
        self.client.post(f"/reports/{self.report.id}/vote/")
        self.assertEqual(Vote.objects.filter(report=self.report).count(), 1)
        self.client.post(f"/reports/{self.report.id}/vote/")
        self.assertEqual(Vote.objects.filter(report=self.report).count(), 0)

    def test_bulk_priority_logs_event_and_updates_sla(self):
        self.client.login(username="cb_admin", password="Pass12345")
        before = timezone.now()
        resp = self.client.post(
            "/dashboard/bulk/",
            {"ids": [self.report.id], "action": "priority:critical"},
        )
        self.assertEqual(resp.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.priority, "critical")
        self.assertGreater(self.report.sla_due, before)
        self.assertTrue(
            StatusEvent.objects.filter(report=self.report, note__contains="Bulk priority").exists()
        )


class HardeningTests(TestCase):
    def test_admin_cannot_bypass_lifecycle_from_changelist(self):
        from reports.admin import ReportAdmin

        self.assertEqual(tuple(ReportAdmin.list_editable), ())
        self.assertIn("status", ReportAdmin.readonly_fields)

    def test_password_validators_reject_weak_passwords(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError

        for weak in ("short", "12345678", "password123"):
            with self.assertRaises(ValidationError):
                validate_password(weak)
        validate_password("V3ry-Str0ng-Pass!")

    def test_home_never_renders_original_media_urls(self):
        citizen = User.objects.create_user("home_img_cit", "hic@e.com", "Pass12345")
        report = Report.objects.create(
            citizen=citizen,
            title="Home image safety report",
            description="A public-safe report used to verify home thumbnails.",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        Report.objects.filter(pk=report.pk).update(
            image="reports/original-home.jpg",
            image_thumb="reports/thumbs/thumb_home.jpg",
            public_image="public/blurred-home.jpg",
            public_image_status="ready",
        )
        body = self.client.get("/").content.decode()
        self.assertIn("/media/public/blurred-home.jpg", body)
        self.assertNotIn("/media/reports/original-home.jpg", body)
        self.assertNotIn("/media/reports/thumbs/thumb_home.jpg", body)
        Report.objects.filter(pk=report.pk).update(public_image_status="withheld")
        body = self.client.get("/").content.decode()
        self.assertNotIn("/media/public/blurred-home.jpg", body)
        self.assertNotIn("/media/reports/original-home.jpg", body)
        self.assertNotIn("/media/reports/thumbs/thumb_home.jpg", body)

    def test_security_headers_present(self):
        resp = self.client.get("/")
        csp = resp["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        script_policy = csp.split("script-src", 1)[1].split(";", 1)[0]
        self.assertNotIn("'unsafe-inline'", script_policy)
        self.assertEqual(resp["X-Frame-Options"], "DENY")
        self.assertIn("geolocation=(self)", resp["Permissions-Policy"])
        self.assertEqual(resp["Referrer-Policy"], "same-origin")

    def test_readyz_ok(self):
        resp = self.client.get("/readyz")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])


@override_settings(GEMINI_API_KEY="")
class MediaAndSitemapTests(TestCase):
    def setUp(self):
        import shutil
        import tempfile

        from django.core.files.base import ContentFile

        self.tmp = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.tmp)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.owner = User.objects.create_user("med_owner", "medo@e.com", "Pass12345")
        self.other = User.objects.create_user("med_other", "medx@e.com", "Pass12345")
        self.report = Report.objects.create(
            citizen=self.owner,
            title="Media pothole",
            description="A pothole with a photo attached",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.report.image.save("photo.jpg", ContentFile(b"original-bytes"), save=True)
        self.report.image_thumb.save("thumb.jpg", ContentFile(b"thumb-bytes"), save=True)
        self.report.public_image.save("public.jpg", ContentFile(b"public-bytes"), save=True)
        Report.objects.filter(pk=self.report.pk).update(public_image_status="ready")
        self.report.refresh_from_db()

    def test_media_permissions_and_public_photos(self):
        import os

        image_url = self.report.image.url
        thumb_url = self.report.image_thumb.url
        public_url = self.report.public_image.url
        self.assertEqual(self.client.get(image_url).status_code, 404)
        self.assertEqual(self.client.get(thumb_url).status_code, 404)
        self.assertEqual(self.client.get(public_url).status_code, 200)
        self.client.login(username="med_other", password="Pass12345")
        self.assertEqual(self.client.get(image_url).status_code, 404)
        self.assertEqual(self.client.get(thumb_url).status_code, 404)
        self.assertEqual(self.client.get(public_url).status_code, 200)
        self.client.login(username="med_owner", password="Pass12345")
        self.assertEqual(self.client.get(image_url).status_code, 200)
        self.assertEqual(self.client.get(thumb_url).status_code, 200)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, self.report.image.name)))

        self.report.needs_review = True
        self.report.save(update_fields=["needs_review"])
        self.client.logout()
        self.assertEqual(self.client.get(thumb_url).status_code, 404)
        self.assertEqual(self.client.get(public_url).status_code, 404)

    def test_missing_public_photo_returns_not_found(self):
        public_url = self.report.public_image.url
        self.report.public_image.storage.delete(self.report.public_image.name)
        self.assertEqual(self.client.get(public_url).status_code, 404)

    def test_deleting_report_removes_stored_files(self):
        uploads = (self.report.image, self.report.image_thumb, self.report.public_image)
        with self.captureOnCommitCallbacks(execute=True):
            self.report.delete()
            for upload in uploads:
                self.assertTrue(upload.storage.exists(upload.name))
        for upload in uploads:
            self.assertFalse(upload.storage.exists(upload.name))

    def test_rolling_back_report_deletion_preserves_uploads(self):
        report_id = self.report.pk
        uploads = (self.report.image, self.report.image_thumb, self.report.public_image)
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            self.report.delete()
            transaction.set_rollback(True)
        self.assertTrue(Report.objects.filter(pk=report_id).exists())
        for upload in uploads:
            self.assertTrue(upload.storage.exists(upload.name))

    def test_sitemap_lists_only_public_reports(self):
        flagged = Report.objects.create(
            citizen=self.owner,
            title="Flagged sitemap report",
            description="Flagged",
            category="road",
            state="UP",
            needs_review=True,
            latitude=26.85,
            longitude=80.95,
        )
        resp = self.client.get("/sitemap.xml")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(f"/transparency/report/{self.report.id}/", body)
        self.assertNotIn(f"/transparency/report/{flagged.id}/", body)
        robots = self.client.get("/robots.txt").content.decode()
        self.assertIn("Sitemap:", robots)


@override_settings(GEMINI_API_KEY="")
class RateLimitAndProxyTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.user = User.objects.create_user("rl_user", "rl@e.com", "Pass12345")

    def test_ai_suggest_honors_configured_rate_limit(self):
        with override_settings(AI_SUGGEST_RATE_LIMIT="2/h"):
            self.client.login(username="rl_user", password="Pass12345")
            for index in range(2):
                resp = self.client.get("/api/ai-suggest/", {"title": f"Pothole number {index}"})
                self.assertEqual(resp.status_code, 200)
            resp = self.client.get("/api/ai-suggest/", {"title": "Pothole number three"})
            self.assertEqual(resp.status_code, 429)

    def test_login_rate_limit_returns_429(self):
        with override_settings(LOGIN_RATE_LIMIT="2/5m"):
            for _ in range(2):
                self.client.post("/login/", {"username": "rl_user", "password": "wrong"})
            resp = self.client.post("/login/", {"username": "rl_user", "password": "wrong"})
            self.assertEqual(resp.status_code, 429)

    def test_client_ip_only_trusts_proxy_when_enabled(self):
        from django.test import RequestFactory

        from reports.ratelimit import client_ip

        request = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1")
        request.META["REMOTE_ADDR"] = "127.0.0.1"
        with override_settings(TRUST_PROXY_HEADERS=False):
            self.assertEqual(client_ip(request), "127.0.0.1")
        with override_settings(TRUST_PROXY_HEADERS=True):
            self.assertEqual(client_ip(request), "203.0.113.9")


@override_settings(GEMINI_API_KEY="")
class AdminEditAndCsvTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("ae_boss", "aeb@e.com", "Pass12345")
        self.admin = User.objects.create_user("ae_admin", "aea@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.officer = User.objects.create_user("ae_off", "aeo@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=self.officer, defaults={"role": "officer", "state": "UP", "department": "Roads"}
        )

    def test_edit_admin_updates_role_and_scope(self):
        self.client.login(username="ae_boss", password="Pass12345")
        self.assertEqual(self.client.get(f"/manage-admins/{self.officer.id}/edit/").status_code, 200)
        resp = self.client.post(
            f"/manage-admins/{self.officer.id}/edit/",
            {"role": "admin", "state": "MH", "department": ""},
        )
        self.assertEqual(resp.status_code, 302)
        profile = get_profile(self.officer)
        profile.refresh_from_db()
        self.assertEqual(profile.role, "admin")
        self.assertEqual(profile.state, "MH")
        self.assertEqual(profile.department, "")
        self.assertFalse(self.officer.is_superuser)

    def test_csv_export_neutralizes_formula_values(self):
        Report.objects.create(
            citizen=self.admin,
            title="=HYPERLINK(1)",
            description="Formula-like title",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.client.login(username="ae_admin", password="Pass12345")
        resp = self.client.get("/dashboard/export/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("'=HYPERLINK(1)", body)


@override_settings(GEMINI_API_KEY="")
class ApiUnificationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("au_user", "au@e.com", "Pass12345")

    def test_api_rejects_unknown_state(self):
        self.client.login(username="au_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            data=(
                '{"title":"Bad state report","description":"Water leak on road",'
                '"category":"water","state":"ZZ"}'
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("state", resp.json())

    def test_api_list_is_paginated(self):
        self.client.login(username="au_user", password="Pass12345")
        resp = self.client.get("/api/reports/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("results", data)
        self.assertIn("count", data)

    def test_api_create_flags_spam_like_report(self):
        self.client.login(username="au_user", password="Pass12345")
        resp = self.client.post(
            "/api/reports/",
            {
                "title": "Buy now",
                "description": "click here free money http://x",
                "category": "road",
                "state": "UP",
                "latitude": "26.45",
                "longitude": "80.31",
                "image": sample_report_photo(),
            },
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        report = Report.objects.get(title="Buy now")
        self.assertTrue(report.needs_review)
        self.assertEqual(report.flag_reason, "spam")


@override_settings(GEMINI_API_KEY="")
class PublicTrendAndPreviewTests(TestCase):
    def test_trend_buckets_match_period(self):
        from reports import public

        user = User.objects.create_user("tr_user", "tr@e.com", "Pass12345")
        Report.objects.create(
            citizen=user,
            title="Trend pothole",
            description="A pothole for the trend chart",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        qs30 = public.apply_public_filters(public.public_reports(), period="30d")
        trend30 = public.trend_series(qs30, "30d")
        self.assertEqual(len(trend30), 30)
        self.assertEqual(sum(point["count"] for point in trend30), 1)
        qs90 = public.apply_public_filters(public.public_reports(), period="90d")
        trend90 = public.trend_series(qs90, "90d")
        self.assertEqual(len(trend90), 13)
        self.assertEqual(sum(point["count"] for point in trend90), 1)
        trend12 = public.trend_series(public.public_reports(), "all")
        self.assertEqual(len(trend12), 12)
        self.assertEqual(sum(point["count"] for point in trend12), 1)

    def test_trend_buckets_stay_aligned_to_local_day_across_midnight(self):
        from reports import public

        user = User.objects.create_user("tz_user", "tz@e.com", "Pass12345")
        report = Report.objects.create(
            citizen=user,
            title="Midnight trend pothole",
            description="A pothole crossing the local date boundary",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        now = datetime(2026, 12, 27, 18, 54, tzinfo=UTC)
        Report.objects.filter(pk=report.pk).update(created_at=now)
        with patch("django.utils.timezone.now", return_value=now):
            for period, length in (("30d", 30), ("90d", 13), ("all", 12)):
                qs = public.apply_public_filters(public.public_reports(), period=period)
                trend = public.trend_series(qs, period)
                self.assertEqual(len(trend), length)
                self.assertEqual(sum(point["count"] for point in trend), 1)
            trend30 = public.trend_series(
                public.apply_public_filters(public.public_reports(), period="30d"),
                "30d",
            )
            self.assertEqual(trend30[-1]["key"], "2026-12-28")

    def test_public_preview_never_returns_full_image(self):
        from reports import public

        user = User.objects.create_user("pv_user", "pv@e.com", "Pass12345")
        report = Report.objects.create(
            citizen=user,
            title="Preview photo policy",
            description="Photo preview should be public blur only",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        report.image.name = "reports/full.jpg"
        report.image_thumb.name = "reports/thumbs/small.jpg"
        report.public_image.name = "public/blurred.jpg"
        report.public_image_status = "ready"
        payload = public.public_report_preview(report)
        self.assertEqual(payload["image"], "/media/public/blurred.jpg")
        report.public_image_status = "pending"
        self.assertEqual(public.public_report_preview(report)["image"], "")
        report.public_image_status = "withheld"
        self.assertEqual(public.public_report_preview(report)["image"], "")
        report.public_image_status = "ready"
        report.public_image.name = ""
        self.assertEqual(public.public_report_preview(report)["image"], "")


class TemplateCspComplianceTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("tc_boss", "tcb@e.com", "Pass12345")
        self.officer = User.objects.create_user("tc_off", "tco@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(
            user=self.officer, defaults={"role": "officer", "state": "UP", "department": "Roads"}
        )
        self.client.login(username="tc_boss", password="Pass12345")

    def test_staff_pages_have_no_inline_scripts_or_handlers(self):
        for url in ("/manage-admins/", f"/manage-admins/{self.officer.id}/edit/"):
            body = self.client.get(url).content.decode()
            self.assertNotIn("<script>", body)
            self.assertNotIn("onsubmit=", body)


class DatabaseSslPolicyTests(TestCase):
    """Docker/Postgres regression: a compose service host is not a remote host."""

    def test_container_and_loopback_hosts_do_not_force_tls(self):
        from civicconnect.settings import database_ssl_required

        self.assertFalse(database_ssl_required("postgres://civic:civic@db:5432/civicconnect"))
        self.assertFalse(database_ssl_required("postgres://civic:civic@localhost:5432/civicconnect"))
        self.assertFalse(database_ssl_required("sqlite:///db.sqlite3"))

    def test_remote_host_requires_tls_by_default(self):
        from unittest.mock import patch

        from civicconnect.settings import database_ssl_required

        with patch.dict("os.environ", {"DATABASE_SSL_REQUIRED": ""}):
            self.assertTrue(database_ssl_required("postgres://u:p@db.example.com:5432/civicconnect"))

    def test_url_sslmode_and_explicit_flag_override_host(self):
        from civicconnect.settings import database_ssl_required

        self.assertTrue(database_ssl_required("postgres://u:p@db:5432/civicconnect?sslmode=require"))
        self.assertFalse(
            database_ssl_required("postgres://u:p@db.example.com:5432/civicconnect?sslmode=disable")
        )
        self.assertTrue(database_ssl_required("postgres://u:p@db:5432/civicconnect", explicit="True"))
        self.assertFalse(
            database_ssl_required("postgres://u:p@db.example.com:5432/civicconnect", explicit="False")
        )


class SupabaseDatabaseConfigTests(TestCase):
    def test_shared_pooler_does_not_hold_connections_between_requests(self):
        from civicconnect.settings import database_url_config

        for port in (5432, 6543):
            with self.subTest(port=port):
                config = database_url_config(
                    f"postgresql://u:p@aws-1-eu-west-1.pooler.supabase.com:{port}/db"
                )
                self.assertEqual(config["CONN_MAX_AGE"], 0)
                self.assertEqual(config.get("DISABLE_SERVER_SIDE_CURSORS", False), port == 6543)

    def test_dedicated_transaction_pooler_disables_server_side_cursors(self):
        from civicconnect.settings import database_url_config

        config = database_url_config("postgresql://u:p@db.example.supabase.co:6543/postgres")
        self.assertTrue(config["DISABLE_SERVER_SIDE_CURSORS"])
        self.assertEqual(config["CONN_MAX_AGE"], 0)

    def test_non_supabase_connection_defaults_are_preserved(self):
        from civicconnect.settings import database_url_config

        config = database_url_config("postgresql://u:p@db.example.com:5432/db")
        self.assertEqual(config["CONN_MAX_AGE"], 600)
        self.assertFalse(config["DISABLE_SERVER_SIDE_CURSORS"])
