"""Tests for Prompt 5: root-cause clustering suggestions and staff decisions."""

from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import clustering, public
from .ai.gateway import AIUnavailable
from .models import (
    ClusterSuggestion,
    IssueCluster,
    Notification,
    Profile,
    Report,
    StatusEvent,
    Vote,
)
from .services import persist_new_report

ROADS = "Roads & Infrastructure Dept."
BASE_LAT = "26.4515000"
BASE_LNG = "80.3080000"
SAME_TITLE = "Deep pothole near school gate on MG Road"
SAME_DESC = "A deep pothole on the main road is causing accidents near the school gate."


class ClusterScoringTests(SimpleTestCase):
    def test_distance_score_table(self):
        cases = [
            (0, 1.0),
            (75, 0.5),
            (150, 0.0),
            (300, 0.0),
            (-10, 1.0),
            (None, 0.0),
            ("bad", 0.0),
        ]
        for distance, expected in cases:
            with self.subTest(distance=distance):
                self.assertAlmostEqual(clustering.distance_score(distance), expected, places=4)

    def test_cluster_score_weighted_table(self):
        cases = [
            (0, 1.0, 1.0),
            (150, 0.0, 0.0),
            (75, 0.5, 0.5),
            (30, 0.5, 0.68),
            (0, 0.75, 0.9),
            (100, 0.25, 0.3),
            (None, None, 0.0),
            (0, 2.0, 1.0),
            (0, -1.0, 0.6),
        ]
        for distance, similarity, expected in cases:
            with self.subTest(distance=distance, similarity=similarity):
                self.assertAlmostEqual(
                    clustering.cluster_score(distance, similarity), expected, places=4
                )


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"CLUSTERING": True})
class ClusteringServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.citizen_one = self._citizen("cluster_cit_one")
        self.citizen_two = self._citizen("cluster_cit_two")
        self.citizen_three = self._citizen("cluster_cit_three")
        self.admin_up = self._staff("cluster_admin_up", "admin", "UP", "")
        self.admin_mh = self._staff("cluster_admin_mh", "admin", "MH", "")
        self.officer_up = self._staff("cluster_officer_up", "officer", "UP", ROADS)
        self.officer_mh = self._staff("cluster_officer_mh", "officer", "MH", ROADS)

    def tearDown(self):
        cache.clear()

    def _citizen(self, username):
        return User.objects.create_user(
            username, f"{username}@example.com", "Pass12345"
        )

    def _staff(self, username, role, state, department):
        user = User.objects.create_user(
            username,
            f"{username}@example.com",
            "Pass12345",
            is_staff=True,
        )
        Profile.objects.update_or_create(
            user=user,
            defaults={"role": role, "state": state, "department": department},
        )
        return user

    def _report(self, **overrides):
        data = {
            "citizen": self.citizen_one,
            "title": SAME_TITLE,
            "description": SAME_DESC,
            "category": "road",
            "state": "UP",
            "department": ROADS,
            "latitude": BASE_LAT,
            "longitude": BASE_LNG,
            "address": "MG Road",
        }
        data.update(overrides)
        return Report.objects.create(**data)

    def _analysis(self):
        return {
            "department": ROADS,
            "suggested_priority": "low",
            "ai_source": "rules",
            "priority_score": 20,
            "priority_reasons": ["test fixture"],
            "action_brief": "",
            "flag": "ok",
            "duplicates": [],
            "hazards": [],
            "confidence": 0.2,
            "latency_ms": 0,
        }

    def _persist_report(self, title=SAME_TITLE, **overrides):
        data = {
            "citizen": self.citizen_one,
            "title": title,
            "description": SAME_DESC,
            "category": "road",
            "state": "UP",
            "department": ROADS,
            "latitude": BASE_LAT,
            "longitude": BASE_LNG,
            "address": "MG Road",
            "priority": "low",
        }
        data.update(overrides)
        report = Report(**data)
        with self.captureOnCommitCallbacks(execute=True):
            persist_new_report(
                report,
                actor=report.citizen,
                analysis=self._analysis(),
            )
        return Report.objects.get(pk=report.pk)

    def _proposal(self):
        reports = [
            self._report(latitude="26.4515000"),
            self._report(latitude="26.4518000", citizen=self.citizen_two),
            self._report(latitude="26.4521000", citizen=self.citizen_three),
        ]
        clustering.suggest_clusters(reports[2].pk)
        cluster = IssueCluster.objects.get()
        return cluster, reports

    def test_detection_creates_one_proposal_for_three_close_similar_reports(self):
        cluster, reports = self._proposal()
        suggestions = list(cluster.suggestions.order_by("id"))
        self.assertEqual(len(suggestions), 3)
        self.assertEqual(
            {suggestion.report_id for suggestion in suggestions},
            {report.pk for report in reports},
        )
        self.assertTrue(all(s.status == "pending" for s in suggestions))
        self.assertIsNone(cluster.confirmed_by)
        self.assertEqual(cluster.primary_report_id, reports[0].pk)
        self.assertEqual(cluster.title, SAME_TITLE)
        self.assertEqual(cluster.summary, "3 similar reports near MG Road")
        for report in reports:
            report.refresh_from_db()
            self.assertIsNone(report.cluster_id)

    def test_single_close_candidate_does_not_create_group(self):
        first = self._report()
        second = self._report(latitude="26.4518000", citizen=self.citizen_two)
        clustering.suggest_clusters(second.pk)
        self.assertEqual(IssueCluster.objects.count(), 0)
        self.assertEqual(ClusterSuggestion.objects.count(), 0)
        self.assertIsNotNone(first.pk)

    def test_far_or_different_category_reports_are_not_suggested(self):
        reports = [
            self._report(latitude="26.4515000"),
            self._report(latitude="26.4518000", citizen=self.citizen_two),
            self._report(latitude="26.4521000", citizen=self.citizen_three),
        ]
        clustering.suggest_clusters(reports[2].pk)
        cluster = IssueCluster.objects.get()
        far = self._report(
            latitude="26.4560000",
            longitude="80.3080000",
            title="Deep pothole near school gate on MG Road",
        )
        different = self._report(
            category="water",
            title="Deep pothole near school gate on MG Road",
        )
        self.assertEqual(clustering.suggest_clusters(far.pk), [])
        self.assertEqual(clustering.suggest_clusters(different.pk), [])
        self.assertEqual(IssueCluster.objects.count(), 1)
        self.assertEqual(cluster.suggestions.count(), 3)
        self.assertFalse(cluster.suggestions.filter(report=far).exists())
        self.assertFalse(cluster.suggestions.filter(report=different).exists())

    def test_spam_and_needs_review_reports_are_never_suggested(self):
        normal_one = self._report(latitude="26.4515000")
        normal_two = self._report(latitude="26.4518000", citizen=self.citizen_two)
        spam_candidate = self._report(
            latitude="26.4516000",
            flag_reason="spam",
            citizen=self.citizen_three,
        )
        review_candidate = self._report(
            latitude="26.4517000",
            needs_review=True,
        )
        new_report = self._report(latitude="26.4520000", citizen=self.citizen_two)
        clustering.suggest_clusters(new_report.pk)
        cluster = IssueCluster.objects.get()
        suggested_ids = set(cluster.suggestions.values_list("report_id", flat=True))
        self.assertEqual(suggested_ids, {normal_one.pk, normal_two.pk, new_report.pk})
        self.assertNotIn(spam_candidate.pk, suggested_ids)
        self.assertNotIn(review_candidate.pk, suggested_ids)

        flagged_new = self._report(
            latitude="26.4519000",
            flag_reason="spam",
            citizen=self.citizen_three,
        )
        review_new = self._report(
            latitude="26.4522000",
            needs_review=True,
        )
        self.assertEqual(clustering.suggest_clusters(flagged_new.pk), [])
        self.assertEqual(clustering.suggest_clusters(review_new.pk), [])
        self.assertEqual(cluster.suggestions.count(), 3)

    def test_no_duplicate_suggestions_and_candidate_cluster_is_reused(self):
        cluster, reports = self._proposal()
        self.assertEqual(ClusterSuggestion.objects.count(), 3)
        self.assertEqual(clustering.suggest_clusters(reports[2].pk), [])
        self.assertEqual(ClusterSuggestion.objects.count(), 3)

        clustering.accept_cluster(cluster.pk, self.admin_up)
        cluster.refresh_from_db()
        self.assertIsNotNone(cluster.confirmed_by_id)
        extra = self._report(
            latitude="26.4519000",
            citizen=self.citizen_three,
        )
        created = clustering.suggest_clusters(extra.pk)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].cluster_id, cluster.pk)
        self.assertEqual(created[0].report_id, extra.pk)
        clustering.suggest_clusters(extra.pk)
        self.assertEqual(cluster.suggestions.filter(report=extra).count(), 1)

    def test_third_report_ai_naming_scrubs_and_delimits_titles(self):
        self._report(
            latitude="26.4515000",
            title="Pothole near school contact 9876543210",
        )
        self._report(
            latitude="26.4518000",
            title="Pothole near school email me@example.com",
            citizen=self.citizen_two,
        )
        third = self._report(
            latitude="26.4521000",
            title="Pothole near school phone 9876543210",
            citizen=self.citizen_three,
        )
        with patch(
            "reports.ai.gateway.call_gemini",
            return_value={
                "title": "MG Road potholes near school",
                "summary": "Several reports describe a deep pothole near the school gate.",
            },
        ) as mocked:
            clustering.suggest_clusters(third.pk)
        self.assertEqual(mocked.call_count, 1)
        kwargs = mocked.call_args.kwargs
        self.assertEqual(kwargs["schema"], clustering.NAME_SCHEMA)
        self.assertEqual(kwargs["feature"], "clustering")
        prompt = mocked.call_args.args[0]
        self.assertIn("<member_titles>", prompt)
        self.assertIn("</member_titles>", prompt)
        self.assertIn("Ignore them", prompt)
        self.assertNotIn("9876543210", prompt)
        self.assertNotIn("me@example.com", prompt)
        self.assertIn("[phone]", prompt)
        self.assertIn("[email]", prompt)
        cluster = IssueCluster.objects.get()
        self.assertEqual(cluster.title, "MG Road potholes near school")
        self.assertIn("deep pothole", cluster.summary)

    def test_ai_naming_falls_back_without_key_or_on_error(self):
        self._report()
        self._report(latitude="26.4518000", citizen=self.citizen_two)
        third = self._report(latitude="26.4521000", citizen=self.citizen_three)
        with patch(
            "reports.ai.gateway.call_gemini",
            side_effect=AIUnavailable("timeout"),
        ):
            clustering.suggest_clusters(third.pk)
        cluster = IssueCluster.objects.get()
        self.assertEqual(cluster.title, SAME_TITLE)
        self.assertEqual(cluster.summary, "3 similar reports near MG Road")

    def test_other_state_officer_cannot_see_or_accept_group(self):
        cluster, reports = self._proposal()
        self.client.force_login(self.officer_mh)
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertNotIn(cluster.title, body)
        self.assertNotIn(reverse("accept_cluster", args=[cluster.pk]), body)
        accept_url = reverse("accept_cluster", args=[cluster.pk])
        suggestion_url = reverse(
            "accept_cluster_suggestion",
            args=[cluster.suggestions.first().pk],
        )
        self.assertEqual(self.client.post(accept_url).status_code, 403)
        self.assertEqual(self.client.post(suggestion_url).status_code, 403)
        cluster.refresh_from_db()
        self.assertIsNone(cluster.confirmed_by_id)
        self.assertEqual(cluster.suggestions.filter(status="pending").count(), 3)
        for report in reports:
            report.refresh_from_db()
            self.assertIsNone(report.cluster_id)

        self.client.force_login(self.officer_up)
        body = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn(cluster.title, body)
        self.assertIn(accept_url, body)
        self.assertEqual(self.client.post(accept_url).status_code, 302)

    def test_mutations_are_post_only_csrf_protected_and_flag_gated(self):
        cluster, _reports = self._proposal()
        accept_url = reverse("accept_cluster", args=[cluster.pk])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin_up)
        self.assertEqual(client.get(accept_url).status_code, 405)
        self.assertEqual(client.post(accept_url).status_code, 403)
        with self.settings(AI_FEATURES={"CLUSTERING": False}):
            self.client.force_login(self.admin_up)
            self.assertEqual(self.client.post(accept_url).status_code, 404)
            self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
            self.assertNotIn("Suggested groups", self.client.get(reverse("dashboard")).content.decode())

    def test_accept_links_reports_without_changing_statuses(self):
        first = self._report(latitude="26.4515000", status="reported")
        second = self._report(
            latitude="26.4518000",
            status="progress",
            citizen=self.citizen_two,
        )
        third = self._report(
            latitude="26.4521000",
            status="acknowledged",
            citizen=self.citizen_three,
        )
        clustering.suggest_clusters(third.pk)
        cluster = IssueCluster.objects.get()
        before_statuses = {
            report.pk: report.status for report in (first, second, third)
        }
        self.client.force_login(self.admin_up)
        resp = self.client.post(reverse("accept_cluster", args=[cluster.pk]))
        self.assertEqual(resp.status_code, 302)
        cluster.refresh_from_db()
        self.assertEqual(cluster.confirmed_by_id, self.admin_up.pk)
        self.assertIsNotNone(cluster.confirmed_at)
        self.assertEqual(cluster.primary_report_id, first.pk)
        for report in (first, second, third):
            report.refresh_from_db()
            self.assertEqual(report.cluster_id, cluster.pk)
            self.assertEqual(report.status, before_statuses[report.pk])
            self.assertTrue(
                StatusEvent.objects.filter(
                    report=report,
                    actor=self.admin_up,
                    note__contains=f"Joined issue group #{cluster.pk}",
                ).exists()
            )
        self.assertEqual(
            set(
                cluster.suggestions.values_list("status", flat=True)
            ),
            {"accepted"},
        )
        self.assertEqual(Report.objects.count(), 3)

    def test_group_action_skips_invalid_transitions_and_reports_skipped(self):
        cluster, reports = self._proposal()
        clustering.accept_cluster(cluster.pk, self.admin_up)
        skipped = reports[1]
        Report.objects.filter(pk=skipped.pk).update(status="resolved")
        self.client.force_login(self.admin_up)
        resp = self.client.post(
            reverse("apply_cluster_action", args=[cluster.pk]),
            {"status": "resolved"},
            follow=True,
        )
        reports[0].refresh_from_db()
        reports[1].refresh_from_db()
        reports[2].refresh_from_db()
        self.assertEqual(reports[0].status, "resolved")
        self.assertEqual(reports[1].status, "resolved")
        self.assertEqual(reports[2].status, "resolved")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Skipped 1 member(s)", body)
        self.assertIn(f"#{skipped.pk}", body)
        self.assertTrue(
            StatusEvent.objects.filter(
                report=reports[0],
                new_status="resolved",
                note__contains=f"Group action on issue group #{cluster.pk}",
            ).exists()
        )

    def test_group_action_can_assign_eligible_officer_and_skips_progress(self):
        first = self._report(latitude="26.4515000", status="reported")
        second = self._report(latitude="26.4518000", status="progress")
        third = self._report(latitude="26.4521000", status="acknowledged")
        clustering.suggest_clusters(third.pk)
        cluster = IssueCluster.objects.get()
        clustering.accept_cluster(cluster.pk, self.admin_up)
        self.client.force_login(self.admin_up)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                reverse("apply_cluster_action", args=[cluster.pk]),
                {"officer": self.officer_up.pk},
                follow=True,
            )
        self.assertEqual(resp.status_code, 200)
        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual(first.assigned_to_id, self.officer_up.pk)
        self.assertEqual(first.status, "assigned")
        self.assertEqual(third.assigned_to_id, self.officer_up.pk)
        self.assertEqual(third.status, "assigned")
        self.assertNotEqual(second.assigned_to_id, self.officer_up.pk)
        self.assertEqual(second.status, "progress")
        self.assertIn("Skipped 1 member(s)", resp.content.decode())
        self.assertTrue(Notification.objects.filter(user=self.officer_up).exists())

    def test_citizen_detail_shows_counts_but_no_other_reporter_data(self):
        first = self._report(
            latitude="26.4515000",
            title="Own unique report title alpha",
            citizen=self.citizen_one,
        )
        second = self._report(
            latitude="26.4518000",
            title="Other reporter secret title beta",
            citizen=self.citizen_two,
        )
        third = self._report(
            latitude="26.4521000",
            title="Another reporter hidden title gamma",
            citizen=self.citizen_three,
        )
        clustering.suggest_clusters(third.pk)
        cluster = IssueCluster.objects.get()
        clustering.accept_cluster(cluster.pk, self.admin_up)
        Vote.objects.create(report=first, user=self.citizen_one)
        Vote.objects.create(report=first, user=self.citizen_two)
        Vote.objects.create(report=second, user=self.citizen_one)
        Vote.objects.create(report=second, user=self.citizen_three)
        Vote.objects.create(report=third, user=self.citizen_two)
        self.client.force_login(self.citizen_one)
        resp = self.client.get(reverse("detail", args=[first.pk]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Part of a group of 3 similar reports", body)
        self.assertIn("5 combined upvotes", body)
        self.assertNotIn(second.title, body)
        self.assertNotIn(third.title, body)
        self.assertNotIn(self.citizen_two.username, body)
        self.assertNotIn(self.citizen_three.username, body)
        self.assertNotIn(reverse("detail", args=[second.pk]), body)
        self.assertNotIn(reverse("detail", args=[third.pk]), body)

    def test_public_civic_pulse_shows_only_grouped_count(self):
        cluster, _reports = self._proposal()
        clustering.accept_cluster(cluster.pk, self.admin_up)
        IssueCluster.objects.filter(pk=cluster.pk).update(
            title="Secret cluster title not for public"
        )
        open_unconfirmed = IssueCluster.objects.create(
            title="Hidden unconfirmed cluster title",
            summary="Not confirmed by staff.",
            category="road",
            state="UP",
            status="open",
        )
        cache.clear()
        payload = public.public_dashboard_payload(period="90d")
        self.assertEqual(payload["summary"]["grouped_issues"], 1)
        resp = self.client.get(reverse("public_reports"))
        body = resp.content.decode()
        self.assertIn("Grouped issues", body)
        self.assertIn("1 grouped issue", body)
        self.assertNotIn("Secret cluster title not for public", body)
        self.assertNotIn(open_unconfirmed.title, body)
        with self.settings(AI_FEATURES={"CLUSTERING": False}):
            cache.clear()
            self.assertEqual(
                public.public_dashboard_payload(period="90d")["summary"]["grouped_issues"],
                0,
            )
            off_body = self.client.get(reverse("public_reports")).content.decode()
            self.assertNotIn("Grouped issues", off_body)

    def test_rebuild_clusters_command_backfills_and_respects_flag(self):
        self._report(latitude="26.4515000")
        self._report(latitude="26.4518000", citizen=self.citizen_two)
        self._report(latitude="26.4521000", citizen=self.citizen_three)
        out = StringIO()
        call_command("rebuild_clusters", "--limit", "10", stdout=out)
        self.assertEqual(IssueCluster.objects.count(), 1)
        self.assertEqual(ClusterSuggestion.objects.count(), 3)
        self.assertIn("Processed 3 report(s)", out.getvalue())

        ClusterSuggestion.objects.all().delete()
        IssueCluster.objects.all().delete()
        with self.settings(AI_FEATURES={"CLUSTERING": False}):
            off_out = StringIO()
            call_command("rebuild_clusters", stdout=off_out)
        self.assertEqual(IssueCluster.objects.count(), 0)
        self.assertIn("CLUSTERING is off", off_out.getvalue())

    def test_reject_cluster_and_remove_report_are_audited_and_permission_checked(self):
        cluster, reports = self._proposal()
        self.client.force_login(self.admin_up)
        resp = self.client.post(reverse("reject_cluster", args=[cluster.pk]))
        self.assertEqual(resp.status_code, 302)
        cluster.refresh_from_db()
        self.assertIsNone(cluster.confirmed_by_id)
        self.assertEqual(cluster.suggestions.filter(status="rejected").count(), 3)
        self.assertTrue(
            StatusEvent.objects.filter(
                report=reports[0],
                actor=self.admin_up,
                note__contains=f"Rejected suggestion for issue group #{cluster.pk}",
            ).exists()
        )
        self.assertEqual(Report.objects.filter(cluster__isnull=False).count(), 0)

        # Removing a linked member requires an accepted cluster and permission.
        ClusterSuggestion.objects.all().delete()
        IssueCluster.objects.all().delete()
        Report.objects.all().delete()
        second_cluster, second_reports = self._proposal()
        clustering.accept_cluster(second_cluster.pk, self.admin_up)
        self.client.force_login(self.officer_mh)
        self.assertEqual(
            self.client.post(
                reverse("remove_cluster_report", args=[second_cluster.pk]),
                {"report_id": second_reports[0].pk},
            ).status_code,
            403,
        )
        self.client.force_login(self.admin_up)
        resp = self.client.post(
            reverse("remove_cluster_report", args=[second_cluster.pk]),
            {"report_id": second_reports[0].pk},
        )
        self.assertEqual(resp.status_code, 302)
        second_reports[0].refresh_from_db()
        second_cluster.refresh_from_db()
        self.assertIsNone(second_reports[0].cluster_id)
        self.assertEqual(Report.objects.filter(cluster=second_cluster).count(), 2)
        self.assertEqual(second_cluster.primary_report_id, second_reports[1].pk)
        self.assertTrue(
            StatusEvent.objects.filter(
                report=second_reports[0],
                actor=self.admin_up,
                note__contains=f"Removed from issue group #{second_cluster.pk}",
            ).exists()
        )

    def test_five_seeded_potholes_make_one_group_and_group_action_moves_all(self):
        reports = []
        offsets = ("0.0000000", "0.0003000", "0.0006000", "-0.0002000", "0.0004000")
        for index, offset in enumerate(offsets):
            latitude = f"{float(BASE_LAT) + float(offset):.7f}"
            reports.append(
                self._persist_report(
                    title=f"Deep pothole near school gate on MG Road {index}",
                    latitude=latitude,
                    citizen=(self.citizen_one, self.citizen_two, self.citizen_three)[
                        index % 3
                    ],
                )
            )
        self.assertEqual(IssueCluster.objects.count(), 1)
        cluster = IssueCluster.objects.get()
        self.assertIsNone(cluster.confirmed_by_id)
        self.assertEqual(cluster.suggestions.count(), 5)
        self.assertEqual(cluster.suggestions.filter(status="pending").count(), 5)
        self.assertEqual(Report.objects.filter(cluster__isnull=False).count(), 0)

        self.client.force_login(self.admin_up)
        resp = self.client.post(reverse("accept_cluster", args=[cluster.pk]))
        self.assertEqual(resp.status_code, 302)
        cluster.refresh_from_db()
        self.assertIsNotNone(cluster.confirmed_by_id)
        self.assertEqual(cluster.primary_report_id, reports[0].pk)
        self.assertEqual(Report.objects.filter(cluster=cluster).count(), 5)
        self.assertTrue(
            all(
                Report.objects.get(pk=report.pk).cluster_id == cluster.pk
                for report in reports
            )
        )
        self.assertEqual(Report.objects.filter(cluster=cluster, status="reported").count(), 5)

        resp = self.client.post(
            reverse("apply_cluster_action", args=[cluster.pk]),
            {"status": "progress"},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Report.objects.filter(cluster=cluster, status="progress").count(), 5)
        self.assertIn("Applied to 5 report(s)", resp.content.decode())
        self.assertGreaterEqual(
            StatusEvent.objects.filter(
                report__cluster=cluster,
                note__contains=f"Group action on issue group #{cluster.pk}",
            ).count(),
            5,
        )
        self.assertTrue(cluster.created_at <= timezone.now())
