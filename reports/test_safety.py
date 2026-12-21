"""Safety-critical fast-lane tests: detection, alerts, acknowledgement, escalation."""

import json
import os
import tempfile
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from . import public, safety
from .models import Notification, Profile, Report, StatusEvent
from .services import persist_new_report
from .sms import send_sms

ROADS = "Roads & Infrastructure Dept."
WATER = "Water Supply Dept."


class SafetyDetectionTests(SimpleTestCase):
    """The detection table documents both matches and the false-positive trade-off."""

    POSITIVE = [
        ("open manhole on the road", "open_manhole"),
        ("manhole khula hai near the school", "open_manhole"),
        ("मैनहोल खुला है", "open_manhole"),
        ("manhole cover is missing", "open_manhole"),
        ("exposed live wire on the footpath", "exposed_wire"),
        ("nanga taar road par gira hai", "exposed_wire"),
        ("taar toota hua hai", "exposed_wire"),
        ("current lag raha hai", "exposed_wire"),
        ("नंगा तार सड़क पर गिरा है", "exposed_wire"),
        ("gas leak in the street", "gas_leak"),
        ("gas ki smell aa rahi hai", "gas_leak"),
        ("गैस रिसाव हो रहा है", "gas_leak"),
        ("ped gir gaya", "fallen_tree"),
        ("tree fell on the road", "fallen_tree"),
        ("पेड़ गिर गया", "fallen_tree"),
        ("deep flooding near the market", "deep_flooding"),
        ("sadak par paani bhar gaya", "deep_flooding"),
        ("सड़क पर पानी भर गया", "deep_flooding"),
        ("deewar gir gayi", "structural_risk"),
        ("building may collapse", "structural_risk"),
        ("दीवार गिर गई", "structural_risk"),
        ("sinkhole on the main road", "sinkhole"),
        ("sadak dhas gayi", "sinkhole"),
        ("सड़क धंस गई", "sinkhole"),
    ]

    NEGATIVE = [
        "manhole cover is slightly dirty",
        "manhole cover repaired",
        "no gas leak",
        "gas leak fixed",
        "tree trimmed",
        "small puddle",
        "wall painted",
        "small pothole",
        "pothole repaired",
        "no exposed wire",
        "wire repaired",
        "current status of the road",
        "current condition of the street",
    ]

    def test_detection_table_english_hindi_and_hinglish(self):
        self.assertGreaterEqual(len(self.POSITIVE), 20)
        for text, expected in self.POSITIVE:
            with self.subTest(text=text):
                self.assertEqual(safety.detect_safety(text, []), expected)

    def test_negative_phrases_do_not_flag(self):
        # Trade-off: keyword matching is deliberately sensitive. Negative rules
        # cover the common "already fixed / harmless" phrasings; staff can still
        # downgrade a false alarm with a mandatory reason.
        for text in self.NEGATIVE:
            with self.subTest(text=text):
                self.assertEqual(safety.detect_safety(text, []), "")

    def test_or_logic_rules_only_hazards_only_and_both(self):
        self.assertEqual(safety.detect_safety("road is broken", []), "")
        self.assertEqual(safety.detect_safety("road is broken", ["gas_leak"]), "gas_leak")
        self.assertEqual(safety.detect_safety("manhole khula", []), "open_manhole")
        self.assertEqual(
            safety.detect_safety("road is broken", {"hazards": ["live wire"]}),
            "exposed_wire",
        )
        self.assertEqual(
            safety.detect_safety("gas leak smell", ["exposed live wire"]),
            "exposed_wire",
        )

    def test_gemini_hazard_aliases_and_unknown_values(self):
        self.assertEqual(safety.detect_safety("", ["structural collapse"]), "structural_risk")
        self.assertEqual(safety.detect_safety("", ["waterlogging"]), "deep_flooding")
        self.assertEqual(safety.detect_safety("", ["not a real hazard"]), "")
        self.assertEqual(safety.detect_safety("", [{"type": "open_manhole"}]), "open_manhole")

    def test_keyword_data_file_can_be_extended(self):
        path = ""
        try:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8"
            ) as handle:
                json.dump(
                    {
                        "hazards": {"gas_leak": ["custom danger phrase"]},
                        "negative": {},
                    },
                    handle,
                )
                path = handle.name
            safety._load_keyword_file.cache_clear()
            with self.settings(SAFETY_KEYWORDS_FILE=path):
                self.assertEqual(
                    safety.detect_safety("custom danger phrase", []), "gas_leak"
                )
        finally:
            safety._load_keyword_file.cache_clear()
            if path and os.path.exists(path):
                os.unlink(path)

    def test_safety_sla_hours_setting_is_clamped(self):
        base = timezone.now()
        with self.settings(SAFETY_SLA_HOURS=2):
            self.assertEqual(safety.safety_sla_due(base), base + timedelta(hours=2))
        with self.settings(SAFETY_SLA_HOURS=0):
            self.assertEqual(safety.safety_sla_due(base), base + timedelta(hours=4))


@override_settings(
    GEMINI_API_KEY="",
    AI_FEATURES={"SAFETY_LANE": True},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    SMS_BACKEND="console",
    SAFETY_SLA_HOURS=4,
    SAFETY_ACK_MINUTES=30,
)
class SafetyActionTests(TestCase):
    def setUp(self):
        cache.clear()
        mail.outbox = []
        self.citizen = User.objects.create_user(
            "safety_citizen", "safety_citizen@example.com", "Pass12345"
        )
        self.admin_up = self._staff("safety_admin_up", "admin", "UP", "")
        self.admin_mh = self._staff("safety_admin_mh", "admin", "MH", "")
        self.officer_up = self._staff("safety_officer_up", "officer", "UP", ROADS)
        self.officer_up_water = self._staff(
            "safety_officer_water", "officer", "UP", WATER
        )
        self.officer_mh = self._staff("safety_officer_mh", "officer", "MH", ROADS)
        self.boss = User.objects.create_superuser(
            "safety_boss", "safety_boss@example.com", "Pass12345"
        )
        Profile.objects.update_or_create(
            user=self.boss, defaults={"role": "superadmin", "state": ""}
        )

    def tearDown(self):
        cache.clear()

    def _staff(self, username, role, state, department):
        user = User.objects.create_user(
            username, f"{username}@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=user,
            defaults={"role": role, "state": state, "department": department},
        )
        return user

    def _analysis(self, hazards=None, priority="low"):
        return {
            "department": ROADS,
            "suggested_priority": priority,
            "ai_source": "rules",
            "priority_score": 20,
            "priority_reasons": ["test fixture"],
            "action_brief": "",
            "flag": "ok",
            "duplicates": [],
            "hazards": hazards or [],
            "confidence": 0.2,
            "latency_ms": 0,
        }

    def _make_report(
        self,
        title,
        description="",
        *,
        state="UP",
        department=ROADS,
        assigned_to=None,
        hazards=None,
        priority="low",
    ):
        report = Report(
            citizen=self.citizen,
            title=title,
            description=description,
            category="road",
            state=state,
            department=department,
            assigned_to=assigned_to,
            priority=priority,
            latitude=26.4499,
            longitude=80.3319,
        )
        with self.captureOnCommitCallbacks(execute=True):
            persist_new_report(
                report,
                actor=self.citizen,
                analysis=self._analysis(hazards, priority),
            )
        return Report.objects.get(pk=report.pk)

    def _notified_usernames(self, report):
        return set(
            Notification.objects.filter(report=report).values_list(
                "user__username", flat=True
            )
        )

    def test_detection_raises_priority_short_sla_and_notifies_right_people(self):
        report = self._make_report(
            "nanga taar road par gira hai",
            "A live wire is hanging over the road near the crossing.",
        )
        self.assertTrue(report.safety_critical)
        self.assertEqual(report.safety_type, "exposed_wire")
        self.assertEqual(report.priority, "critical")
        self.assertAlmostEqual(
            (report.sla_due - timezone.now()).total_seconds() / 3600,
            4,
            delta=0.1,
        )
        self.assertEqual(
            self._notified_usernames(report), {"safety_officer_up", "safety_admin_up"}
        )
        self.assertNotIn("safety_officer_mh", self._notified_usernames(report))
        self.assertNotIn("safety_officer_water", self._notified_usernames(report))
        self.assertNotIn("safety_boss", self._notified_usernames(report))
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {recipient for message in mail.outbox for recipient in message.to},
            {"safety_officer_up@example.com", "safety_admin_up@example.com"},
        )
        for message in Notification.objects.filter(report=report):
            self.assertNotIn("nanga", message.message.lower())
            self.assertNotIn("crossing", message.message.lower())
            self.assertIn(str(report.id), message.message)

    def test_assigned_officer_is_notified_even_when_department_differs(self):
        report = self._make_report(
            "manhole khula hai",
            "Open manhole outside the school gate.",
            assigned_to=self.officer_up_water,
        )
        self.assertEqual(
            self._notified_usernames(report),
            {"safety_officer_water", "safety_admin_up"},
        )
        self.assertNotIn("safety_officer_up", self._notified_usernames(report))

    def test_gemini_hazard_only_fires_or_logic(self):
        report = self._make_report(
            "Road surface issue near school",
            "The surface is uneven.",
            hazards=["gas_leak"],
        )
        self.assertTrue(report.safety_critical)
        self.assertEqual(report.safety_type, "gas_leak")
        self.assertEqual(report.priority, "critical")
        self.assertIn("safety_officer_up", self._notified_usernames(report))

    def test_benign_report_is_not_flagged_or_notified(self):
        report = self._make_report("Pothole on road", "Small pothole near the kerb.")
        self.assertFalse(report.safety_critical)
        self.assertEqual(report.safety_type, "")
        self.assertEqual(report.priority, "low")
        self.assertEqual(Notification.objects.filter(report=report).count(), 0)
        self.assertEqual(mail.outbox, [])

    def test_feature_flag_off_leaves_report_unchanged(self):
        with self.settings(AI_FEATURES={"SAFETY_LANE": False}):
            report = self._make_report(
                "nanga taar road par gira hai", "Live wire on the road."
            )
        self.assertFalse(report.safety_critical)
        self.assertEqual(report.priority, "low")
        self.assertEqual(Notification.objects.filter(report=report).count(), 0)

    def test_edit_detects_new_hazard_and_notifies_after_commit(self):
        report = self._make_report("Pothole on road", "Small pothole near the kerb.")
        Notification.objects.all().delete()
        mail.outbox = []
        self.client.force_login(self.citizen)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/reports/{report.id}/edit/",
                {
                    "title": "nanga taar road par gira hai",
                    "description": "A live wire is hanging over the road.",
                    "category": "road",
                    "priority": "medium",
                    "other_issue": "",
                    "latitude": "",
                    "longitude": "",
                    "address": "MG Road",
                    "state": "UP",
                },
            )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertTrue(report.safety_critical)
        self.assertEqual(report.safety_type, "exposed_wire")
        self.assertEqual(report.priority, "critical")
        self.assertEqual(
            self._notified_usernames(report), {"safety_officer_up", "safety_admin_up"}
        )

    def test_edit_never_lets_ai_lower_rules_based_critical_flag(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        self.client.force_login(self.citizen)
        response = self.client.post(
            f"/reports/{report.id}/edit/",
            {
                "title": "Pothole on road",
                "description": "Small pothole near the kerb.",
                "category": "road",
                "priority": "low",
                "other_issue": "",
                "latitude": "",
                "longitude": "",
                "address": "MG Road",
                "state": "UP",
            },
        )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertTrue(report.safety_critical)
        self.assertEqual(report.safety_type, "exposed_wire")
        self.assertEqual(report.priority, "critical")

    def test_sms_goes_only_to_opted_in_staff_and_has_no_citizen_data(self):
        profile = Profile.objects.get(user=self.officer_up)
        profile.phone = "+919999999999"
        profile.sms_opt_in = True
        profile.save(update_fields=["phone", "sms_opt_in"])
        admin_profile = Profile.objects.get(user=self.admin_up)
        admin_profile.phone = "+918888888888"
        admin_profile.sms_opt_in = False
        admin_profile.save(update_fields=["phone", "sms_opt_in"])

        with patch("reports.notifications.sms_service.send_sms") as sms_mock:
            report = self._make_report(
                "nanga taar road par gira hai", "Live wire on the road."
            )
        sms_mock.assert_called_once()
        self.assertEqual(sms_mock.call_args.args[0], "+919999999999")
        text = sms_mock.call_args.args[1]
        self.assertIn(str(report.id), text)
        self.assertNotIn("nanga", text.lower())
        self.assertNotIn("road", text.lower())

    def test_telegram_alert_contains_only_id_type_and_link(self):
        with (
            patch("reports.notifications.requests.post") as post_mock,
            self.settings(
                STAFF_ALERT_TELEGRAM_CHAT_ID="-100123",
                TELEGRAM_BOT_TOKEN="test-token",
            ),
        ):
            report = self._make_report(
                "nanga taar road par gira hai", "Live wire on the road."
            )
        post_mock.assert_called_once()
        payload = post_mock.call_args.kwargs["json"]
        self.assertEqual(payload["chat_id"], "-100123")
        self.assertIn(str(report.id), payload["text"])
        self.assertIn("Exposed live wire", payload["text"])
        self.assertNotIn("nanga", payload["text"].lower())

    def test_acknowledgement_sets_staff_and_only_once(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        self.client.force_login(self.officer_up)
        response = self.client.post(f"/reports/{report.id}/safety-ack/")
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.safety_ack_by, self.officer_up)
        first_ack = report.safety_ack_at
        self.assertIsNotNone(first_ack)

        self.client.force_login(self.admin_up)
        response = self.client.post(f"/reports/{report.id}/safety-ack/")
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.safety_ack_by, self.officer_up)
        self.assertEqual(report.safety_ack_at, first_ack)

    def test_acknowledgement_is_permission_checked(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        for user in (self.citizen, self.officer_mh, self.officer_up_water):
            self.client.force_login(user)
            response = self.client.post(f"/reports/{report.id}/safety-ack/")
            self.assertEqual(response.status_code, 403)
        report.refresh_from_db()
        self.assertIsNone(report.safety_ack_at)
        self.assertIsNone(report.safety_ack_by)

    def test_acknowledgement_endpoint_hidden_when_flag_off(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        self.client.force_login(self.officer_up)
        with self.settings(AI_FEATURES={"SAFETY_LANE": False}):
            response = self.client.post(f"/reports/{report.id}/safety-ack/")
        self.assertEqual(response.status_code, 404)
        report.refresh_from_db()
        self.assertIsNone(report.safety_ack_at)

    def test_downgrade_requires_reason_and_is_audited(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        self.client.force_login(self.officer_up)
        response = self.client.post(f"/reports/{report.id}/safety-downgrade/", {})
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertTrue(report.safety_critical)
        self.assertFalse(
            StatusEvent.objects.filter(note__icontains="downgraded").exists()
        )

        response = self.client.post(
            f"/reports/{report.id}/safety-downgrade/",
            {"reason": "The smell was from a kitchen, not a gas pipe."},
        )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertFalse(report.safety_critical)
        self.assertEqual(report.safety_type, "exposed_wire")
        event = StatusEvent.objects.get(note__icontains="downgraded")
        self.assertEqual(event.actor, self.officer_up)
        self.assertIn("kitchen", event.note)

    def test_downgrade_is_permission_checked(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        self.client.force_login(self.officer_mh)
        response = self.client.post(
            f"/reports/{report.id}/safety-downgrade/", {"reason": "Out of scope"}
        )
        self.assertEqual(response.status_code, 403)
        report.refresh_from_db()
        self.assertTrue(report.safety_critical)

    def test_dashboard_banner_badges_and_safety_filter(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        benign = self._make_report("Pothole on road", "Small pothole near the kerb.")

        self.client.force_login(self.admin_up)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn("safety-critical report", body)
        self.assertIn("Safety critical", body)
        self.assertIn(report.title, body)

        body = self.client.get("/dashboard/?safety=critical").content.decode()
        self.assertIn(report.title, body)
        self.assertNotIn(benign.title, body)

        self.client.force_login(self.admin_mh)
        body = self.client.get("/dashboard/").content.decode()
        self.assertNotIn("safety-critical report", body)
        self.assertNotIn(report.title, body)

    def test_citizen_sees_fixed_safety_message_but_staff_do_not(self):
        report = self._make_report(
            "nanga taar road par gira hai", "Live wire on the road."
        )
        message = "Please stay away from the danger. In an emergency call 112."
        self.client.force_login(self.citizen)
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertIn(message, body)

        self.client.force_login(self.admin_up)
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertNotIn(message, body)

    def test_escalation_fires_once_at_each_stage(self):
        base = timezone.now()
        with patch("django.utils.timezone.now", return_value=base):
            report = self._make_report(
                "nanga taar road par gira hai", "Live wire on the road."
            )
        Notification.objects.all().delete()

        def run_at(minutes):
            with patch(
                "django.utils.timezone.now",
                return_value=base + timedelta(minutes=minutes),
            ):
                call_command("escalate_safety", stdout=StringIO())
            report.refresh_from_db()

        run_at(29)
        self.assertIsNone(report.safety_escalated_at)
        self.assertEqual(Notification.objects.filter(report=report).count(), 0)

        run_at(30)
        self.assertIsNotNone(report.safety_escalated_at)
        self.assertEqual(
            set(
                Notification.objects.filter(report=report).values_list(
                    "user__username", flat=True
                )
            ),
            {"safety_admin_up", "safety_boss"},
        )

        run_at(35)
        self.assertEqual(
            Notification.objects.filter(report=report, user=self.admin_up).count(), 1
        )
        self.assertEqual(
            Notification.objects.filter(report=report, user=self.boss).count(), 1
        )

        run_at(60)
        self.assertIsNotNone(report.safety_escalated_again_at)
        self.assertEqual(
            Notification.objects.filter(report=report, user=self.admin_up).count(), 1
        )
        self.assertEqual(
            Notification.objects.filter(report=report, user=self.boss).count(), 2
        )

        run_at(65)
        self.assertEqual(
            Notification.objects.filter(report=report, user=self.boss).count(), 2
        )

    def test_escalation_skips_acknowledged_reports(self):
        base = timezone.now()
        with patch("django.utils.timezone.now", return_value=base):
            report = self._make_report(
                "nanga taar road par gira hai", "Live wire on the road."
            )
        self.client.force_login(self.officer_up)
        self.client.post(f"/reports/{report.id}/safety-ack/")
        Notification.objects.all().delete()
        with patch(
            "django.utils.timezone.now", return_value=base + timedelta(minutes=61)
        ):
            call_command("escalate_safety", stdout=StringIO())
        report.refresh_from_db()
        self.assertIsNone(report.safety_escalated_at)
        self.assertEqual(Notification.objects.filter(report=report).count(), 0)

    def test_escalation_command_skips_when_flag_off(self):
        output = StringIO()
        with self.settings(AI_FEATURES={"SAFETY_LANE": False}):
            call_command("escalate_safety", stdout=output)
        self.assertIn("disabled", output.getvalue().lower())
        self.assertEqual(Notification.objects.count(), 0)

    def test_seeded_safety_report_banners_right_staff_and_escalates(self):
        base = timezone.now()
        with patch("django.utils.timezone.now", return_value=base):
            call_command(
                "seed_demo_data", count=6, offline=True, stdout=StringIO()
            )
        report = Report.objects.get(
            title="nanga taar road par gira hai", citizen__username__startswith="demo_"
        )
        self.assertTrue(report.safety_critical)
        self.assertEqual(report.safety_type, "exposed_wire")
        self.assertEqual(report.assigned_to.username, "demo_off_up")

        for username in ("demo_admin_up", "demo_off_up"):
            self.client.force_login(User.objects.get(username=username))
            body = self.client.get("/dashboard/").content.decode()
            self.assertIn("safety-critical report", body)
            self.assertIn("Safety critical", body)
        self.client.force_login(User.objects.get(username="demo_admin_mh"))
        body = self.client.get("/dashboard/").content.decode()
        self.assertNotIn("safety-critical report", body)

        with patch(
            "django.utils.timezone.now", return_value=base + timedelta(minutes=31)
        ):
            call_command("escalate_safety", stdout=StringIO())
        report.refresh_from_db()
        self.assertIsNotNone(report.safety_escalated_at)
        notified = set(
            Notification.objects.filter(report=report).values_list(
                "user__username", flat=True
            )
        )
        self.assertIn("demo_admin_up", notified)
        self.assertIn("demo_superadmin", notified)
        self.assertNotIn("demo_admin_mh", notified)


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"SAFETY_LANE": True})
class SafetyPublicMetricTests(TestCase):
    def setUp(self):
        cache.clear()
        self.citizen = User.objects.create_user(
            "safety_public_citizen", "safety_public@example.com", "Pass12345"
        )

    def tearDown(self):
        cache.clear()

    def _resolved_report(self, title, *, created_hours, resolved_hours, sla_hours):
        now = timezone.now()
        report = Report.objects.create(
            citizen=self.citizen,
            title=title,
            description="Resolved safety fixture.",
            category="road",
            state="UP",
            status="resolved",
            safety_critical=True,
            safety_type="exposed_wire",
            priority="critical",
        )
        Report.objects.filter(pk=report.pk).update(
            created_at=now - timedelta(hours=created_hours),
            resolved_at=now - timedelta(hours=resolved_hours),
            sla_due=now - timedelta(hours=sla_hours),
        )
        return report

    def test_civic_pulse_counts_only_safety_reports_resolved_within_sla(self):
        self._resolved_report(
            "Inside safety SLA", created_hours=2, resolved_hours=1, sla_hours=-1
        )
        self._resolved_report(
            "Outside safety SLA", created_hours=10, resolved_hours=1, sla_hours=5
        )
        summary = public.summary_metrics(public.public_reports())
        self.assertEqual(summary["safety_resolved_within_sla"], 1)


class SmsBackendTests(SimpleTestCase):
    @override_settings(SMS_BACKEND="console")
    def test_console_backend_never_raises_and_masks_number(self):
        output = StringIO()
        with patch("reports.sms.sys.stdout", output):
            self.assertTrue(send_sms("+919876543210", "Report #1 needs attention"))
        self.assertIn("Report #1", output.getvalue())
        self.assertNotIn("9876543210", output.getvalue())
        self.assertFalse(send_sms("", "No recipient"))

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="http://example.invalid/sms")
    def test_http_backend_failure_returns_false_without_raising(self):
        with patch("reports.sms.requests.post", side_effect=Exception("network down")):
            self.assertFalse(send_sms("+919876543210", "Report #1"))
