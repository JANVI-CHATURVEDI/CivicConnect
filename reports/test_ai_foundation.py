import base64
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from PIL import Image

from .ai import gateway
from .ai.flags import FEATURE_NAMES, feature_enabled
from .ai.gateway import AIUnavailable, SchemaError, call_gemini, validate_schema
from .ai.privacy import scrub_text
from .models import AIJob, Profile, Report
from .ratelimit import exceeded
from .tasks import enqueue

SCHEMA = {
    "type": "object",
    "required": ["ok", "score"],
    "properties": {
        "ok": {"type": "boolean"},
        "score": {"type": "number", "minimum": 0, "maximum": 1},
    },
}


def _response(payload):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status = lambda: None
    response.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
    return response


def _image_bytes(width=2000, height=1200, fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (40, 120, 200)).save(buffer, format=fmt)
    return buffer.getvalue()


class GatewayTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.requests.post")
    def test_success_validates_schema_and_uses_header_key(self, mock_post):
        mock_post.return_value = _response({"ok": True, "score": 0.5})
        result = call_gemini("SENSITIVE PROMPT", schema=SCHEMA, feature="foundation")
        self.assertEqual(result, {"ok": True, "score": 0.5})
        kwargs = mock_post.call_args.kwargs
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "test-key")
        self.assertNotIn("test-key", kwargs["url"])
        self.assertIn("SENSITIVE PROMPT", kwargs["json"]["contents"][0]["parts"][0]["text"])

    @override_settings(GEMINI_API_KEY="", GEMINI_MAX_ATTEMPTS=1)
    def test_missing_key_is_no_key(self):
        with self.assertRaises(AIUnavailable) as caught:
            call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(caught.exception.reason, "no_key")

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.time.sleep")
    @patch("reports.ai.gateway.requests.post")
    def test_timeout_raises_timeout(self, mock_post, _sleep):
        mock_post.side_effect = requests.Timeout()
        with self.assertRaises(AIUnavailable) as caught:
            call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(caught.exception.reason, "timeout")

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.time.sleep")
    @patch("reports.ai.gateway.requests.post")
    def test_bad_json_raises_bad_json(self, mock_post, _sleep):
        response = MagicMock()
        response.status_code = 200
        response.raise_for_status = lambda: None
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        mock_post.return_value = response
        with self.assertRaises(AIUnavailable) as caught:
            call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(caught.exception.reason, "bad_json")

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.requests.post")
    def test_image_is_downscaled_and_reencoded(self, mock_post):
        mock_post.return_value = _response({"ok": True, "score": 0.2})
        call_gemini(
            "photo",
            schema=SCHEMA,
            feature="foundation",
            image_bytes_list=[_image_bytes()],
        )
        parts = mock_post.call_args.kwargs["json"]["contents"][0]["parts"]
        self.assertEqual(len(parts), 2)
        inline = parts[1]["inline_data"]
        self.assertEqual(inline["mime_type"], "image/jpeg")
        sent = Image.open(io.BytesIO(base64.b64decode(inline["data"])))
        self.assertEqual(sent.format, "JPEG")
        self.assertLessEqual(max(sent.size), gateway.MAX_IMAGE_SIDE)

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.time.sleep")
    @patch("reports.ai.gateway.requests.post")
    def test_circuit_opens_after_five_failures_and_closes(self, mock_post, _sleep):
        mock_post.side_effect = requests.Timeout()
        for _ in range(5):
            with self.assertRaises(AIUnavailable):
                call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(mock_post.call_count, 5)

        with self.assertRaises(AIUnavailable) as caught:
            call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(caught.exception.reason, "circuit_open")
        self.assertEqual(mock_post.call_count, 5)

        cache.set(gateway.OPEN_KEY, time.time() - 1, timeout=60)
        mock_post.side_effect = None
        mock_post.return_value = _response({"ok": True, "score": 0.1})
        result = call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(result["ok"], True)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MAX_ATTEMPTS=1,
        AI_DAILY_CALL_LIMIT=500,
    )
    @patch("reports.ai.gateway.requests.post")
    def test_daily_cap_blocks_the_501st_call(self, mock_post):
        mock_post.return_value = _response({"ok": True, "score": 0.1})
        with patch("reports.ai.gateway.log"):
            for _ in range(500):
                call_gemini("hello", schema=SCHEMA, feature="foundation")
            with self.assertRaises(AIUnavailable) as caught:
                call_gemini("hello", schema=SCHEMA, feature="foundation")
        self.assertEqual(caught.exception.reason, "budget")

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MAX_ATTEMPTS=1)
    @patch("reports.ai.gateway.requests.post")
    def test_logs_never_include_prompt_or_key(self, mock_post):
        mock_post.return_value = _response({"ok": True, "score": 0.1})
        with self.assertLogs("reports.ai.gateway", level="INFO") as captured:
            call_gemini("SECRET PROMPT 9876543210", schema=SCHEMA, feature="foundation")
        output = "\n".join(captured.output)
        self.assertIn("foundation", output)
        self.assertNotIn("SECRET PROMPT", output)
        self.assertNotIn("test-key", output)


class SchemaValidatorTests(TestCase):
    def test_accepts_valid_payload(self):
        self.assertEqual(validate_schema({"ok": True, "score": 1}, SCHEMA)["score"], 1)

    def test_rejects_out_of_range_number(self):
        with self.assertRaises(SchemaError):
            validate_schema({"ok": True, "score": 1.5}, SCHEMA)
        with self.assertRaises(SchemaError):
            validate_schema({"ok": True, "score": -1}, SCHEMA)

    def test_rejects_unknown_enum_and_wrong_type(self):
        schema = {
            "type": "object",
            "required": ["kind"],
            "properties": {"kind": {"type": "string", "enum": ["road", "water"]}},
        }
        with self.assertRaises(SchemaError):
            validate_schema({"kind": "light"}, schema)
        with self.assertRaises(SchemaError):
            validate_schema({"kind": 1}, schema)

    def test_rejects_overlong_string_and_missing_required(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string", "maxLength": 5}},
        }
        with self.assertRaises(SchemaError):
            validate_schema({"title": "too long"}, schema)
        with self.assertRaises(SchemaError):
            validate_schema({}, schema)

    def test_rejects_too_many_array_items(self):
        schema = {
            "type": "array",
            "maxItems": 2,
            "items": {"type": "string"},
        }
        with self.assertRaises(SchemaError):
            validate_schema(["a", "b", "c"], schema)

    def test_rejects_unknown_properties_when_schema_forbids_them(self):
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["city"],
            "properties": {"city": {"type": "string"}},
        }
        self.assertEqual(validate_schema({"city": "Kanpur"}, schema)["city"], "Kanpur")
        with self.assertRaises(SchemaError):
            validate_schema({"city": "Kanpur", "latitude": 26.4}, schema)


class ScrubberTests(TestCase):
    def test_masks_phone_email_and_aadhaar(self):
        text = (
            "Call +91 98765 43210 or 9876543210 or 09876543210; "
            "email me at help@example.com; id 1234 5678 9012 and 123456789012."
        )
        cleaned = scrub_text(text)
        self.assertNotIn("98765", cleaned)
        self.assertNotIn("help@example.com", cleaned)
        self.assertNotIn("1234 5678", cleaned)
        self.assertIn("[phone]", cleaned)
        self.assertIn("[email]", cleaned)
        self.assertIn("[id]", cleaned)

    def test_leaves_ordinary_text_alone(self):
        text = "Pothole outside house 42 on MG Road, near the school."
        self.assertEqual(scrub_text(text), text)


class FeatureFlagTests(TestCase):
    @override_settings(AI_FEATURES={})
    def test_defaults_are_off(self):
        for name in FEATURE_NAMES:
            self.assertFalse(feature_enabled(name))

    @override_settings(AI_FEATURES={"RESOLUTION_VERIFY": True})
    def test_override_enables_one_feature_only(self):
        self.assertTrue(feature_enabled("RESOLUTION_VERIFY"))
        self.assertTrue(feature_enabled("resolution_verify"))
        self.assertFalse(feature_enabled("COPILOT"))


class TaskDispatchTests(TestCase):
    def test_enqueue_runs_inline_in_tests(self):
        seen = []

        def work(value):
            seen.append(value)
            return value * 2

        self.assertEqual(enqueue(work, 3), 6)
        self.assertEqual(seen, [3])


class RateLimitAtomicTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_counter_increments_atomically_across_threads(self):
        def call(_):
            return exceeded("foundation-atomic", "3/m")

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(call, range(10)))
        self.assertEqual(results.count(False), 3)
        self.assertEqual(results.count(True), 7)
        self.assertEqual(cache.get("ratelimit:foundation-atomic"), 10)


class AIJobEndpointTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("job_owner", "jo@e.com", "Pass12345")
        self.other = User.objects.create_user("job_other", "jx@e.com", "Pass12345")
        self.admin_up = User.objects.create_user("job_admin_up", "jau@e.com", "Pass12345")
        Profile.objects.update_or_create(user=self.admin_up, defaults={"role": "admin", "state": "UP"})
        self.admin_mh = User.objects.create_user("job_admin_mh", "jam@e.com", "Pass12345")
        Profile.objects.update_or_create(user=self.admin_mh, defaults={"role": "admin", "state": "MH"})
        self.superadmin = User.objects.create_user("job_super", "js@e.com", "Pass12345", is_superuser=True)
        self.report = Report.objects.create(
            citizen=self.owner,
            title="Job endpoint pothole",
            description="A pothole beside the job endpoint",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )
        self.job = AIJob.objects.create(
            user=self.owner,
            feature="triage",
            report=self.report,
            status="done",
            result={"category": "road"},
        )

    def test_owner_and_scoped_staff_can_read(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 200)
        self.client.force_login(self.admin_up)
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 200)
        self.client.force_login(self.superadmin)
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 200)

    def test_other_users_are_denied(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 403)
        self.client.force_login(self.admin_mh)
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(f"/api/ai-jobs/{self.job.id}/").status_code, 302)
