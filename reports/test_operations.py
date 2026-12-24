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


class AddressQuerySearchTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @staticmethod
    def _response(payload):
        response = Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = payload
        return response

    @staticmethod
    def _nominatim_item(lat=26.85, lon=80.95, name="MG Road, Lucknow", state="Uttar Pradesh"):
        return {
            "lat": str(lat),
            "lon": str(lon),
            "display_name": f"{name}, India",
            "address": {"state": state, "country_code": "in"},
        }

    @classmethod
    def _geoapify_item(cls, lat=26.85, lon=80.95, name="MG Road, Lucknow", state="Uttar Pradesh"):
        return {
            "lat": lat,
            "lon": lon,
            "formatted": f"{name}, India",
            "state": state,
            "country_code": "in",
        }

    @patch("reports.geocode.requests.get")
    @override_settings(GEOCODER_CONTACT_EMAIL="ops@civicconnect.in")
    def test_geoapify_is_tried_first_then_nominatim_fallback(self, get_mock):
        empty_geoapify = self._response({"results": []})
        nominatim = self._response([self._nominatim_item()])
        get_mock.side_effect = [empty_geoapify, nominatim]
        with override_settings(GEOAPIFY_API_KEY="geo-key"):
            results = geocode.search_address_queries(["first query", "second query"], state="UP", limit=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["address"], "MG Road, Lucknow, India")
        self.assertEqual(results[0]["state"], "UP")
        self.assertEqual(get_mock.call_count, 2)
        geo_call, nominatim_call = get_mock.call_args_list
        self.assertTrue(geo_call.args[0].startswith("https://api.geoapify.com/v1/geocode/search"))
        self.assertEqual(geo_call.kwargs["params"]["text"], "first query")
        self.assertTrue(nominatim_call.args[0].startswith("https://nominatim.openstreetmap.org/search"))
        self.assertEqual(nominatim_call.kwargs["params"]["q"], "first query")
        for call in get_mock.call_args_list:
            self.assertEqual(
                call.kwargs["headers"]["User-Agent"],
                "CivicConnect/1.0 (ops@civicconnect.in)",
            )

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="")
    def test_query_results_merge_dedupe_and_cache(self, get_mock):
        first_query = self._response(
            [
                self._nominatim_item(26.85, 80.95, "MG Road, Lucknow"),
                self._nominatim_item(26.86, 80.96, "Hazratganj, Lucknow"),
            ]
        )
        second_query = self._response(
            [
                self._nominatim_item(26.85, 80.95, "MG Road, Lucknow"),
                self._nominatim_item(26.87, 80.97, "Aminabad, Lucknow"),
            ]
        )
        get_mock.side_effect = [first_query, second_query]
        results = geocode.search_address_queries(["query one", "query two"], state="UP", limit=3)
        self.assertEqual(
            [item["address"] for item in results],
            [
                "MG Road, Lucknow, India",
                "Hazratganj, Lucknow, India",
                "Aminabad, Lucknow, India",
            ],
        )
        self.assertEqual(get_mock.call_count, 2)

        cached = geocode.search_address_queries(["query one", "query two"], state="UP", limit=3)
        self.assertEqual(cached, results)
        self.assertEqual(get_mock.call_count, 2)

    @patch("reports.geocode.requests.get")
    def test_filters_out_of_india_wrong_state_and_duplicates(self, get_mock):
        payload = {
            "results": [
                {
                    "lat": 25.2048,
                    "lon": 55.2708,
                    "formatted": "Dubai, United Arab Emirates",
                    "state": "Dubai",
                    "country_code": "ae",
                },
                {
                    "lat": 31.5497,
                    "lon": 74.3436,
                    "formatted": "Lahore, Punjab, Pakistan",
                    "state": "Punjab",
                },
                self._geoapify_item(12.9716, 77.5946, "MG Road, Bengaluru", state="Karnataka"),
                self._geoapify_item(26.85, 80.95, "MG Road, Lucknow", state="Uttar Pradesh"),
                self._geoapify_item(26.86, 80.96, "Hazratganj, Lucknow", state="Uttar Pradesh"),
            ]
        }
        get_mock.return_value = self._response(payload)
        with override_settings(GEOAPIFY_API_KEY="geo-key"):
            results = geocode.search_address_queries(["MG Road Lucknow"], state="UP", limit=3)
        self.assertEqual(
            [item["address"] for item in results],
            ["MG Road, Lucknow, India", "Hazratganj, Lucknow, India"],
        )
        self.assertTrue(all(item["state"] == "UP" for item in results))

        get_mock.reset_mock()
        cache.clear()
        get_mock.return_value = self._response(payload)
        with override_settings(GEOAPIFY_API_KEY="geo-key"):
            without_state = geocode.search_address_queries(["MG Road Lucknow"], limit=3)
        addresses = [item["address"] for item in without_state]
        self.assertNotIn("Dubai, United Arab Emirates, India", addresses)
        self.assertNotIn("Lahore, Punjab, Pakistan, India", addresses)
        self.assertTrue(any("Bengaluru" in address for address in addresses))

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="geo-key")
    def test_rate_limit_403_429_starts_ten_minute_cooldown(self, get_mock):
        limited = Mock()
        limited.status_code = 429
        limited.raise_for_status.return_value = None
        empty = self._response([])
        found = self._response([self._nominatim_item(26.85, 80.95, "MG Road, Lucknow")])
        get_mock.side_effect = [limited, empty, found]

        first = geocode.search_address_queries(["query one"], state="UP", limit=3)
        self.assertEqual(first, [])
        self.assertEqual(get_mock.call_count, 2)
        self.assertTrue(cache.get("geo:cooldown:geoapify"))

        second = geocode.search_address_queries(["query two"], state="UP", limit=3)
        self.assertEqual(len(second), 1)
        self.assertEqual(get_mock.call_count, 3)
        self.assertTrue(
            get_mock.call_args_list[-1].args[0].startswith("https://nominatim.openstreetmap.org/")
        )

    @patch("reports.geocode.requests.get")
    @override_settings(GEOAPIFY_API_KEY="")
    def test_nominatim_403_cools_down_without_further_calls(self, get_mock):
        limited = Mock()
        limited.status_code = 403
        limited.raise_for_status.return_value = None
        get_mock.return_value = limited
        self.assertEqual(geocode.search_address_queries(["query one"], state="UP"), [])
        self.assertEqual(get_mock.call_count, 1)
        self.assertTrue(cache.get("geo:cooldown:nominatim"))
        self.assertEqual(geocode.search_address_queries(["query two"], state="UP"), [])
        self.assertEqual(get_mock.call_count, 1)

    @override_settings(GEOCODER_CONTACT_EMAIL="ops@civicconnect.in")
    def test_user_agent_uses_configured_contact_email(self):
        self.assertEqual(geocode.geocoder_user_agent(), "CivicConnect/1.0 (ops@civicconnect.in)")
        self.assertEqual(
            geocode.nominatim_headers()["User-Agent"],
            "CivicConnect/1.0 (ops@civicconnect.in)",
        )

    @override_settings(GEOCODER_CONTACT_EMAIL="")
    def test_user_agent_falls_back_when_email_missing_in_debug(self):
        self.assertEqual(
            geocode.geocoder_user_agent(),
            "CivicConnect/1.0 (noreply@civicconnect.local)",
        )

    @patch("reports.geocode.requests.get")
    @override_settings(GEOCODER_CONTACT_EMAIL="ops@civicconnect.in")
    def test_expand_maps_link_follows_short_redirect(self, get_mock):
        response = Mock()
        response.url = "https://www.google.com/maps/@26.8467,80.9462,15z"
        get_mock.return_value = response
        expanded = geocode.expand_maps_link("https://maps.app.goo.gl/abc123")
        self.assertEqual(expanded, response.url)
        get_mock.assert_called_once()
        self.assertEqual(get_mock.call_args.args[0], "https://maps.app.goo.gl/abc123")
        self.assertTrue(get_mock.call_args.kwargs["allow_redirects"])
        self.assertEqual(
            get_mock.call_args.kwargs["headers"]["User-Agent"],
            "CivicConnect/1.0 (ops@civicconnect.in)",
        )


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
            latitude=26.85,
            longitude=80.95,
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
