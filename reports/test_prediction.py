from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from . import prediction
from .models import HotspotSnapshot, Notification, Profile, Report


class PredictionTestBase(TestCase):
    def setUp(self):
        cache.clear()
        self.citizen = User.objects.create_user(
            "pred_citizen", "pred_citizen@example.com", "Pass12345"
        )
        self.officer = User.objects.create_user(
            "pred_officer", "pred_officer@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.officer,
            defaults={
                "role": "officer",
                "state": "UP",
                "department": "Roads & Infrastructure Dept.",
            },
        )
        self.admin = User.objects.create_user(
            "pred_admin", "pred_admin@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin, defaults={"role": "admin", "state": "UP"}
        )
        self.boss = User.objects.create_superuser(
            "pred_boss", "pred_boss@example.com", "Pass12345"
        )
        Profile.objects.update_or_create(
            user=self.boss, defaults={"role": "superadmin", "state": ""}
        )

    def tearDown(self):
        cache.clear()

    def _report(
        self,
        title,
        *,
        citizen=None,
        status="reported",
        state="UP",
        category="road",
        priority="high",
        created_at=None,
        resolved_hours=None,
        assigned_to=None,
        sla_hours=None,
        latitude=None,
        longitude=None,
        description="Prediction fixture report.",
        needs_review=False,
        flag_reason="",
    ):
        created = created_at or timezone.now()
        resolved_at = (
            created + timedelta(hours=resolved_hours)
            if status in ("resolved", "confirmed") and resolved_hours is not None
            else None
        )
        sla_due = created + timedelta(hours=sla_hours) if sla_hours is not None else None
        report = Report.objects.create(
            citizen=citizen or self.citizen,
            title=title,
            description=description,
            category=category,
            state=state,
            priority=priority,
            status=status,
            resolved_at=resolved_at,
            assigned_to=assigned_to,
            sla_due=sla_due,
            latitude=latitude,
            longitude=longitude,
            needs_review=needs_review,
            flag_reason=flag_reason,
        )
        Report.objects.filter(pk=report.pk).update(created_at=created, updated_at=created)
        report.refresh_from_db()
        return report

    def _history(
        self,
        *,
        count=None,
        durations=None,
        state="UP",
        category="road",
        priority="high",
        status="resolved",
        days_ago=30,
    ):
        if durations is None:
            durations = [index + 1 for index in range(count or 20)]
        base = timezone.now() - timedelta(days=days_ago)
        reports = []
        for index, hours in enumerate(durations):
            created = base + timedelta(minutes=index)
            reports.append(
                self._report(
                    f"Resolved history {category} {index}",
                    status=status,
                    state=state,
                    category=category,
                    priority=priority,
                    created_at=created,
                    resolved_hours=hours,
                )
            )
        return reports


class PredictionMathAndEstimateTests(PredictionTestBase):
    def test_percentile_results_match_hand_computed_example(self):
        values = [10, 20, 30, 40]
        self.assertEqual(prediction.percentile_cont(values, 0.5), 25.0)
        self.assertAlmostEqual(prediction.percentile_cont(values, 0.8), 34.0)
        self.assertIsNone(prediction.percentile_cont([], 0.5))
        stats = prediction._stats_from_durations(values)
        self.assertEqual(stats, {"sample_size": 4, "p50_hours": 25.0, "p80_hours": 34.0})

        self._history(durations=list(range(1, 21)))
        result = prediction.estimate(Report(state="UP", category="road", priority="high"))
        self.assertEqual(result["sample_size"], 20)
        self.assertEqual(result["p50_hours"], 10.5)
        self.assertEqual(result["p80_hours"], 16.2)
        self.assertEqual(result["level"], "state_category_priority")
        self.assertEqual(result["confidence"], 0.2)

    def test_group_fallback_order_uses_most_specific_group_with_20_samples(self):
        self._history(count=20, state="UP", category="road", priority="high")
        self._history(count=15, state="UP", category="water", priority="high")
        self._history(count=10, state="UP", category="water", priority="medium")
        self._history(count=10, state="UP", category="garbage", priority="low")
        self._history(count=10, state="MH", category="garbage", priority="low")
        self._history(count=10, state="DL", category="light", priority="high")
        self._history(count=10, state="KA", category="light", priority="high")

        cases = [
            ("UP", "road", "high", "state_category_priority", 20),
            ("UP", "water", "high", "state_category", 25),
            ("MH", "garbage", "low", "category_priority", 20),
            ("DL", "light", "medium", "category", 20),
            ("TN", "tree", "critical", "all", 85),
        ]
        for state, category, priority, expected_level, expected_sample in cases:
            with self.subTest(level=expected_level):
                report = Report(state=state, category=category, priority=priority)
                result = prediction.estimate(report)
                self.assertIsNotNone(result)
                self.assertEqual(result["level"], expected_level)
                self.assertEqual(result["sample_size"], expected_sample)

    def test_fewer_than_20_samples_returns_none_and_excludes_unuseable_rows(self):
        for index in range(19):
            self._history(count=1, durations=[24], days_ago=20 + index)
        for index in range(3):
            self._report(
                f"Flagged review {index}",
                status="resolved",
                created_at=timezone.now() - timedelta(days=20, minutes=index),
                resolved_hours=24,
                needs_review=True,
            )
            self._report(
                f"Spam {index}",
                status="resolved",
                created_at=timezone.now() - timedelta(days=20, minutes=index),
                resolved_hours=24,
                flag_reason="spam",
            )
            self._report(
                f"Old {index}",
                status="resolved",
                created_at=timezone.now() - timedelta(days=400 + index),
                resolved_hours=24,
            )
            self._report(
                f"Open {index}",
                status="progress",
                created_at=timezone.now() - timedelta(days=20, minutes=index),
            )
        cache.clear()
        candidate = Report(state="UP", category="road", priority="high")
        self.assertIsNone(prediction.estimate(candidate))

        self._history(count=1, durations=[24], days_ago=20)
        cache.clear()
        result = prediction.estimate(candidate)
        self.assertIsNotNone(result)
        self.assertEqual(result["sample_size"], 20)

    def test_group_result_is_cached_for_reuse(self):
        self._history(count=20)
        cache.clear()
        candidate = Report(state="UP", category="road", priority="high")
        first = prediction.estimate(candidate)
        self.assertEqual(first["sample_size"], 20)
        self.assertIsNotNone(
            cache.get("prediction:v1:group:state_category_priority:UP|road|high")
        )
        with patch("reports.prediction._sqlite_group_stats") as query:
            second = prediction.estimate(candidate)
        query.assert_not_called()
        self.assertEqual(first, second)

    def test_eta_remaining_range_and_four_hour_floor(self):
        self._history(durations=list(range(1, 21)))
        cache.clear()
        now = timezone.now()
        fresh = Report(state="UP", category="road", priority="high", created_at=now)
        eta = prediction.eta(fresh, now=now)
        self.assertEqual(eta["p50_hours"], 10.5)
        self.assertEqual(eta["p80_hours"], 16.2)
        self.assertEqual(eta["sample_size"], 20)

        eight_hours = Report(
            state="UP",
            category="road",
            priority="high",
            created_at=now - timedelta(hours=8),
        )
        eta = prediction.eta(eight_hours, now=now)
        self.assertEqual(eta["p50_hours"], 4.0)
        self.assertEqual(eta["p80_hours"], 8.2)

        late = Report(
            state="UP",
            category="road",
            priority="high",
            created_at=now - timedelta(hours=30),
        )
        eta = prediction.eta(late, now=now)
        self.assertEqual(eta["p50_hours"], 4.0)
        self.assertEqual(eta["p80_hours"], 4.0)

        resolved = Report(
            state="UP",
            category="road",
            priority="high",
            status="resolved",
            created_at=now,
        )
        self.assertIsNone(prediction.eta(resolved, now=now))

    def test_postgresql_path_uses_percentile_cont(self):
        class FakeCursor:
            def __init__(self, row=None, rows=None):
                self.row = row
                self.rows = rows or []
                self.sql = ""
                self.params = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchone(self):
                return self.row

            def fetchall(self):
                return self.rows

        class FakeConnection:
            vendor = "postgresql"

            def __init__(self, cursor):
                self._cursor = cursor

            def cursor(self):
                return self._cursor

        cursor = FakeCursor(row=(12.5, 30.24, 20))
        with patch.object(prediction, "connection", FakeConnection(cursor)):
            stats = prediction._pg_group_stats(
                ("state", "category", "priority"), ("UP", "road", "high")
            )
        self.assertIn("percentile_cont(0.5)", cursor.sql)
        self.assertIn("percentile_cont(0.8)", cursor.sql)
        self.assertIn("::double precision", cursor.sql)
        self.assertEqual(cursor.params[1:], ["UP", "road", "high"])
        self.assertEqual(stats, {"sample_size": 20, "p50_hours": 12.5, "p80_hours": 30.2})

        grouped_cursor = FakeCursor(rows=[("UP", "road", "high", 10.0, 20.0, 25)])
        with patch.object(prediction, "connection", FakeConnection(grouped_cursor)):
            grouped = prediction._pg_grouped_stats("state_category_priority")
        self.assertIn("GROUP BY state, category, priority", grouped_cursor.sql)
        self.assertEqual(
            grouped[("UP", "road", "high")],
            {"sample_size": 25, "p50_hours": 10.0, "p80_hours": 20.0},
        )

    def test_breach_risk_label_boundaries_and_minimum_comparable_cases(self):
        now = timezone.now()
        cases = [
            ([2] * 15 + [100] * 5, 25.0, "Low"),
            ([2] * 14 + [100] * 6, 30.0, "Medium"),
            ([2] * 8 + [100] * 12, 60.0, "Medium"),
            ([2] * 7 + [100] * 13, 65.0, "High"),
        ]
        for durations, expected_percent, expected_label in cases:
            Report.objects.all().delete()
            cache.clear()
            self._history(durations=durations)
            candidate = self._report(
                "Risk boundary candidate",
                created_at=now - timedelta(hours=1),
                sla_hours=24,
            )
            risk = prediction.breach_risk(candidate, now=now)
            self.assertIsNotNone(risk)
            self.assertEqual(risk["percent"], expected_percent)
            self.assertEqual(risk["label"], expected_label)
            self.assertEqual(risk["sample_size"], 20)
            self.assertEqual(risk["history_size"], 20)

        self.assertEqual(prediction._risk_label(29.9), "Low")
        self.assertEqual(prediction._risk_label(30.0), "Medium")
        self.assertEqual(prediction._risk_label(60.0), "Medium")
        self.assertEqual(prediction._risk_label(60.1), "High")

        Report.objects.all().delete()
        cache.clear()
        self._history(durations=[2] * 10, category="road")
        self._history(durations=[2] * 10, category="water")
        spread = self._report(
            "Risk uses full history",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
        )
        spread_risk = prediction.breach_risk(spread, now=now)
        self.assertIsNotNone(spread_risk)
        self.assertEqual(spread_risk["sample_size"], 20)
        self.assertEqual(spread_risk["label"], "Low")

        Report.objects.all().delete()
        cache.clear()
        self._history(durations=[2] * 10 + [100] * 10)
        thin = self._report(
            "Too few comparable cases",
            created_at=now - timedelta(hours=150),
            sla_hours=300,
        )
        self.assertIsNone(prediction.breach_risk(thin, now=now))

        Report.objects.all().delete()
        cache.clear()
        overdue = self._report(
            "Already overdue",
            created_at=now - timedelta(hours=48),
            sla_hours=24,
        )
        breached = prediction.breach_risk(overdue, now=now)
        self.assertEqual(breached["percent"], 100.0)
        self.assertEqual(breached["label"], "Breached")
        self.assertTrue(breached["breached"])

        closed = self._report(
            "Closed report",
            status="resolved",
            created_at=now - timedelta(hours=1),
            resolved_hours=1,
            sla_hours=24,
        )
        self.assertIsNone(prediction.breach_risk(closed, now=now))


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"PREDICTION": True})
class PredictionUiTests(PredictionTestBase):
    def test_citizen_detail_shows_estimate_only_with_enough_history_and_flag(self):
        report = self._report(
            "Citizen estimate report",
            created_at=timezone.now(),
            sla_hours=48,
        )
        self.client.force_login(self.citizen)
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertEqual(self.client.get(f"/reports/{report.id}/").status_code, 200)
        self.assertNotIn("This is an estimate, not a promise.", body)
        self.assertNotIn("Similar reports are usually fixed", body)

        self._history(durations=list(range(1, 21)))
        cache.clear()
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertIn(
            "Similar reports are usually fixed in about 0.4 to 0.7 days "
            "(based on 20 past reports).",
            body,
        )
        self.assertIn("This is an estimate, not a promise.", body)

        with self.settings(AI_FEATURES={"PREDICTION": False}):
            body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertNotIn("This is an estimate, not a promise.", body)
        self.assertNotIn("Expected fix time", body)

    def test_staff_dashboard_and_my_tasks_show_risk_column_and_high_risk_filter(self):
        self._history(durations=[2] * 5 + [100] * 15, category="road", priority="high")
        now = timezone.now()
        high_report = self._report(
            "Pothole candidate alpha",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
            category="road",
            priority="high",
        )
        low_report = self._report(
            "Water candidate beta",
            created_at=now - timedelta(hours=1),
            sla_hours=200,
            assigned_to=self.officer,
            category="water",
            priority="high",
        )
        cache.clear()

        self.client.force_login(self.admin)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn("SLA risk", body)
        self.assertIn("High risk", body)
        self.assertIn("Pothole candidate alpha", body)
        self.assertIn("High 75%", body)
        self.assertIn("Low 0%", body)
        filtered = self.client.get("/dashboard/?risk=high").content.decode()
        self.assertIn("Pothole candidate alpha", filtered)
        self.assertIn("High 75%", filtered)
        self.assertNotIn("Water candidate beta", filtered)

        self.client.force_login(self.officer)
        body = self.client.get("/my-tasks/").content.decode()
        self.assertIn("SLA risk", body)
        self.assertIn("High risk", body)
        self.assertIn("SLA risk: High 75%", body)
        self.assertIn("SLA risk: Low 0%", body)
        filtered = self.client.get("/my-tasks/?risk=high").content.decode()
        self.assertIn("Pothole candidate alpha", filtered)
        self.assertIn("SLA risk: High 75%", filtered)
        self.assertNotIn("Water candidate beta", filtered)

        with self.settings(AI_FEATURES={"PREDICTION": False}):
            self.client.force_login(self.admin)
            body = self.client.get("/dashboard/").content.decode()
            self.assertNotIn("SLA risk", body)
            self.assertNotIn("High risk", body)
            self.client.force_login(self.officer)
            body = self.client.get("/my-tasks/").content.decode()
            self.assertNotIn("SLA risk", body)
            self.assertNotIn("High risk", body)
        self.assertTrue(high_report.pk)
        self.assertTrue(low_report.pk)

    def test_public_preview_and_citizen_pages_show_no_estimate_when_data_thin(self):
        report = self._report(
            "Thin data report",
            created_at=timezone.now(),
            sla_hours=48,
        )
        public_body = self.client.get(f"/transparency/report/{report.id}/")
        self.assertEqual(public_body.status_code, 200)
        public_payload = public_body.json()
        for key in ("estimate", "repair_estimate", "p50_hours", "p80_hours", "eta"):
            self.assertNotIn(key, public_payload)
        self.assertNotIn("Similar reports are usually fixed", public_body.content.decode())

        self.client.force_login(self.citizen)
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertNotIn("Similar reports are usually fixed", body)
        self.assertNotIn("This is an estimate, not a promise.", body)

        self._history(durations=list(range(1, 21)))
        cache.clear()
        body = self.client.get(f"/reports/{report.id}/").content.decode()
        self.assertIn("Similar reports are usually fixed", body)
        self.assertIn("(based on 20 past reports).", body)
        self.assertIn("This is an estimate, not a promise.", body)

    def test_prediction_surfaces_respect_role_permissions(self):
        HotspotSnapshot.objects.create(
            month=timezone.localdate().replace(day=1),
            cell_lat=Decimal("28.61"),
            cell_lng=Decimal("77.20"),
            count=12,
        )
        self.client.force_login(self.citizen)
        self.assertRedirects(self.client.get("/dashboard/"), "/reports/")
        self.assertRedirects(self.client.get("/console/"), "/reports/")
        citizen_dashboard = self.client.get("/reports/").content.decode()
        self.assertNotIn("SLA risk", citizen_dashboard)
        self.assertNotIn("Seasonal hotspots", citizen_dashboard)

        self.client.force_login(self.officer)
        self.assertRedirects(self.client.get("/console/"), "/dashboard/")
        officer_console = self.client.get("/console/", follow=True).content.decode()
        self.assertNotIn("Seasonal hotspots", officer_console)
        self.assertNotIn("Historical pattern, not a forecast.", officer_console)

        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get("/console/"), "/dashboard/")
        admin_console = self.client.get("/console/", follow=True).content.decode()
        self.assertNotIn("Seasonal hotspots", admin_console)

        self.client.logout()
        response = self.client.get("/console/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

        self.client.force_login(self.boss)
        boss_console = self.client.get("/console/").content.decode()
        self.assertIn("Seasonal hotspots", boss_console)
        self.assertIn("Historical pattern, not a forecast.", boss_console)

    def test_invalid_risk_filter_and_missing_sla_are_safe(self):
        self._history(durations=[2] * 5 + [100] * 15)
        now = timezone.now()
        no_sla = self._report(
            "Report without SLA",
            created_at=now - timedelta(hours=1),
            assigned_to=self.officer,
        )
        with_sla = self._report(
            "Report with SLA",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
        )
        self.client.force_login(self.admin)
        for query in ("?risk=high", "?risk=low", "?risk=<script>alert(1)</script>", "?risk="):
            response = self.client.get(f"/dashboard/{query}")
            self.assertEqual(response.status_code, 200)
            body = response.content.decode()
            self.assertNotIn("<script>alert(1)</script>", body)
        filtered = self.client.get("/dashboard/?risk=high").content.decode()
        self.assertIn("Report with SLA", filtered)
        self.assertNotIn("Report without SLA", filtered)

        self.client.force_login(self.officer)
        for query in ("?risk=high", "?risk=low", "?risk=<script>alert(1)</script>"):
            response = self.client.get(f"/my-tasks/{query}")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("<script>alert(1)</script>", response.content.decode())
        body = self.client.get("/my-tasks/").content.decode()
        self.assertIn("SLA risk: not enough data", body)
        self.assertTrue(no_sla.pk)
        self.assertTrue(with_sla.pk)

    def test_staff_pages_stay_within_fixed_query_budget(self):
        self._history(durations=[2] * 5 + [100] * 15)
        now = timezone.now()
        for index in range(10):
            self._report(
                f"Budget report {index}",
                created_at=now - timedelta(hours=1, minutes=index),
                sla_hours=24,
                assigned_to=self.officer,
            )
        cache.clear()

        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as dashboard_queries:
            response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(dashboard_queries), 30)

        with CaptureQueriesContext(connection) as filtered_queries:
            response = self.client.get("/dashboard/?risk=high")
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(filtered_queries), 30)

        self.client.force_login(self.officer)
        with CaptureQueriesContext(connection) as task_queries:
            response = self.client.get("/my-tasks/")
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(task_queries), 25)


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"PREDICTION": True})
class SlaRiskNotificationTests(PredictionTestBase):
    def test_notify_sla_risk_notifies_once_and_skips_low_risk(self):
        self._history(durations=[2] * 5 + [100] * 15, category="road", priority="high")
        now = timezone.now()
        assigned = self._report(
            "Assigned high risk",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
        )
        unassigned = self._report(
            "Unassigned high risk",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
        )
        low = self._report(
            "Low risk report",
            created_at=now - timedelta(hours=1),
            sla_hours=200,
            assigned_to=self.officer,
        )
        cache.clear()

        call_command("notify_sla_risk", stdout=StringIO())
        assigned.refresh_from_db()
        unassigned.refresh_from_db()
        low.refresh_from_db()
        self.assertIsNotNone(assigned.risk_notified_at)
        self.assertIsNotNone(unassigned.risk_notified_at)
        self.assertIsNone(low.risk_notified_at)
        officer_notice = Notification.objects.filter(
            user=self.officer, report=assigned, message__contains="75.0%"
        )
        self.assertEqual(officer_notice.count(), 1)
        self.assertEqual(
            Notification.objects.filter(user=self.admin, report=unassigned).count(), 1
        )
        self.assertFalse(
            Notification.objects.filter(user=self.officer, report=unassigned).exists()
        )
        total_notifications = Notification.objects.count()
        notified_at = assigned.risk_notified_at

        call_command("notify_sla_risk", stdout=StringIO())
        self.assertEqual(Notification.objects.count(), total_notifications)
        assigned.refresh_from_db()
        self.assertEqual(assigned.risk_notified_at, notified_at)

    def test_notify_sla_risk_threshold_is_70_percent(self):
        self._history(durations=[2] * 7 + [100] * 13, category="road", priority="high")
        now = timezone.now()
        candidate = self._report(
            "Below threshold high risk",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
        )
        cache.clear()
        call_command("notify_sla_risk", stdout=StringIO())
        candidate.refresh_from_db()
        self.assertIsNone(candidate.risk_notified_at)
        self.assertEqual(Notification.objects.count(), 0)

        Report.objects.all().delete()
        cache.clear()
        self._history(durations=[2] * 6 + [100] * 14)
        exact = self._report(
            "Exactly at threshold",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
        )
        overdue = self._report(
            "Already breached",
            created_at=now - timedelta(hours=48),
            sla_hours=24,
            assigned_to=self.officer,
        )
        cache.clear()
        call_command("notify_sla_risk", stdout=StringIO())
        exact.refresh_from_db()
        overdue.refresh_from_db()
        self.assertIsNotNone(exact.risk_notified_at)
        self.assertIsNotNone(overdue.risk_notified_at)
        self.assertEqual(
            Notification.objects.filter(user=self.officer, report=exact, message__contains="70").count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(
                user=self.officer, report=overdue, message__contains="breached"
            ).count(),
            1,
        )

    def test_notify_sla_risk_skips_when_flag_off(self):
        self._history(durations=[2] * 5 + [100] * 15)
        now = timezone.now()
        candidate = self._report(
            "Disabled risk notice",
            created_at=now - timedelta(hours=1),
            sla_hours=24,
            assigned_to=self.officer,
        )
        cache.clear()
        output = StringIO()
        with self.settings(AI_FEATURES={"PREDICTION": False}):
            call_command("notify_sla_risk", stdout=output)
        candidate.refresh_from_db()
        self.assertIsNone(candidate.risk_notified_at)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertIn("disabled", output.getvalue().lower())


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"PREDICTION": True})
class HotspotTests(PredictionTestBase):
    def _previous_month_start(self):
        now = timezone.localtime(timezone.now())
        first_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        previous = first_this_month - timedelta(days=1)
        return previous.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def test_compute_hotspots_groups_cells_months_and_console_shows_note(self):
        month_start = self._previous_month_start()
        created = month_start + timedelta(days=10, hours=12)
        for index in range(5):
            self._report(
                f"Waterlogging drain report {index}",
                created_at=created + timedelta(minutes=index),
                category="road" if index == 0 else "water",
                description="Waterlogging near a blocked drain.",
                latitude=Decimal(f"28.61{index}"),
                longitude=Decimal(f"77.20{index}"),
            )
        for index in range(4):
            self._report(
                f"Small group water report {index}",
                created_at=created + timedelta(minutes=index),
                category="water",
                latitude=Decimal(f"26.85{index}"),
                longitude=Decimal(f"80.95{index}"),
            )
        for index in range(6):
            self._report(
                f"No coordinate water report {index}",
                created_at=created + timedelta(minutes=index),
                category="water",
            )

        call_command("compute_hotspots", stdout=StringIO())
        self.assertEqual(HotspotSnapshot.objects.count(), 1)
        snapshot = HotspotSnapshot.objects.get()
        self.assertEqual(snapshot.month, month_start.date())
        self.assertEqual(snapshot.cell_lat, Decimal("28.61"))
        self.assertEqual(snapshot.cell_lng, Decimal("77.20"))
        self.assertEqual(snapshot.count, 5)

        call_command("compute_hotspots", stdout=StringIO())
        self.assertEqual(HotspotSnapshot.objects.count(), 1)

        self.client.force_login(self.boss)
        body = self.client.get("/console/").content.decode()
        self.assertIn("Seasonal hotspots", body)
        self.assertIn("Historical pattern, not a forecast.", body)
        self.assertIn("28.61", body)
        self.assertIn("77.20", body)

        with self.settings(AI_FEATURES={"PREDICTION": False}):
            body = self.client.get("/console/").content.decode()
        self.assertNotIn("Seasonal hotspots", body)
        self.assertNotIn("Historical pattern, not a forecast.", body)

    def test_compute_hotspots_skips_when_flag_off(self):
        output = StringIO()
        with self.settings(AI_FEATURES={"PREDICTION": False}):
            call_command("compute_hotspots", stdout=output)
        self.assertEqual(HotspotSnapshot.objects.count(), 0)
        self.assertIn("disabled", output.getvalue().lower())
