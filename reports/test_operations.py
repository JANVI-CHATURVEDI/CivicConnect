"""Tests for operational helpers: geocoding, background dispatch and Telegram commands."""

from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from . import geocode, tasks
from .models import Profile, Report


class ReverseGeocodeTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @patch("reports.geocode.requests.get")
    def test_nominatim_success_is_cached(self, get_mock):
        response = Mock()
        response.json.return_value = {
            "address": {
                "house_number": "12",
                "road": "MG Road",
                "suburb": "Sector 1",
                "city": "Lucknow",
                "state": "Uttar Pradesh",
            }
        }
        get_mock.return_value = response
        payload, status = geocode.reverse_geocode(26.8467, 80.9462)
        self.assertEqual(status, 200)
        self.assertTrue(payload["success"])
        self.assertIn("12 MG Road", payload["address"])
        self.assertEqual(payload["state"], "UP")
        self.assertEqual(get_mock.call_count, 1)

        cached_payload, cached_status = geocode.reverse_geocode(26.8467, 80.9462)
        self.assertEqual(cached_status, 200)
        self.assertEqual(cached_payload["address"], payload["address"])
        self.assertEqual(get_mock.call_count, 1)

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="")
    def test_failed_lookup_without_fallback_returns_503(self, get_mock):
        get_mock.side_effect = geocode.requests.RequestException("offline")
        payload, status = geocode.reverse_geocode(26.8467, 80.9462)
        self.assertEqual(status, 503)
        self.assertFalse(payload["success"])
        self.assertIn("Address lookup is unavailable", payload["error"])

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="geo-key")
    def test_failed_nominatim_falls_back_to_geoapify(self, get_mock):
        first = Mock()
        first.raise_for_status.side_effect = geocode.requests.RequestException("offline")
        second = Mock()
        second.json.return_value = {
            "features": [
                {
                    "properties": {
                        "formatted": "12 MG Road, Lucknow",
                        "state": "Uttar Pradesh",
                    }
                }
            ]
        }
        get_mock.side_effect = [first, second]
        payload, status = geocode.reverse_geocode(26.8467, 80.9462)
        self.assertEqual(status, 200)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["address"], "12 MG Road, Lucknow")
        self.assertEqual(payload["state"], "UP")
        self.assertEqual(get_mock.call_count, 2)

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="geo-key")
    def test_geoapify_without_features_returns_404(self, get_mock):
        first = Mock()
        first.raise_for_status.side_effect = geocode.requests.RequestException("offline")
        second = Mock()
        second.json.return_value = {"features": []}
        get_mock.side_effect = [first, second]
        payload, status = geocode.reverse_geocode(26.8467, 80.9462)
        self.assertEqual(status, 404)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["error"], "Address not found.")


class ForwardGeocodeTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @patch("reports.geocode.requests.get")
    def test_nominatim_search_success_is_cached(self, get_mock):
        response = Mock()
        response.json.return_value = [
            {
                "lat": "26.8467",
                "lon": "80.9462",
                "display_name": "MG Road, Lucknow, Uttar Pradesh, India",
                "address": {"state": "Uttar Pradesh"},
            }
        ]
        get_mock.return_value = response
        payload, status = geocode.geocode_address("MG Road Lucknow")
        self.assertEqual(status, 200)
        self.assertTrue(payload["success"])
        self.assertAlmostEqual(payload["latitude"], 26.8467)
        self.assertAlmostEqual(payload["longitude"], 80.9462)
        self.assertEqual(payload["state"], "UP")
        self.assertIn("MG Road", payload["address"])
        self.assertEqual(get_mock.call_count, 1)

        cached_payload, cached_status = geocode.geocode_address("MG Road Lucknow")
        self.assertEqual(cached_status, 200)
        self.assertEqual(cached_payload["address"], payload["address"])
        self.assertEqual(get_mock.call_count, 1)

    @patch("reports.geocode.requests.get")
    def test_unknown_address_returns_404(self, get_mock):
        response = Mock()
        response.json.return_value = []
        get_mock.return_value = response
        payload, status = geocode.geocode_address("nowhere at all")
        self.assertEqual(status, 404)
        self.assertFalse(payload["success"])
        self.assertIn("Address not found", payload["error"])

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="")
    def test_lookup_failure_without_fallback_returns_503(self, get_mock):
        get_mock.side_effect = geocode.requests.RequestException("offline")
        payload, status = geocode.geocode_address("MG Road")
        self.assertEqual(status, 503)
        self.assertFalse(payload["success"])
        self.assertIn("Address lookup is unavailable", payload["error"])

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="geo-key")
    def test_failed_nominatim_falls_back_to_geoapify(self, get_mock):
        first = Mock()
        first.raise_for_status.side_effect = geocode.requests.RequestException("offline")
        second = Mock()
        second.json.return_value = {
            "results": [
                {
                    "lat": 26.8467,
                    "lon": 80.9462,
                    "formatted": "MG Road, Lucknow",
                    "state": "Uttar Pradesh",
                }
            ]
        }
        get_mock.side_effect = [first, second]
        payload, status = geocode.geocode_address("MG Road Lucknow")
        self.assertEqual(status, 200)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["address"], "MG Road, Lucknow")
        self.assertEqual(payload["state"], "UP")
        self.assertEqual(get_mock.call_count, 2)


class BackgroundTaskTests(TestCase):
    def test_inline_enqueue_runs_work_and_contains_failures(self):
        self.assertEqual(tasks.enqueue(lambda value: value * 2, 4), 8)

        def broken():
            raise RuntimeError("boom")

        with patch("reports.tasks.log.exception"):
            self.assertIsNone(tasks.enqueue(broken))

    @patch("reports.tasks.time.sleep")
    def test_with_retries_retries_then_succeeds(self, sleep_mock):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("temporary")
            return "ok"

        with patch("reports.tasks.log.warning"):
            self.assertEqual(tasks._with_retries(flaky, (), {}), "ok")
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep_mock.call_count, 2)

    @patch("reports.tasks.time.sleep")
    def test_with_retries_surfaces_permanent_failure(self, _sleep_mock):
        with (
            patch("reports.tasks.log.warning"),
            patch("reports.tasks.log.exception"),
            self.assertRaises(RuntimeError),
        ):
            tasks._with_retries(lambda: (_ for _ in ()).throw(RuntimeError("permanent")), (), {})

    @override_settings(
        BACKGROUND_TASKS=True,
        REDIS_URL="redis://localhost:6379/1",
        RUNNING_TESTS=False,
    )
    def test_enqueue_queues_after_commit_when_worker_configured(self):
        queue = Mock()
        with (
            patch("reports.tasks._running_tests", return_value=False),
            patch("django_rq.get_queue", return_value=queue),
            self.captureOnCommitCallbacks(execute=True),
        ):
            tasks.enqueue(lambda value: value, 3, queue="ai")
        queue.enqueue.assert_called_once()
        queued = queue.enqueue.call_args.args
        self.assertIs(queued[0], tasks._with_retries)
        self.assertEqual(queued[2], (3,))
        self.assertEqual(queued[3], {})


class EscalateStaleReportsCommandTests(TestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("stale_cit", "sc@e.com", "Pass12345")
        self.admin = User.objects.create_user("stale_admin", "sa@e.com", "Pass12345")
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.superadmin = User.objects.create_user("stale_super", "ss@e.com", "Pass12345")
        Profile.objects.update_or_create(user=self.superadmin, defaults={"role": "superadmin"})

    def _stale_report(self):
        report = Report.objects.create(
            citizen=self.citizen,
            title="Stale high priority pothole",
            description="A high priority report left unacknowledged for the digest.",
            category="road",
            state="UP",
            priority="high",
        )
        Report.objects.filter(pk=report.pk).update(
            created_at=timezone.now() - timedelta(hours=50),
            status="reported",
        )
        return report

    @patch("reports.management.commands.escalate_stale_reports.send_mail")
    def test_no_targets_sends_nothing(self, mail_mock):
        out = StringIO()
        call_command("escalate_stale_reports", stdout=out)
        self.assertIn("No escalations to send.", out.getvalue())
        mail_mock.assert_not_called()

    @patch("reports.management.commands.escalate_stale_reports.send_mail")
    def test_sends_digest_to_state_admin_and_superadmin(self, mail_mock):
        report = self._stale_report()
        out = StringIO()
        call_command("escalate_stale_reports", stdout=out)
        self.assertIn("Sent digest for 'UP'", out.getvalue())
        mail_mock.assert_called_once()
        kwargs = mail_mock.call_args.kwargs
        self.assertEqual(
            set(kwargs["recipient_list"]),
            {"sa@e.com", "ss@e.com"},
        )
        self.assertIn(f"#{report.id} Stale high priority pothole", kwargs["message"])
        self.assertTrue(kwargs["fail_silently"])


class TelegramCommandTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN="")
    def test_commands_require_bot_token(self):
        out = StringIO()
        err = StringIO()
        call_command("delete_telegram_webhook", stdout=out, stderr=err)
        self.assertIn("TELEGRAM_BOT_TOKEN is not configured", err.getvalue())
        err = StringIO()
        call_command(
            "set_telegram_webhook",
            "https://example.com/channels/telegram/webhook/abc123/",
            "hook-secret",
            stdout=out,
            stderr=err,
        )
        self.assertIn("TELEGRAM_BOT_TOKEN is not configured", err.getvalue())

    @override_settings(TELEGRAM_BOT_TOKEN="test-token")
    @patch("requests.post")
    def test_set_webhook_success_updates_memory_settings(self, post_mock):
        post_mock.return_value.json.return_value = {"ok": True}
        out = StringIO()
        call_command(
            "set_telegram_webhook",
            "https://example.com/channels/telegram/webhook/abc123/",
            "hook-secret",
            stdout=out,
            stderr=StringIO(),
        )
        self.assertIn("Telegram webhook set successfully", out.getvalue())
        self.assertNotIn("hook-secret", out.getvalue())
        self.assertNotIn("abc123", out.getvalue())
        self.assertEqual(post_mock.call_args.args[0], "https://api.telegram.org/bottest-token/setWebhook")
        self.assertEqual(post_mock.call_args.kwargs["timeout"], 10)
        self.assertEqual(
            post_mock.call_args.kwargs["json"],
            {
                "url": "https://example.com/channels/telegram/webhook/abc123/",
                "secret_token": "hook-secret",
            },
        )

    @override_settings(TELEGRAM_BOT_TOKEN="test-token")
    @patch("requests.post")
    def test_delete_webhook_success_and_failure_are_reported(self, post_mock):
        post_mock.return_value.json.return_value = {"ok": True}
        out = StringIO()
        call_command("delete_telegram_webhook", stdout=out, stderr=StringIO())
        self.assertIn("Telegram webhook deleted successfully", out.getvalue())
        self.assertEqual(post_mock.call_args.args[0], "https://api.telegram.org/bottest-token/deleteWebhook")

        post_mock.return_value.json.return_value = {"ok": False, "description": "nope"}
        err = StringIO()
        call_command("delete_telegram_webhook", stdout=StringIO(), stderr=err)
        self.assertIn("Failed to delete webhook", err.getvalue())

        post_mock.side_effect = RuntimeError("network")
        err = StringIO()
        call_command("delete_telegram_webhook", stdout=StringIO(), stderr=err)
        self.assertIn("Error deleting webhook: network", err.getvalue())

    @override_settings(TELEGRAM_BOT_TOKEN="")
    def test_set_commands_requires_bot_token(self):
        err = StringIO()
        call_command("set_telegram_commands", stdout=StringIO(), stderr=err)
        self.assertIn("TELEGRAM_BOT_TOKEN is not configured", err.getvalue())

    @override_settings(TELEGRAM_BOT_TOKEN="test-token")
    @patch("reports.channels.telegram.requests.post")
    def test_set_commands_registers_menu(self, post_mock):
        post_mock.return_value.json.return_value = {"ok": True}
        out = StringIO()
        call_command("set_telegram_commands", stdout=out, stderr=StringIO())
        self.assertIn("Telegram commands set successfully", out.getvalue())
        self.assertEqual(
            post_mock.call_args.args[0],
            "https://api.telegram.org/bottest-token/setMyCommands",
        )
        payload = post_mock.call_args.kwargs["json"]
        self.assertEqual(
            [item["command"] for item in payload["commands"]],
            ["start", "new", "status", "myreports", "help", "cancel"],
        )

    @override_settings(TELEGRAM_BOT_TOKEN="test-token")
    @patch("reports.channels.telegram.requests.post")
    def test_set_commands_reports_failure(self, post_mock):
        post_mock.side_effect = RuntimeError("network")
        err = StringIO()
        call_command("set_telegram_commands", stdout=StringIO(), stderr=err)
        self.assertIn("Failed to set Telegram commands", err.getvalue())
