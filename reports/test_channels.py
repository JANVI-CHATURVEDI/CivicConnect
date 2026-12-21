"""Tests for the Telegram channel: linking, the full report flow and webhook rules."""

import io
import json
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import ChannelLink, ChannelLinkCode, Report

WEBHOOK_SECRET = "hook-secret"


def _jpeg_bytes(size=(64, 64)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 120, 80)).save(buffer, format="JPEG")
    return buffer.getvalue()


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self._payload = payload or {}
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


@override_settings(
    GEMINI_API_KEY="",
    AI_FEATURES={"CHANNELS": True},
    TELEGRAM_BOT_TOKEN="123:test-token",
    TELEGRAM_WEBHOOK_SECRET=WEBHOOK_SECRET,
    SITE_URL="https://civic.example",
)
class TelegramChannelTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.tmp)
        override.enable()
        self.addCleanup(override.disable)

        self.chat_id = 4242
        self.user = User.objects.create_user("tg_user", "tg@example.com", "Pass12345")
        self.jpeg = _jpeg_bytes()

    def tearDown(self):
        cache.clear()

    # ── helpers ───────────────────────────────────────────────────────
    def _post(self, update, secret=WEBHOOK_SECRET):
        return self.client.post(
            reverse("telegram_webhook", args=[WEBHOOK_SECRET]),
            data=json.dumps(update),
            content_type="application/json",
            headers={"X-Telegram-Bot-Api-Secret-Token": secret},
        )

    def _message(self, update_id, **fields):
        message = {
            "message_id": update_id,
            "from": {"id": self.chat_id},
            "chat": {"id": self.chat_id, "type": "private"},
        }
        message.update(fields)
        return {"update_id": update_id, "message": message}

    def _callback(self, update_id, data):
        return {
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "data": data,
                "from": {"id": self.chat_id},
                "message": {"chat": {"id": self.chat_id}},
            },
        }

    # ── webhook security ─────────────────────────────────────────────
    def test_wrong_webhook_secret_gets_403(self):
        response = self._post(self._message(1, text="/help"), secret="wrong-secret")
        self.assertEqual(response.status_code, 403)

    def test_webhook_404_without_configuration(self):
        with override_settings(TELEGRAM_WEBHOOK_SECRET=""):
            response = self._post(self._message(1, text="/help"))
        self.assertEqual(response.status_code, 404)

    def test_duplicate_update_id_is_ignored(self):
        update = self._message(10, text="/help")
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            first = self._post(update)
            sent_after_first = mocked.post.call_count
            second = self._post(update)
            sent_after_second = mocked.post.call_count
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertGreaterEqual(sent_after_first, 1)
        self.assertEqual(sent_after_first, sent_after_second)

    # ── account linking ─────────────────────────────────────────────
    def test_start_with_code_links_account(self):
        code = ChannelLinkCode.objects.create(
            user=self.user,
            code="abc12345",
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/start abc12345"))

        link = ChannelLink.objects.get(channel="telegram", external_id=str(self.chat_id))
        self.assertEqual(link.user, self.user)
        code.refresh_from_db()
        self.assertTrue(code.used)

    def test_expired_code_does_not_link(self):
        ChannelLinkCode.objects.create(
            user=self.user,
            code="expired1",
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/start expired1"))

        self.assertFalse(ChannelLink.objects.exists())

    # ── full report flow ───────────────────────────────────────────
    def test_profile_shows_connect_button_and_post_creates_link_code(self):
        self.client.login(username="tg_user", password="Pass12345")
        page = self.client.get(reverse("profile"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Connect Telegram")
        response = self.client.post(reverse("connect_telegram"))
        self.assertRedirects(response, reverse("profile"))
        code = ChannelLinkCode.objects.get(user=self.user)
        self.assertEqual(len(code.code), 8)
        self.assertFalse(code.used)
        linked = self.client.get(reverse("profile"))
        self.assertContains(linked, "Connect Telegram")

    @override_settings(AI_FEATURES={})
    def test_profile_hides_telegram_when_channels_disabled(self):
        self.client.login(username="tg_user", password="Pass12345")
        page = self.client.get(reverse("profile"))
        self.assertNotContains(page, "Connect Telegram")

    def _link(self):
        ChannelLink.objects.create(
            user=self.user, channel="telegram", external_id=str(self.chat_id)
        )

    def _send_photo(self, update_id, caption="Pothole near the market"):
        return self._post(
            self._message(
                update_id,
                photo=[{"file_id": "photo-1", "file_size": len(self.jpeg)}],
                caption=caption,
            )
        )

    def _send_location(self, update_id):
        return self._post(
            self._message(
                update_id,
                location={"latitude": 12.9716, "longitude": 77.5946},
            )
        )

    def test_full_flow_creates_exactly_one_report_owned_by_linked_user(self):
        self._link()
        with patch("reports.channels.telegram.requests") as mocked, patch(
            "reports.geocode.reverse_geocode",
            return_value=({"success": True, "address": "MG Road, Bengaluru"}, 200),
        ):
            mocked.get.side_effect = lambda url, **kw: (
                FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
                if "getFile" in url
                else FakeResponse(content=self.jpeg)
            )
            mocked.post.return_value = FakeResponse({"ok": True})

            self._post(self._message(1, text="/new"))
            self._send_photo(2)
            self._send_location(3)
            self._post(self._callback(4, "confirm"))

        reports = Report.objects.all()
        self.assertEqual(reports.count(), 1)
        report = reports.get()
        self.assertEqual(report.citizen, self.user)
        self.assertTrue(report.title)
        self.assertIn("Pothole near the market", report.description)
        self.assertEqual(report.address, "MG Road, Bengaluru")
        self.assertEqual(float(report.latitude), 12.9716)
        self.assertTrue(report.image)

    def test_unlinked_user_cannot_create_report(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.get.return_value = FakeResponse(
                {"ok": True, "result": {"file_path": "photos/one.jpg"}}
            )
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/new"))
            self._send_photo(2)
            self._send_location(3)
            self._post(self._callback(4, "confirm"))

        self.assertEqual(Report.objects.count(), 0)

    def test_status_of_someone_elses_report_is_denied(self):
        self._link()
        other = User.objects.create_user("tg_other", "o@example.com", "Pass12345")
        report = Report.objects.create(
            citizen=other,
            title="Someone else's issue",
            description="Not visible to this chat.",
            category="road",
        )
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text=f"/status {report.id}"))

        sent = [call.kwargs.get("json", {}).get("text", "") for call in mocked.post.call_args_list]
        self.assertTrue(any("Report not found" in text for text in sent))

    def test_change_category_then_confirm(self):
        self._link()
        with patch("reports.channels.telegram.requests") as mocked, patch(
            "reports.geocode.reverse_geocode",
            return_value=({"success": True, "address": "MG Road"}, 200),
        ):
            mocked.get.side_effect = lambda url, **kw: (
                FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
                if "getFile" in url
                else FakeResponse(content=self.jpeg)
            )
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/new"))
            self._send_photo(2)
            self._send_location(3)
            self._post(self._callback(4, "change_category"))
            self._post(self._message(5, text="water"))
            self._post(self._callback(6, "confirm"))

        report = Report.objects.get()
        self.assertEqual(report.category, "water")

    def test_skip_location_still_creates_report(self):
        self._link()
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.get.side_effect = lambda url, **kw: (
                FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
                if "getFile" in url
                else FakeResponse(content=self.jpeg)
            )
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/new"))
            self._send_photo(2)
            self._post(self._message(3, text="skip"))
            self._post(self._callback(4, "confirm"))

        report = Report.objects.get()
        self.assertIsNone(report.latitude)
        self.assertEqual(report.address, "")

    def test_daily_limit_blocks_sixth_report(self):
        self._link()
        cache.set(f"ratelimit:report:{self.user.id}", 5, 86400)
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.get.side_effect = lambda url, **kw: (
                FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
                if "getFile" in url
                else FakeResponse(content=self.jpeg)
            )
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/new"))
            self._send_photo(2)
            self._post(self._message(3, text="skip"))
            self._post(self._callback(4, "confirm"))

        self.assertEqual(Report.objects.count(), 0)

    def test_help_and_cancel_commands(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/help"))
            self._post(self._message(2, text="/cancel"))
        sent = [c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list]
        self.assertTrue(any("help" in t.lower() for t in sent))
        self.assertTrue(any("cancelled" in t.lower() for t in sent))

    def test_status_and_myreports_for_own_reports(self):
        self._link()
        report = Report.objects.create(
            citizen=self.user,
            title="My own issue",
            description="Mine.",
            category="road",
        )
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text=f"/status {report.id}"))
            self._post(self._message(2, text="/myreports"))
        sent = " ".join(c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list)
        self.assertIn("My own issue", sent)
        self.assertIn("Reported", sent)

    def test_status_without_link_asks_to_link(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/status 1"))
        sent = " ".join(c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list)
        self.assertIn("link your account", sent)

    def test_webhook_bad_json_returns_400(self):
        response = self.client.post(
            reverse("telegram_webhook", args=[WEBHOOK_SECRET]),
            data="not-json",
            content_type="application/json",
            headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
        )
        self.assertEqual(response.status_code, 400)
