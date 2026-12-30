"""Tests for the Telegram channel: linking, the full report flow and webhook rules."""

import ast
import base64
import io
import json
import re
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from .channels import core, messages, telegram, webhook
from .channels.base import (
    ChannelAdapter,
    ChannelDownloadPhotoInput,
    ChannelSendButtonsInput,
    ChannelSendTextInput,
)
from .channels.telegram import TelegramAdapter
from .models import ChannelLink, ChannelLinkCode, ChannelSession, Report

WEBHOOK_SECRET = "hook-secret"


def _jpeg_bytes(size=(64, 64), gps=None):
    buffer = io.BytesIO()
    image = Image.new("RGB", size, (200, 120, 80))
    if gps:
        lat, lng = gps
        lat_abs, lng_abs = abs(lat), abs(lng)
        lat_deg, lng_deg = int(lat_abs), int(lng_abs)
        lat_min = int((lat_abs - lat_deg) * 60)
        lng_min = int((lng_abs - lng_deg) * 60)
        lat_sec = (lat_abs - lat_deg - lat_min / 60) * 3600
        lng_sec = (lng_abs - lng_deg - lng_min / 60) * 3600
        exif = Image.Exif()
        exif[34853] = {
            1: "N" if lat >= 0 else "S",
            2: (
                IFDRational(lat_deg),
                IFDRational(lat_min),
                IFDRational(round(lat_sec, 4)),
            ),
            3: "E" if lng >= 0 else "W",
            4: (
                IFDRational(lng_deg),
                IFDRational(lng_min),
                IFDRational(round(lng_sec, 4)),
            ),
        }
        image.save(buffer, format="JPEG", exif=exif)
    else:
        image.save(buffer, format="JPEG")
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
    GEOAPIFY_API_KEY="",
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
                "message": {"message_id": update_id, "chat": {"id": self.chat_id}},
            },
        }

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

    def test_duplicate_update_id_atomic_add_skips_processing(self):
        with (
            patch("reports.channels.webhook.cache.add", return_value=False),
            patch("reports.channels.webhook.process_webhook_update") as process,
        ):
            response = self._post(self._message(11, text="/help"))
        self.assertEqual(response.status_code, 200)
        process.assert_not_called()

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
        ChannelLink.objects.create(user=self.user, channel="telegram", external_id=str(self.chat_id))

    def _matched_draft(self, **overrides):
        payload = {
            "draft": {
                "title": "Pothole near the market",
                "description": "Pothole near the market.",
                "category": "road",
                "hazards": [],
                "department": "public_works",
                "language": "en",
                "confidence": 0.85,
            },
            "image_check": "match",
            "retry": False,
            "failed_index": None,
            "photo_results": ["match"],
            "message": "",
        }
        payload.update(overrides)
        return payload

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
        with (
            patch("reports.channels.telegram.requests") as mocked,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "MG Road, Bengaluru", "state": "KA"}, 200),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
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
        self.assertEqual(report.state, "KA")
        self.assertEqual(float(report.latitude), 12.9716)
        self.assertTrue(report.image)

    def test_unlinked_user_cannot_create_report(self):
        with (
            patch("reports.channels.telegram.requests") as mocked,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "MG Road", "state": "KA"}, 200),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            mocked.get.return_value = FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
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
            latitude=26.85,
            longitude=80.95,
        )
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text=f"/status {report.id}"))

        sent = [call.kwargs.get("json", {}).get("text", "") for call in mocked.post.call_args_list]
        self.assertTrue(any("couldn't find that report" in text for text in sent))

    def test_change_category_then_confirm(self):
        self._link()
        with (
            patch("reports.channels.telegram.requests") as mocked,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "MG Road", "state": "KA"}, 200),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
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

    def test_skip_location_is_rejected_and_keeps_draft_and_photo(self):
        self._link()
        session = self._session(
            state="awaiting_location",
            draft={
                "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
                "description": "Pothole",
            },
            external_id=str(self.chat_id),
        )
        replies = core._handle_awaiting_location(session, "skip", None)
        session.refresh_from_db()
        self.assertEqual(Report.objects.count(), 0)
        self.assertEqual(session.state, "awaiting_location")
        self.assertIn("photo_b64", session.draft)
        self.assertNotIn("latitude", session.draft)
        self.assertTrue(any("location is needed" in reply.lower() for reply in replies))

        replies = core._handle_confirm(session)
        session.refresh_from_db()
        self.assertEqual(Report.objects.count(), 0)
        self.assertEqual(session.state, "awaiting_location")
        self.assertIn("photo_b64", session.draft)
        self.assertTrue(any("location" in reply.lower() for reply in replies))

    def test_daily_limit_blocks_sixth_report(self):
        self._link()
        cache.set(f"ratelimit:report:{self.user.id}", 5, 86400)
        with (
            patch("reports.channels.telegram.requests") as mocked,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "MG Road", "state": "KA"}, 200),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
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
            latitude=26.85,
            longitude=80.95,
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

    def test_webhook_404_when_channels_disabled_or_token_missing(self):
        with override_settings(AI_FEATURES={}):
            self.assertEqual(self._post(self._message(1, text="/help")).status_code, 404)
        with override_settings(TELEGRAM_BOT_TOKEN=""):
            self.assertEqual(self._post(self._message(2, text="/help")).status_code, 404)

    def _session(self, state="awaiting_location", draft=None, external_id="9001"):
        return ChannelSession.objects.create(
            channel="telegram",
            external_id=external_id,
            state=state,
            draft=draft or {},
        )

    def _geo_http(self, address="MG Road, Bengaluru"):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "address": {"road": "MG Road", "city": "Bengaluru", "state": "Karnataka"}
        }
        return response

    def test_handle_awaiting_location_pin_geocodes_via_http_only(self):
        session = self._session(draft={"description": "Pothole"})
        with patch("reports.geocode.requests.get", return_value=self._geo_http()) as http_get:
            replies = core._handle_awaiting_location(session, None, {"lat": 12.9716, "lng": 77.5946})
        self.assertEqual(http_get.call_count, 1)
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["latitude"], 12.9716)
        self.assertEqual(session.draft["longitude"], 77.5946)
        self.assertEqual(session.draft["location_text"], "MG Road, Bengaluru")
        self.assertEqual(session.draft["state"], "KA")
        self.assertTrue(any("Problem:" in reply for reply in replies))

    def test_handle_awaiting_location_geocode_failure_uses_placeholder(self):
        session = self._session()
        with patch("reports.geocode.requests.get", side_effect=requests.RequestException("down")):
            replies = core._handle_awaiting_location(session, None, {"lat": 12.9716, "lng": 77.5946})
        session.refresh_from_db()
        self.assertEqual(session.draft["location_text"], "Location provided")
        self.assertEqual(session.state, "summary")
        self.assertTrue(replies)

    def test_summary_quick_draft_receives_photo_and_applies_confidence(self):
        session = self._session(
            draft={
                "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
                "category": "",
                "hazards": [],
                "language": "en",
                "confidence": 0.35,
                "location_text": "Hardeo Nagar, Kanpur",
            }
        )
        suggestion = self._matched_draft(
            draft={
                "title": "Large pothole on Hardeo Nagar road",
                "description": "A large pothole is blocking traffic near the market.",
                "category": "road",
                "hazards": [],
                "department": "public_works",
                "language": "en",
                "confidence": 0.91,
            }
        )
        with (
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=suggestion) as quick,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "Hardeo Nagar, Kanpur"}, 200),
            ),
        ):
            replies = core._handle_awaiting_location(session, None, {"lat": 26.4499, "lng": 80.3319})

        kwargs = quick.call_args.kwargs
        self.assertEqual(kwargs["image_bytes_list"], [self.jpeg])
        self.assertIn("Hardeo Nagar, Kanpur", kwargs["transcript"])
        session.refresh_from_db()
        self.assertEqual(session.draft["title"], "Large pothole on Hardeo Nagar road")
        self.assertEqual(session.draft["category"], "road")
        self.assertEqual(session.draft["confidence"], 0.91)
        self.assertEqual(session.draft["image_check"], "match")
        self.assertEqual(session.draft["latitude"], 26.4499)
        summary = "\n".join(replies)
        self.assertIn("Problem: Large pothole on Hardeo Nagar road", summary)
        self.assertIn("Category: Road Damage", summary)
        self.assertNotIn("Confidence", summary)
        self.assertTrue(all(reply.strip() for reply in replies))

    def test_typed_address_with_several_matches_offers_suggestions(self):
        session = self._session(external_id="9040")
        suggestions = [
            {"latitude": 26.4, "longitude": 80.3, "address": "MG Road, Kanpur", "state": "UP"},
            {"latitude": 26.5, "longitude": 80.4, "address": "MG Road, Lucknow", "state": "UP"},
        ]
        assistant_result = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "MG Road",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["MG Road, Kanpur, Uttar Pradesh, India"],
            "missing": ["landmark"],
            "next_question": "Which landmark is it near?",
            "confidence": 0.7,
        }
        with (
            patch(
                "reports.ai.address_assistant.analyze_address",
                return_value=assistant_result,
            ) as assistant,
            patch(
                "reports.geocode.search_address_queries",
                return_value=suggestions,
            ) as search,
        ):
            replies = core._handle_awaiting_location(session, "MG Road", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertEqual(len(session.draft["address_suggestions"]), 2)
        assistant.assert_called_once()
        search.assert_called_once()
        self.assertTrue(any("Did you mean" in reply for reply in replies))
        self.assertNotIn("MG Road, Lucknow", session.draft.get("location_text", ""))

        with patch("reports.ai.quick_draft.generate_quick_draft", return_value=self._matched_draft()):
            core.handle_incoming(
                channel="telegram",
                external_id="9040",
                callback_data="address_pick:1",
            )
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["location_text"], "MG Road, Lucknow")

    def test_share_location_button_repeats_what_is_needed(self):
        self._session(external_id="9041")
        replies = core.handle_incoming(
            channel="telegram",
            external_id="9041",
            callback_data=messages.CB_SHARE_LOCATION,
        )
        self.assertIn("Where is this?", replies[0])

        pending = self._session(
            state="awaiting_location_confirm",
            external_id="9042",
            draft={"pending_exif_latitude": 26.4, "pending_exif_longitude": 80.3},
        )
        replies = core.handle_incoming(
            channel="telegram",
            external_id="9042",
            callback_data=messages.CB_SHARE_LOCATION,
        )
        pending.refresh_from_db()
        self.assertEqual(pending.state, "awaiting_location")
        self.assertNotIn("pending_exif_latitude", pending.draft)
        self.assertTrue(any("won't use" in reply for reply in replies))

    def test_webhook_does_not_send_empty_replies(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/start"))
        sent = [
            call.kwargs["json"]["text"]
            for call in mocked.post.call_args_list
            if "text" in call.kwargs["json"]
        ]
        self.assertTrue(sent)
        self.assertTrue(all(text.strip() for text in sent))

    def test_each_action_sends_exactly_one_message(self):
        cases = [
            ("start", self._message(0, text="/start")),
            ("menu", self._message(0, text="/menu")),
            ("help", self._message(0, text="/help")),
            ("unknown text", self._message(0, text="whatever")),
            ("new", self._message(0, text="/new")),
            ("cancel", self._message(0, text="/cancel")),
            ("sticker", self._message(0, sticker={"file_id": "s"})),
            ("empty", self._message(0, text="")),
            ("photo", self._photo_message()),
            ("callback", self._callback(0, "menu_help")),
        ]
        for index, (label, update) in enumerate(cases):
            update["update_id"] = 9000 + index
            ChannelSession.objects.all().delete()
            with patch("reports.channels.telegram.requests") as mocked:
                mocked.post.return_value = FakeResponse({"ok": True, "result": {"message_id": 99}})
                mocked.get.return_value = FakeResponse(
                    {"ok": True, "result": {"file_path": "photos/one.jpg"}},
                    content=self.jpeg,
                )
                self._post(update)
            sends = [
                call for call in mocked.post.call_args_list if str(call.args[0]).endswith("/sendMessage")
            ]
            self.assertEqual(len(sends), 1, label)

    def test_old_buttons_are_removed_when_the_next_input_arrives(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True, "result": {"message_id": 321}})
            self._post(self._message(1, text="/start"))
            self._post(self._message(2, text="hello"))
        edits = [
            call
            for call in mocked.post.call_args_list
            if str(call.args[0]).endswith("/editMessageReplyMarkup")
        ]
        self.assertTrue(edits)
        self.assertEqual(edits[0].kwargs["json"]["message_id"], 321)
        self.assertEqual(edits[0].kwargs["json"]["reply_markup"], {"inline_keyboard": []})

    def test_tapped_button_message_loses_its_buttons(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True, "result": {"message_id": 500}})
            self._post(self._callback(42, "menu_help"))
        edits = [
            call
            for call in mocked.post.call_args_list
            if str(call.args[0]).endswith("/editMessageReplyMarkup")
        ]
        self.assertTrue(edits)
        self.assertEqual(edits[0].kwargs["json"]["message_id"], 42)

    def test_stale_submit_tap_does_not_show_welcome(self):
        self._link()
        draft = {
            "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
            "title": "Broken street light",
            "description": "Street light is out near the school.",
            "category": "light",
            "hazards": [],
            "language": "en",
            "confidence": 0.8,
            "location_text": "MG Road",
            "state": "KA",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "image_check": "match",
            "photo_results": ["match"],
        }
        self._session(state="summary", draft=draft, external_id=str(self.chat_id))
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True, "result": {"message_id": 600}})
            self._post(self._callback(60, "confirm"))
            self._post(self._callback(61, "confirm"))
        self.assertEqual(Report.objects.count(), 1)
        sent = [
            call.kwargs["json"].get("text", "")
            for call in mocked.post.call_args_list
            if "text" in call.kwargs["json"]
        ]
        self.assertFalse(any("CivicConnect helper" in text for text in sent))
        self.assertTrue(any("What would you like to do?" in text for text in sent))

    def test_handle_awaiting_location_verifies_typed_address(self):
        session = self._session(external_id="9002")
        assistant_result = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "Hardeo Nagar",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["Hardeo Nagar, Kanpur, Uttar Pradesh, India"],
            "missing": ["landmark"],
            "next_question": "Which landmark is it near?",
            "confidence": 0.8,
        }
        candidate = {
            "latitude": 26.4499,
            "longitude": 80.3319,
            "address": "Hardeo Nagar, Kanpur, Uttar Pradesh",
            "state": "UP",
        }
        with (
            patch(
                "reports.ai.address_assistant.analyze_address",
                return_value=assistant_result,
            ),
            patch(
                "reports.geocode.search_address_queries",
                return_value=[candidate],
            ),
        ):
            replies = core._handle_awaiting_location(session, "  Hardeo Nagar Kanpur  ", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertEqual(len(session.draft["address_suggestions"]), 1)
        self.assertTrue(any("Did you mean" in reply for reply in replies))

        with patch(
            "reports.ai.quick_draft.generate_quick_draft",
            return_value=self._matched_draft(),
        ):
            replies = core.handle_incoming(
                channel="telegram",
                external_id="9002",
                callback_data="address_pick:0",
            )
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertAlmostEqual(session.draft["latitude"], 26.4499)
        self.assertAlmostEqual(session.draft["longitude"], 80.3319)
        self.assertEqual(session.draft["state"], "UP")
        self.assertEqual(session.draft["location_text"], "Hardeo Nagar, Kanpur, Uttar Pradesh")
        self.assertTrue(any("Problem:" in reply for reply in replies))

    def test_handle_awaiting_location_unknown_address_asks_again(self):
        session = self._session(external_id="9003")
        assistant_result = {
            "city": "",
            "state": "",
            "area_or_colony": "nowhere",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["nowhere at all, India"],
            "missing": ["city", "area", "landmark"],
            "next_question": (
                "Which landmark is it near - a school, temple, market, hospital, "
                "bus stop, or railway station?"
            ),
            "confidence": 0.2,
        }
        with (
            patch(
                "reports.ai.address_assistant.analyze_address",
                return_value=assistant_result,
            ),
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            replies = core._handle_awaiting_location(session, "nowhere at all", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertTrue(any("Which landmark is it near" in reply for reply in replies))
        self.assertEqual(session.draft["address_answers"], ["nowhere at all"])

    def test_address_queries_find_match_after_earlier_queries_fail(self):
        session = self._session(external_id="9045")
        assistant_result = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "Hardeo Nagar",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": [
                "Hardeo Nagar Kanpur, Uttar Pradesh, India",
                "Sharma Medical, Hardeo Nagar, Kanpur, Uttar Pradesh, India",
            ],
            "missing": ["landmark"],
            "next_question": "Which landmark is it near?",
            "confidence": 0.7,
        }
        empty = Mock()
        empty.status_code = 200
        empty.raise_for_status.return_value = None
        empty.json.return_value = []
        found = Mock()
        found.status_code = 200
        found.raise_for_status.return_value = None
        found.json.return_value = [
            {
                "lat": "26.4499",
                "lon": "80.3319",
                "display_name": "Sharma Medical, Hardeo Nagar, Kanpur, Uttar Pradesh, India",
                "address": {"state": "Uttar Pradesh", "country_code": "in"},
            }
        ]
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=assistant_result) as assistant,
            patch("reports.geocode.requests.get", side_effect=[empty, found]) as http_get,
        ):
            replies = core._handle_awaiting_location(session, "Sharma medkal Hardeo Nagar", None)
        session.refresh_from_db()
        assistant.assert_called_once()
        self.assertEqual(http_get.call_count, 2)
        self.assertEqual(
            http_get.call_args_list[0].kwargs["params"]["q"],
            "Hardeo Nagar Kanpur, Uttar Pradesh, India",
        )
        self.assertEqual(
            http_get.call_args_list[1].kwargs["params"]["q"],
            "Sharma Medical, Hardeo Nagar, Kanpur, Uttar Pradesh, India",
        )
        self.assertEqual(session.state, "awaiting_location")
        self.assertEqual(len(session.draft["address_suggestions"]), 1)
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertTrue(any("Did you mean" in reply for reply in replies))

    def test_address_no_results_asks_question_then_matches_after_landmark_answer(self):
        photo = base64.b64encode(self.jpeg).decode("ascii")
        session = self._session(
            draft={
                "description": "Pothole near shop",
                "photos_b64": [photo],
                "language": "en",
            },
            external_id="9046",
        )
        no_match = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "Hardeo Nagar",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["Hardeo Nagar, Kanpur, Uttar Pradesh, India"],
            "missing": ["landmark"],
            "next_question": (
                "Which landmark is it near - a school, temple, market, hospital, "
                "bus stop, or railway station?"
            ),
            "confidence": 0.6,
        }
        matched_result = dict(no_match)
        matched_result.update(
            {
                "landmark": "hospital",
                "search_queries": [
                    "Sharma Medical, Hardeo Nagar, Kanpur, Uttar Pradesh, India",
                ],
                "missing": [],
                "next_question": "",
                "confidence": 0.88,
            }
        )
        candidate = {
            "latitude": 26.4499,
            "longitude": 80.3319,
            "address": "Sharma Medical, Hardeo Nagar, Kanpur, Uttar Pradesh",
            "state": "UP",
        }
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=no_match),
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            first_replies = core._handle_awaiting_location(session, "Hardeo Nagar Kanpur", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertEqual(session.draft["address_answers"], ["Hardeo Nagar Kanpur"])
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertIn("Which landmark is it near", first_replies[0])
        labels = [label for row in first_replies[0].keyboard for label, _data in row]
        self.assertIn("Cancel", labels)

        with (
            patch(
                "reports.ai.address_assistant.analyze_address",
                return_value=matched_result,
            ) as assistant,
            patch("reports.geocode.search_address_queries", return_value=[candidate]),
        ):
            second_replies = core._handle_awaiting_location(session, "Sharma Medical ke paas", None)
        self.assertEqual(
            assistant.call_args.kwargs["prior_answers"],
            ["Hardeo Nagar Kanpur"],
        )
        session.refresh_from_db()
        self.assertEqual(
            session.draft["address_answers"],
            ["Hardeo Nagar Kanpur", "Sharma Medical ke paas"],
        )
        self.assertEqual(len(session.draft["address_suggestions"]), 1)
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertIn("Did you mean", second_replies[0])

        with patch(
            "reports.ai.quick_draft.generate_quick_draft",
            return_value=self._matched_draft(),
        ):
            core.handle_incoming(
                channel="telegram",
                external_id="9046",
                callback_data="address_pick:0",
            )
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertAlmostEqual(session.draft["latitude"], 26.4499)
        self.assertAlmostEqual(session.draft["longitude"], 80.3319)
        self.assertEqual(Report.objects.count(), 0)

    def test_address_three_rounds_exit_keeps_draft_and_photo(self):
        photo = base64.b64encode(self.jpeg).decode("ascii")
        session = self._session(
            draft={
                "description": "Pothole near shop",
                "photos_b64": [photo],
                "language": "en",
            },
            external_id="9047",
        )
        no_match = {
            "city": "",
            "state": "",
            "area_or_colony": "",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["somewhere, India"],
            "missing": ["city", "area", "landmark"],
            "next_question": "Which city is this in?",
            "confidence": 0.2,
        }
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=no_match) as assistant,
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            first = core._handle_awaiting_location(session, "nowhere", None)
            second = core._handle_awaiting_location(session, "still nowhere", None)
            third = core._handle_awaiting_location(session, "no idea", None)
        session.refresh_from_db()
        self.assertEqual(assistant.call_count, 3)
        self.assertEqual(session.state, "awaiting_location")
        self.assertEqual(session.draft["photos_b64"], [photo])
        self.assertEqual(session.draft["description"], "Pothole near shop")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertTrue(first[0].strip())
        self.assertNotEqual(first[0], second[0])
        self.assertIn("still couldn't find", third[0])
        self.assertIn("Share my location", third[0])
        self.assertIn("Google Maps link", third[0])
        self.assertIn("coordinates", third[0])
        labels = [label for row in third[0].keyboard for label, _data in row]
        self.assertEqual(labels, ["Share my location", "Cancel"])
        self.assertTrue(session.draft.get("address_fallback_offered"))

    def test_address_questions_answer_in_hinglish_and_hindi_with_cancel(self):
        hinglish_result = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "hinglish",
            "search_queries": ["Hardeo Nagar, Kanpur, Uttar Pradesh, India"],
            "missing": ["area"],
            "next_question": "Yeh kis area ya colony mein hai?",
            "confidence": 0.5,
        }
        session = self._session(external_id="9048")
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=hinglish_result),
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            first = core._handle_awaiting_location(session, "Hardeo Nagar ke paas", None)
            second = core._handle_awaiting_location(session, "Sharma Medical ke paas", None)
        session.refresh_from_db()
        self.assertEqual(session.draft["address_language"], "hinglish")
        self.assertIn("kis area", first[0])
        self.assertNotEqual(first[0], second[0])
        for reply in (first[0], second[0]):
            labels = [label for row in reply.keyboard for label, _data in row]
            self.assertIn("Cancel", labels)

        hindi_result = dict(hinglish_result)
        hindi_result.update(
            {
                "language": "hi",
                "missing": ["city"],
                "next_question": "यह किस शहर में है?",
            }
        )
        hindi_session = self._session(external_id="9049")
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=hindi_result),
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            reply = core._handle_awaiting_location(hindi_session, "हरदेव नगर स्कूल के पास", None)
        hindi_session.refresh_from_db()
        self.assertEqual(hindi_session.draft["address_language"], "hi")
        self.assertRegex(reply[0], r"[\u0900-\u097F]")
        labels = [label for row in reply[0].keyboard for label, _data in row]
        self.assertIn("Cancel", labels)

    def test_address_candidates_filter_outside_india_wrong_state_and_cap_three(self):
        session = self._session(draft={"state": "UP"}, external_id="9050")
        assistant_result = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "Hardeo Nagar",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["Hardeo Nagar, Kanpur, Uttar Pradesh, India"],
            "missing": ["landmark"],
            "next_question": "Which landmark is it near?",
            "confidence": 0.6,
        }
        raw_candidates = [
            {
                "latitude": 25.2048,
                "longitude": 55.2708,
                "address": "Dubai",
                "state": "UP",
                "country_code": "ae",
            },
            {
                "latitude": 12.9716,
                "longitude": 77.5946,
                "address": "MG Road, Bengaluru",
                "state": "KA",
            },
            {
                "latitude": 26.85,
                "longitude": 80.95,
                "address": "MG Road, Lucknow",
                "state": "UP",
                "country_code": "in",
            },
            {
                "latitude": 26.85,
                "longitude": 80.95,
                "address": "MG Road, Lucknow",
                "state": "UP",
                "country_code": "in",
            },
            {
                "latitude": 26.86,
                "longitude": 80.96,
                "address": "Hazratganj, Lucknow",
                "state": "UP",
            },
            {
                "latitude": 26.87,
                "longitude": 80.97,
                "address": "Aminabad, Lucknow",
                "state": "UP",
            },
            {
                "latitude": 26.88,
                "longitude": 80.98,
                "address": "Alambagh, Lucknow",
                "state": "UP",
            },
        ]
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=assistant_result),
            patch("reports.geocode.search_address_queries", return_value=raw_candidates),
        ):
            replies = core._handle_awaiting_location(session, "Hardeo Nagar", None)
        session.refresh_from_db()
        suggestions = session.draft["address_suggestions"]
        self.assertEqual(len(suggestions), 3)
        self.assertEqual(
            [item["address"] for item in suggestions],
            [
                "MG Road, Lucknow",
                "Hazratganj, Lucknow",
                "Aminabad, Lucknow",
            ],
        )
        self.assertNotIn("Dubai", replies[0])
        self.assertNotIn("Bengaluru", replies[0])
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)

    def test_coordinates_and_maps_links_require_confirmation_and_filter_wrong_state(self):
        session = self._session(draft={"state": "UP"}, external_id="9051")
        geo = ({"success": True, "address": "MG Road, Lucknow", "state": "UP"}, 200)
        with patch("reports.geocode.reverse_geocode", return_value=geo):
            replies = core._handle_awaiting_location(session, "26.8467, 80.9462", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location_confirm")
        self.assertEqual(session.draft["pending_location_source"], "coords")
        self.assertAlmostEqual(session.draft["pending_exif_latitude"], 26.8467)
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertNotIn("location_text", session.draft)
        self.assertIn("Yes use this", replies[0])
        labels = [label for row in replies[0].keyboard for label, _data in row]
        self.assertEqual(labels, ["Yes use this", "Share my location", "Cancel"])

        with patch(
            "reports.ai.quick_draft.generate_quick_draft",
            return_value=self._matched_draft(),
        ):
            core.handle_incoming(
                channel="telegram",
                external_id="9051",
                callback_data=messages.CB_EXIF_YES,
            )
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertAlmostEqual(session.draft["latitude"], 26.8467)
        self.assertAlmostEqual(session.draft["longitude"], 80.9462)
        self.assertEqual(session.draft["location_source"], "coords_confirmed")
        self.assertEqual(session.draft["state"], "UP")
        self.assertNotIn("pending_exif_latitude", session.draft)

        link_session = self._session(draft={"state": "UP"}, external_id="9052")
        expanded_url = "https://www.google.com/maps/@26.8467,80.9462,15z"
        with (
            patch("reports.geocode.expand_maps_link", return_value=expanded_url),
            patch("reports.geocode.reverse_geocode", return_value=geo),
        ):
            link_replies = core._handle_awaiting_location(
                link_session, "https://maps.app.goo.gl/shortlink", None
            )
        link_session.refresh_from_db()
        self.assertEqual(link_session.state, "awaiting_location_confirm")
        self.assertEqual(link_session.draft["pending_location_source"], "link")
        self.assertNotIn("latitude", link_session.draft)
        self.assertIn("Google Maps link", link_replies[0])

        declined = core._handle_location_confirm(link_session, callback_data=messages.CB_EXIF_NO)
        link_session.refresh_from_db()
        self.assertEqual(link_session.state, "awaiting_location")
        self.assertNotIn("pending_exif_latitude", link_session.draft)
        self.assertNotIn("latitude", link_session.draft)
        self.assertIn("Google Maps link", declined[0])

        wrong_state = self._session(draft={"state": "UP"}, external_id="9053")
        with patch(
            "reports.geocode.reverse_geocode",
            return_value=(
                {"success": True, "address": "MG Road, Bengaluru", "state": "KA"},
                200,
            ),
        ):
            replies = core._handle_awaiting_location(wrong_state, "26.8467, 80.9462", None)
        wrong_state.refresh_from_db()
        self.assertEqual(wrong_state.state, "awaiting_location")
        self.assertNotIn("pending_exif_latitude", wrong_state.draft)
        self.assertNotIn("latitude", wrong_state.draft)
        self.assertIn("isn't in the state", replies[0])

        outside = self._session(draft={"state": "UP"}, external_id="9054")
        replies = core._handle_awaiting_location(outside, "25.2048, 55.2708", None)
        outside.refresh_from_db()
        self.assertEqual(outside.state, "awaiting_location")
        self.assertNotIn("pending_exif_latitude", outside.draft)
        self.assertIn("don't look like a place in India", replies[0])

    def test_stale_address_callbacks_cannot_change_other_states(self):
        session = self._session(
            state="summary",
            draft={
                "title": "Pothole",
                "description": "Pothole",
                "category": "road",
                "hazards": [],
                "language": "en",
                "state": "UP",
            },
            external_id="9055",
        )
        for callback in ("address_pick:0", messages.CB_ADDRESS_NONE):
            replies = core.handle_incoming(
                channel="telegram",
                external_id="9055",
                callback_data=callback,
            )
            session.refresh_from_db()
            self.assertEqual(session.state, "summary")
            self.assertNotIn("address_suggestions", session.draft)
            self.assertNotIn("latitude", session.draft)
            self.assertTrue(replies and replies[0].strip())

        confirm_session = self._session(
            state="awaiting_location_confirm",
            draft={
                "state": "UP",
                "pending_exif_latitude": 26.8467,
                "pending_exif_longitude": 80.9462,
                "pending_exif_address": "MG Road, Lucknow",
                "pending_location_source": "link",
            },
            external_id="9056",
        )
        replies = core.handle_incoming(
            channel="telegram",
            external_id="9056",
            callback_data="address_pick:0",
        )
        confirm_session.refresh_from_db()
        self.assertEqual(confirm_session.state, "awaiting_location_confirm")
        self.assertNotIn("latitude", confirm_session.draft)
        self.assertTrue(replies and replies[0].strip())

    def test_assistant_is_capped_at_four_calls_per_session(self):
        session = self._session(draft={"state": "UP"}, external_id="9057")
        no_match = {
            "city": "Kanpur",
            "state": "UP",
            "area_or_colony": "Hardeo Nagar",
            "street": "",
            "landmark": "",
            "pincode": "",
            "language": "en",
            "search_queries": ["Hardeo Nagar, Kanpur, Uttar Pradesh, India"],
            "missing": ["landmark"],
            "next_question": "Which landmark is it near?",
            "confidence": 0.4,
        }
        with (
            patch("reports.ai.address_assistant.analyze_address", return_value=no_match) as assistant,
            patch("reports.geocode.search_address_queries", return_value=[]),
        ):
            for index in range(5):
                replies = core._handle_awaiting_location(session, f"Hardeo Nagar message {index}", None)
                self.assertTrue(replies and replies[0].strip())
                self.assertEqual(assistant.call_count, min(index + 1, 4))
        session.refresh_from_db()
        self.assertEqual(session.draft["address_ai_calls"], 4)
        self.assertEqual(len(session.draft["address_answers"]), 5)
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)

    def test_ai_failures_fall_back_and_always_reply(self):
        from .ai.gateway import AIUnavailable

        cases = [
            ("no_key", AIUnavailable("no_key")),
            ("timeout", AIUnavailable("timeout")),
            ("budget", AIUnavailable("budget")),
            ("http", AIUnavailable("http")),
            ("bad_json", AIUnavailable("bad_json")),
            ("invalid_shape", {"unexpected": "payload"}),
            ("exception", RuntimeError("boom")),
        ]
        for index, (label, failure) in enumerate(cases):
            with self.subTest(case=label):
                session = self._session(draft={"state": "UP"}, external_id=f"906{index}")
                patch_kwargs = (
                    {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
                )
                with (
                    patch("reports.ai.address_assistant.call_gemini", **patch_kwargs),
                    patch("reports.geocode.search_address_queries", return_value=[]),
                ):
                    replies = core._handle_awaiting_location(session, "Hardeo Nagar Kanpur", None)
                session.refresh_from_db()
                self.assertTrue(replies and replies[0].strip())
                self.assertEqual(session.state, "awaiting_location")
                self.assertNotIn("latitude", session.draft)
                self.assertNotIn("longitude", session.draft)
                self.assertEqual(session.draft["address_answers"], ["Hardeo Nagar Kanpur"])

    @override_settings(AI_FEATURES={"CHANNELS": True, "PHOTO_LOCATION_HINTS": True})
    def test_photo_location_hint_is_offered_but_never_saved_as_location(self):
        session = self._session(state="awaiting_photo", external_id="9066")
        result = self._matched_draft(
            photo_location_hints=[
                "Sharma Medical",
                "Rahul Sharma face",
                "MH12AB1234",
                "RTO Office",
            ]
        )
        with (
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=result) as quick,
            patch("reports.ai.address_assistant.analyze_address") as assistant,
        ):
            replies = core._handle_awaiting_photo(session, None, self.jpeg)
        session.refresh_from_db()
        quick.assert_called_once()
        assistant.assert_not_called()
        self.assertEqual(session.state, "awaiting_location")
        self.assertEqual(
            session.draft["photo_location_hints"],
            ["Sharma Medical", "RTO Office"],
        )
        self.assertEqual(session.draft["photo_location_hint_asked"], "Sharma Medical")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertNotIn("location_text", session.draft)
        self.assertIn(
            "I can see 'Sharma Medical' in your photo. Is it near there?",
            replies[0],
        )
        labels = [label for row in replies[0].keyboard for label, _data in row]
        self.assertEqual(labels, ["Share my location", "Cancel"])

    @override_settings(AI_FEATURES={"CHANNELS": True})
    def test_photo_location_hint_is_ignored_when_flag_off(self):
        session = self._session(state="awaiting_photo", external_id="9067")
        result = self._matched_draft(photo_location_hints=["Sharma Medical", "RTO Office"])
        with patch("reports.ai.quick_draft.generate_quick_draft", return_value=result):
            replies = core._handle_awaiting_photo(session, None, self.jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertEqual(session.draft["photo_location_hints"], [])
        self.assertNotIn("photo_location_hint_asked", session.draft)
        self.assertNotIn("Sharma Medical", replies[0])

    def test_handle_awaiting_location_skip_and_empty(self):
        skipped = self._session(external_id="9004")
        replies = core._handle_awaiting_location(skipped, "skip", None)
        skipped.refresh_from_db()
        self.assertEqual(skipped.state, "awaiting_location")
        self.assertNotIn("location_text", skipped.draft)
        self.assertNotIn("latitude", skipped.draft)
        self.assertTrue(any("location is needed" in reply.lower() for reply in replies))

        empty = self._session(external_id="9005")
        replies = core._handle_awaiting_location(empty, None, None)
        empty.refresh_from_db()
        self.assertEqual(empty.state, "awaiting_location")
        self.assertIn("Where is this?", replies[0])

    def test_photo_with_gps_requires_confirmation_then_uses_location(self):
        self._link()
        gps_jpeg = _jpeg_bytes(gps=(26.4499, 80.3319))
        session = self._session(state="awaiting_photo", external_id=str(self.chat_id))
        with (
            patch(
                "reports.geocode.reverse_geocode",
                return_value=(
                    {"success": True, "address": "Hardeo Nagar, Kanpur", "state": "UP"},
                    200,
                ),
            ) as reverse,
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            replies = core._handle_awaiting_photo(session, None, gps_jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location_confirm")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertAlmostEqual(session.draft["pending_exif_latitude"], 26.4499, places=3)
        self.assertAlmostEqual(session.draft["pending_exif_longitude"], 80.3319, places=3)
        self.assertEqual(session.draft["pending_exif_address"], "Hardeo Nagar, Kanpur")
        labels = [label for row in messages.location_keyboard() for label, _data in row]
        self.assertIn("Share my location", labels)
        self.assertIn("Cancel", labels)
        reverse.assert_called_once()

        replies = core.handle_incoming(
            channel="telegram",
            external_id=str(self.chat_id),
            callback_data=core.EXIF_CONFIRM_YES,
        )
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertAlmostEqual(session.draft["latitude"], 26.4499, places=3)
        self.assertAlmostEqual(session.draft["longitude"], 80.3319, places=3)
        self.assertEqual(session.draft["location_text"], "Hardeo Nagar, Kanpur")
        self.assertEqual(session.draft["state"], "UP")
        self.assertEqual(session.draft["location_source"], "exif_confirmed")
        self.assertNotIn("pending_exif_latitude", session.draft)
        self.assertTrue(any("Submit" in reply for reply in replies))

        confirm_replies = core._handle_summary(session, "confirm")
        self.assertTrue(Report.objects.exists(), confirm_replies)
        report = Report.objects.get()
        self.assertAlmostEqual(float(report.latitude), 26.4499, places=3)
        self.assertAlmostEqual(float(report.longitude), 80.3319, places=3)
        self.assertEqual(report.address, "Hardeo Nagar, Kanpur")
        self.assertEqual(report.state, "UP")

    def test_photo_with_gps_rejection_does_not_use_exif_location(self):
        gps_jpeg = _jpeg_bytes(gps=(26.4499, 80.3319))
        session = self._session(state="awaiting_photo", external_id="9021")
        with (
            patch(
                "reports.geocode.reverse_geocode",
                return_value=(
                    {"success": True, "address": "Hardeo Nagar, Kanpur", "state": "UP"},
                    200,
                ),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            core._handle_awaiting_photo(session, None, gps_jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location_confirm")

        replies = core._handle_location_confirm(session, callback_data=core.EXIF_CONFIRM_NO)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("longitude", session.draft)
        self.assertNotIn("location_text", session.draft)
        self.assertNotIn("pending_exif_latitude", session.draft)
        self.assertTrue(any("won't use" in reply for reply in replies))

        self._link()
        core._handle_confirm(session)
        self.assertEqual(Report.objects.count(), 0)

    def test_photo_without_gps_does_not_offer_exif_confirmation(self):
        session = self._session(state="awaiting_photo", external_id="9022")
        with (
            patch("reports.geocode.reverse_geocode") as reverse,
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            replies = core._handle_awaiting_photo(session, None, self.jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("pending_exif_latitude", session.draft)
        self.assertNotIn("latitude", session.draft)
        reverse.assert_not_called()
        self.assertTrue(any("location" in reply.lower() for reply in replies))

    def test_photo_with_invalid_gps_is_treated_as_no_location(self):
        bad_jpeg = _jpeg_bytes(gps=(95, 200))
        session = self._session(state="awaiting_photo", external_id="9023")
        with (
            patch("reports.geocode.reverse_geocode") as reverse,
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            core._handle_awaiting_photo(session, None, bad_jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertNotIn("latitude", session.draft)
        self.assertNotIn("pending_exif_latitude", session.draft)
        reverse.assert_not_called()

    def test_photo_with_gps_webhook_sends_confirmation_buttons(self):
        self._link()
        gps_jpeg = _jpeg_bytes(gps=(26.4499, 80.3319))
        with (
            patch("reports.channels.telegram.requests") as mocked,
            patch(
                "reports.geocode.reverse_geocode",
                return_value=(
                    {"success": True, "address": "Hardeo Nagar, Kanpur", "state": "UP"},
                    200,
                ),
            ),
            patch(
                "reports.ai.quick_draft.generate_quick_draft",
                return_value=self._matched_draft(),
            ),
        ):
            mocked.get.side_effect = lambda url, **kw: (
                FakeResponse({"ok": True, "result": {"file_path": "photos/one.jpg"}})
                if "getFile" in url
                else FakeResponse(content=gps_jpeg)
            )
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/new"))
            self._post(
                self._message(
                    2,
                    photo=[{"file_id": "photo-1", "file_size": len(gps_jpeg)}],
                    caption="Pothole near the market",
                )
            )
        session = ChannelSession.objects.get(channel="telegram", external_id=str(self.chat_id))
        self.assertEqual(session.state, "awaiting_location_confirm")
        markups = [
            call.kwargs["json"].get("reply_markup")
            for call in mocked.post.call_args_list
            if call.kwargs["json"].get("reply_markup")
        ]
        self.assertTrue(markups)
        labels = [button["text"] for row in markups[-1]["inline_keyboard"] for button in row]
        self.assertIn("Share my location", labels)
        self.assertIn("Cancel", labels)

    def test_photo_mismatch_on_receipt_is_refused_immediately(self):
        session = self._session(state="awaiting_photo", external_id="9013")
        rejected = self._matched_draft(
            draft={},
            image_check="mismatch",
            failed_index=0,
            photo_results=["mismatch"],
            message=("Photo 1 does not show a public infrastructure problem. Please send another photo."),
        )
        with patch("reports.ai.quick_draft.generate_quick_draft", return_value=rejected):
            replies = core._handle_awaiting_photo(session, None, self.jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_photo")
        self.assertEqual(session.draft["image_check"], "mismatch")
        self.assertTrue(any("doesn't seem to show" in reply for reply in replies))
        self.assertFalse(any("Where is this" in reply for reply in replies))

    def test_confirm_without_location_keeps_draft_and_photo(self):
        self._link()
        session = self._session(
            state="summary",
            external_id=str(self.chat_id),
            draft={
                "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
                "title": "Broken street light",
                "description": "Street light is out near the school.",
                "category": "light",
                "hazards": [],
                "language": "en",
                "confidence": 0.8,
                "location_text": "MG Road",
                "image_check": "match",
                "photo_results": ["match"],
            },
        )
        replies = core._handle_confirm(session)
        self.assertEqual(Report.objects.count(), 0)
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_location")
        self.assertIn("photo_b64", session.draft)
        self.assertTrue(any("location" in reply.lower() for reply in replies))

    def test_unrelated_photo_is_rejected_then_replacement_updates_summary(self):
        session = self._session(
            external_id="9011",
            draft={
                "photos_b64": [base64.b64encode(self.jpeg).decode("ascii")],
                "description": "Pothole",
                "language": "en",
            },
        )
        rejected = self._matched_draft(
            draft={},
            image_check="mismatch",
            failed_index=0,
            photo_results=["mismatch"],
            message="Photo 1 does not show a public infrastructure problem. Please send another photo.",
        )
        with (
            patch("reports.geocode.reverse_geocode", return_value=({}, 0)),
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=rejected),
        ):
            replies = core._handle_awaiting_location(session, None, {"lat": 26.4499, "lng": 80.3319})
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_photo")
        self.assertEqual(session.draft["image_check"], "mismatch")
        self.assertIn("photos_b64", session.draft)
        self.assertNotIn("title", session.draft)
        self.assertNotIn("category", session.draft)
        self.assertTrue(any("doesn't seem to show" in reply for reply in replies))

        replacement = self._matched_draft(
            draft={
                "title": "Pothole on the road",
                "description": "A large pothole on the road.",
                "category": "road",
                "hazards": [],
                "department": "public_works",
                "language": "en",
                "confidence": 0.9,
            }
        )
        with patch("reports.ai.quick_draft.generate_quick_draft", return_value=replacement):
            replies = core._handle_awaiting_photo(session, None, self.jpeg)
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["image_check"], "match")
        self.assertEqual(session.draft["title"], "Pothole on the road")
        self.assertTrue(any("Problem: Pothole on the road" in reply for reply in replies))

    def test_ai_failure_keeps_draft_and_offers_retry(self):
        session = self._session(
            external_id="9012",
            draft={
                "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
                "description": "Pothole",
                "language": "en",
            },
        )
        failure = self._matched_draft(
            draft={},
            image_check="error",
            retry=True,
            failed_index=0,
            photo_results=[],
            message=(
                "AI could not check the photo right now. Your draft and photo were kept. Please try again."
            ),
        )
        with (
            patch("reports.geocode.reverse_geocode", return_value=({}, 0)),
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=failure) as quick,
        ):
            replies = core._handle_awaiting_location(session, None, {"lat": 26.4499, "lng": 80.3319})
            session.refresh_from_db()
            self.assertEqual(session.state, "awaiting_location")
            self.assertEqual(session.draft["image_check"], "error")
            self.assertIn("photo_b64", session.draft)
            self.assertNotIn("title", session.draft)
            self.assertNotIn("category", session.draft)
            self.assertTrue(any("retry" in reply.lower() for reply in replies))

            quick.return_value = self._matched_draft(
                draft={
                    "title": "Pothole on the road",
                    "description": "A large pothole on the road.",
                    "category": "road",
                    "hazards": [],
                    "department": "public_works",
                    "language": "en",
                    "confidence": 0.9,
                }
            )
            replies = core._handle_awaiting_location(session, "retry", None)
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["image_check"], "match")
        self.assertEqual(Report.objects.count(), 0)

    def test_handle_summary_confirm_creates_report_with_real_handler(self):
        self._link()
        draft = {
            "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
            "title": "Broken street light",
            "description": "Street light is out near the school.",
            "category": "light",
            "hazards": [],
            "language": "en",
            "confidence": 0.8,
            "location_text": "MG Road",
            "state": "KA",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "image_check": "match",
            "photo_results": ["match"],
        }
        session = self._session(state="summary", draft=draft, external_id=str(self.chat_id))
        replies = core._handle_summary(session, "confirm")
        report = Report.objects.get()
        self.assertEqual(report.citizen, self.user)
        self.assertEqual(report.category, "light")
        self.assertEqual(report.state, "KA")
        self.assertAlmostEqual(float(report.latitude), 12.9716)
        self.assertAlmostEqual(float(report.longitude), 77.5946)
        self.assertTrue(any(f"Report #{report.id} submitted" in reply for reply in replies))
        session.refresh_from_db()
        self.assertEqual(session.state, "start")
        self.assertEqual(session.draft, {})

    def test_confirm_without_state_asks_and_accepts_state_name(self):
        self._link()
        draft = {
            "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
            "title": "Broken street light",
            "description": "Street light is out near the school.",
            "category": "light",
            "hazards": [],
            "language": "en",
            "confidence": 0.8,
            "location_text": "MG Road",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "image_check": "match",
            "photo_results": ["match"],
        }
        session = self._session(state="summary", draft=draft, external_id=str(self.chat_id))
        replies = core._handle_confirm(session)
        session.refresh_from_db()
        self.assertEqual(Report.objects.count(), 0)
        self.assertEqual(session.state, "awaiting_state")
        self.assertTrue(any("Which state" in reply for reply in replies))

        replies = core._handle_awaiting_state(session, "Karnataka")
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["state"], "KA")
        self.assertTrue(any("Problem:" in reply for reply in replies))
        self.assertTrue(any("Submit" in reply for reply in replies))

        core._handle_summary(session, "confirm")
        report = Report.objects.get()
        self.assertEqual(report.state, "KA")

    def test_status_with_non_numeric_id_is_rejected(self):
        replies = core._handle_status("/status abc", self._session())
        self.assertTrue(any("type it as digits" in reply for reply in replies))

    def test_handle_summary_change_category_cancel_and_unknown(self):
        draft = {"title": "Lamp", "description": "Dark", "category": "road"}
        session = self._session(state="summary", draft=draft)
        replies = core._handle_summary(session, "change_category")
        session.refresh_from_db()
        self.assertEqual(session.state, "choose_category")
        self.assertTrue(any("Choose a category" in reply for reply in replies))

        session.state = "summary"
        session.save(update_fields=["state"])
        replies = core._handle_summary(session, None, "/cancel")
        session.refresh_from_db()
        self.assertEqual(session.state, "cancelled")
        self.assertTrue(any("cancelled" in reply.lower() for reply in replies))

        unknown = self._session(state="summary", draft=draft, external_id="9005")
        replies = core._handle_summary(unknown, "something-else")
        unknown.refresh_from_db()
        self.assertEqual(unknown.state, "summary")
        self.assertTrue(any("Problem: Lamp" in reply for reply in replies))

    def test_handle_summary_accepts_text_actions(self):
        draft = {"title": "Lamp", "description": "Dark", "category": "road"}
        session = self._session(state="summary", draft=draft, external_id="9006")
        core._handle_summary(session, None, "category")
        session.refresh_from_db()
        self.assertEqual(session.state, "choose_category")

    def test_start_state_greets_and_cancelled_state_prompts_new(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/start"))
            self._post(self._message(2, text="hello"))
            self._post(self._message(3, text="/cancel"))
            self._post(self._message(4, text="hello again"))
        sent = [c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list]
        self.assertTrue(any("CivicConnect helper" in t for t in sent))
        self.assertTrue(any("What would you like to do?" in t for t in sent))
        self.assertTrue(any("cancelled" in t.lower() for t in sent))
        self.assertTrue(
            any("/new" in t for t in sent),
            sent,
        )

    def test_status_without_id_and_myreports_edges(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(1, text="/status"))
            self._post(self._message(2, text="/myreports"))
        sent = [c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list]
        self.assertTrue(any("Which report should I check" in t for t in sent))
        self.assertTrue(any("link your account" in t for t in sent))

        self._link()
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(3, text="/myreports"))
        sent = [c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list]
        self.assertTrue(any("haven't reported anything" in t for t in sent))

        old = timezone.now() - timedelta(days=3)
        for index in range(11):
            report = Report.objects.create(
                citizen=self.user,
                title=f"Report {index}",
                description="Issue.",
                category="road",
                latitude=26.85,
                longitude=80.95,
            )
            Report.objects.filter(pk=report.pk).update(created_at=old)
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(4, text="/myreports"))
        sent = [c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list]
        joined = " ".join(sent)
        self.assertIn("3 days ago", joined)
        self.assertIn("... and 1 more", joined)

        Report.objects.filter(citizen=self.user).first().delete()
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self._post(self._message(5, text="/myreports"))
        joined = " ".join(c.kwargs.get("json", {}).get("text", "") for c in mocked.post.call_args_list)
        self.assertNotIn("... and", joined)

    def test_awaiting_photo_rate_limited_and_missing_photo(self):
        cache.set("ratelimit:telegram:chat:9007", 20, 60)
        session = self._session(state="awaiting_photo", external_id="9007")
        replies = core.handle_incoming(channel="telegram", external_id="9007", photo_bytes=self.jpeg)
        self.assertIn("too quickly", replies[0])
        session.refresh_from_db()
        self.assertEqual(session.state, "awaiting_photo")

        cache.set("ratelimit:telegram:chat:9010", 20, 60)
        command_replies = core.handle_incoming(channel="telegram", external_id="9010", text="/help")
        self.assertIn("too quickly", command_replies[0])

        waiting = self._session(state="awaiting_photo", external_id="9008")
        replies = core.handle_incoming(channel="telegram", external_id="9008")
        waiting.refresh_from_db()
        self.assertEqual(waiting.state, "awaiting_photo")
        self.assertTrue(any("waiting for a photo" in reply for reply in replies))

    @patch("reports.channels.telegram.send_message", return_value=True)
    def test_status_change_notifies_linked_telegram_chat(self, send_mock):
        from reports import notifications

        user = User.objects.create_user("tg_status", "", "Pass12345")
        ChannelLink.objects.create(user=user, channel="telegram", external_id=str(self.chat_id))
        report = Report.objects.create(
            citizen=user,
            title="Pothole",
            description="Deep pothole",
            category="road",
            latitude=26.85,
            longitude=80.95,
        )
        with self.assertLogs("reports.notifications", level="INFO") as logs:
            notifications.notify_status_change(report)
        send_mock.assert_called_once()
        chat_id, text = send_mock.call_args.args
        self.assertEqual(str(chat_id), str(self.chat_id))
        self.assertIn(f"Report #{report.id}", text)
        self.assertIn("was received and is waiting for review", text)
        self.assertIn(f"/reports/{report.id}/", text)
        self.assertTrue(any("ok: true" in line for line in logs.output))

    @patch("reports.channels.telegram.send_message")
    def test_status_change_skips_telegram_without_link_or_feature(self, send_mock):
        from reports import notifications

        user = User.objects.create_user("tg_unlinked", "", "Pass12345")
        report = Report.objects.create(
            citizen=user,
            title="Pothole",
            description="Deep pothole",
            category="road",
            latitude=26.85,
            longitude=80.95,
        )
        notifications.notify_status_change(report)
        send_mock.assert_not_called()

        ChannelLink.objects.create(user=user, channel="telegram", external_id=str(self.chat_id))
        with override_settings(AI_FEATURES={"CHANNELS": False}):
            notifications.notify_status_change(report)
        send_mock.assert_not_called()

    def test_choose_category_rejects_unknown(self):
        session = self._session(state="choose_category", external_id="9009")
        replies = core.handle_incoming(channel="telegram", external_id="9009", text="not-a-category")
        session.refresh_from_db()
        self.assertEqual(session.state, "choose_category")
        self.assertIn("didn't recognize that category", replies[0])

    def test_checker_outage_can_submit_photo_for_review(self):
        self._link()
        session = self._session(
            state="awaiting_location",
            external_id=str(self.chat_id),
            draft={
                "photo_b64": base64.b64encode(self.jpeg).decode("ascii"),
                "image_check": "error",
                "description": "Damaged drain",
                "state": "UP",
                "latitude": 26.4499,
                "longitude": 80.3319,
            },
        )
        with patch("reports.ai.quick_draft.generate_quick_draft") as checker:
            core._handle_awaiting_location(session, "continue", None)
            session.refresh_from_db()
            self.assertEqual(session.state, "summary")
            replies = core._handle_confirm(session)
            checker.assert_not_called()
        report = Report.objects.get()
        self.assertEqual(report.photo_check_status, "pending")
        self.assertTrue(report.image)
        self.assertFalse(report.public_image)
        self.assertIn("Photo check pending", replies[0])

    def test_confirm_edge_cases(self):
        session = self._session(
            state="summary",
            draft={"photo_b64": base64.b64encode(self.jpeg).decode("ascii")},
            external_id=str(self.chat_id),
        )
        replies = core._handle_confirm(session)
        self.assertIn("link your account", replies[0])

        self._link()
        session.state = "summary"
        session.draft = {}
        session.save(update_fields=["state", "draft"])
        self.assertIn("no photo saved", core._handle_confirm(session)[0])

        session.draft = {"photo_b64": "abc"}
        session.save(update_fields=["draft"])
        self.assertIn("couldn't read the photo", core._handle_confirm(session)[0])

        session.draft = {"photo_b64": base64.b64encode(b"not an image").decode("ascii")}
        session.save(update_fields=["draft"])
        self.assertIn("couldn't use that photo", core._handle_confirm(session)[0])

    def test_quick_draft_exception_without_photo_still_shows_summary(self):
        session = self._session(draft={"description": "Broken pipe"})
        with (
            patch("reports.ai.quick_draft.generate_quick_draft", side_effect=RuntimeError("boom")),
            patch(
                "reports.geocode.reverse_geocode",
                return_value=({"success": True, "address": "MG Road"}, 200),
            ),
        ):
            replies = core._handle_awaiting_location(session, None, {"lat": 26.4499, "lng": 80.3319})
        session.refresh_from_db()
        self.assertEqual(session.state, "summary")
        self.assertEqual(session.draft["category"], "other")
        self.assertTrue(any("Problem:" in reply for reply in replies))

    def test_telegram_http_helpers_edge_cases(self):
        self.assertIsNone(telegram.download_photo("", 10))
        self.assertIsNone(telegram.download_photo("file", 6 * 1024 * 1024))
        self.assertFalse(telegram.send_message("", "hello"))

        with patch("reports.channels.telegram.requests") as mocked:
            mocked.get.return_value = FakeResponse({"ok": True, "result": {}})
            self.assertIsNone(telegram.download_photo("file", "not-a-number"))
            self.assertTrue(mocked.get.called)

            mocked.get.side_effect = requests.RequestException("token 123:test-token failed")
            with self.assertLogs("reports.channels.telegram", level="WARNING") as logs:
                self.assertIsNone(telegram.download_photo("file", 10))
            self.assertIn("<bot-token>", logs.output[0])
            self.assertNotIn("123:test-token", logs.output[0])

            mocked.post.side_effect = requests.RequestException("network down")
            with self.assertLogs("reports.channels.telegram", level="WARNING"):
                self.assertFalse(telegram.send_message(self.chat_id, "hello"))

        cache.set(f"ratelimit:telegram:chat:{self.chat_id}", 20, 60)
        self.assertFalse(telegram.check_chat_rate_limit(self.chat_id))
        cache.set(f"ratelimit:report:{self.user.id}", 5, 86400)
        self.assertFalse(telegram.check_user_daily_report_limit(self.user.id))

    def _photo_message(self, **extra):
        return self._message(
            0,
            photo=[{"file_id": "photo-1", "file_size": len(self.jpeg)}],
            **extra,
        )

    def test_every_update_kind_gets_a_reply(self):
        long_text = "x" * 5000
        payloads = [
            self._message(0, text="/start"),
            self._message(0, text="/help"),
            self._message(0, text="/menu"),
            self._message(0, text="/new"),
            self._message(0, text="/cancel"),
            self._message(0, text="/status"),
            self._message(0, text="/status abc"),
            self._message(0, text="/status 999999"),
            self._message(0, text="/myreports"),
            self._message(0, text="hello"),
            self._message(0, text="/unknown"),
            self._message(0, text=""),
            self._message(0, text=long_text),
            self._photo_message(),
            self._message(0, photo=[{"file_id": "big", "file_size": 6 * 1024 * 1024}]),
            self._message(0, location={"latitude": 26.4, "longitude": 80.3}),
            self._message(0, sticker={"file_id": "s"}),
            self._message(0, voice={"file_id": "v"}),
            self._message(0, video={"file_id": "vid"}),
            self._message(0, video_note={"file_id": "vn"}),
            self._message(0, document={"file_id": "d"}),
            self._message(0, contact={"phone_number": "1"}),
            self._message(0, poll={"id": "p"}),
            self._message(0, audio={"file_id": "a"}),
            self._message(0, animation={"file_id": "g"}),
            self._message(0, dice={"emoji": "🎲", "value": 3}),
            {
                "update_id": 0,
                "edited_message": self._message(0, text="/start")["message"],
            },
            self._message(0, text="hello group", chat={"id": -100, "type": "group"}),
            self._message(0, text="forwarded", forward_origin={"type": "user"}),
            self._callback(0, "menu_help"),
            self._callback(0, "no_such_button"),
            {
                "update_id": 0,
                "channel_post": {
                    "message_id": 1,
                    "chat": {"id": -200, "type": "channel"},
                    "text": "post",
                },
            },
        ]
        self.assertGreaterEqual(len(payloads), 25)
        for index, update in enumerate(payloads):
            update["update_id"] = 5000 + index
            ChannelSession.objects.all().delete()
            with patch("reports.channels.telegram.requests") as mocked:
                mocked.post.return_value = FakeResponse({"ok": True})
                mocked.get.return_value = FakeResponse(
                    {"ok": True, "result": {"file_path": "photos/one.jpg"}},
                    content=self.jpeg,
                )
                response = self._post(update)
            self.assertEqual(response.status_code, 200, update)
            sent = [
                call.kwargs["json"].get("text")
                for call in mocked.post.call_args_list
                if "text" in call.kwargs["json"]
            ]
            self.assertTrue(
                any(text and text.strip() for text in sent),
                f"no reply for payload {index}: {update}",
            )

    def test_too_many_photos_gets_a_clear_reply(self):
        photos = [base64.b64encode(self.jpeg).decode("ascii")] * messages.MAX_REPORT_PHOTOS
        session = self._session(
            state="awaiting_photo",
            draft={"photos_b64": photos, "language": "en"},
            external_id="9030",
        )
        replies = core._handle_awaiting_photo(session, None, self.jpeg)
        self.assertIn("up to 6 photos", replies[0])
        session.refresh_from_db()
        self.assertEqual(len(session.draft["photos_b64"]), messages.MAX_REPORT_PHOTOS)

    def test_processing_exception_sends_generic_error_with_try_again(self):
        with (
            patch(
                "reports.channels.webhook.process_webhook_update",
                side_effect=RuntimeError("boom 123:test-token"),
            ),
            patch("reports.channels.telegram.requests") as mocked,
            self.assertLogs("reports.channels.webhook", level="ERROR") as logs,
        ):
            mocked.post.return_value = FakeResponse({"ok": True})
            response = self._post(self._message(77, text="/start"))

        self.assertEqual(response.status_code, 200)
        sent = [call.kwargs["json"] for call in mocked.post.call_args_list if "text" in call.kwargs["json"]]
        error = next(item for item in sent if "Something went wrong on my side" in item["text"])
        labels = [button["text"] for row in error["reply_markup"]["inline_keyboard"] for button in row]
        self.assertEqual(labels, ["Retry", "Cancel"])
        logged = " ".join(logs.output)
        self.assertIn("<bot-token>", logged)
        self.assertNotIn("123:test-token", logged)

    def test_photo_placeholder_is_edited_instead_of_sent_twice(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True, "result": {"message_id": 99}})
            mocked.get.return_value = FakeResponse(
                {"ok": True, "result": {"file_path": "photos/one.jpg"}},
                content=self.jpeg,
            )
            self._post(self._message(78, text="/new"))
            self._post(self._photo_message())
        methods = [call.args[0].rsplit("/", 1)[-1] for call in mocked.post.call_args_list]
        self.assertIn("sendMessage", methods)
        self.assertIn("editMessageText", methods)


class BotCopyTests(SimpleTestCase):
    """All bot copy lives in messages.py and reads like one friendly message."""

    @staticmethod
    def _labels(value):
        keyboard = getattr(value, "keyboard", None) or []
        return [label for row in keyboard for label, _data in row]

    def test_button_sets_match_the_rules_exactly(self):
        summary = messages.summary_replies(
            {
                "title": "Pothole",
                "description": "Deep pothole",
                "category": "road",
                "location_text": "MG Road",
                "state": "KA",
                "hazards": [],
            }
        )
        cases = [
            ("start", messages.welcome(True), ["Report a problem", "My reports", "Help"]),
            ("menu", messages.menu(), ["Report a problem", "My reports", "Help"]),
            ("help", messages.help_text(), ["Report a problem", "My reports", "Help"]),
            ("unknown", messages.unknown_command(), ["Report a problem", "My reports", "Help"]),
            ("waiting for photo", messages.waiting_for_photo(), ["Cancel"]),
            ("waiting for location", messages.ask_location(), ["Share my location", "Cancel"]),
            (
                "address suggestions",
                messages.address_suggestions(["A road", "B road"]),
                ["A road", "B road", "None of these", "Cancel"],
            ),
            ("summary", summary, ["Submit", "Edit category", "Cancel"]),
            ("temporary failure", messages.photo_error_retry(), ["Retry", "Cancel"]),
            (
                "after submit",
                messages.report_submitted(7, "Road Damage", "High"),
                ["View status", "Add another photo", "New report"],
            ),
            ("after cancel", messages.cancel(), ["Report a problem"]),
            ("progress", messages.photo_checking(), []),
            ("wrong photo", messages.photo_mismatch(), ["Cancel"]),
            (
                "wrong input in report",
                messages.location_skip(),
                ["Share my location", "Cancel"],
            ),
        ]
        for name, value, expected in cases:
            self.assertNotIsInstance(value, list, name)
            self.assertEqual(self._labels(value), expected, name)

    def test_required_base_wording_is_exact(self):
        self.assertEqual(messages.PHOTO_RECEIVED_TEXT, "Got your photo. Checking it now...")
        self.assertEqual(
            messages.NOT_CIVIC_PROBLEM_TEXT,
            "This photo doesn't seem to show a civic problem, like a pothole, garbage, "
            "a broken streetlight, or a water leak. Please send a clear photo of the issue.",
        )
        self.assertEqual(
            messages.PHOTO_CHECK_FAILED_TEXT,
            "I couldn't check your photo just now. Nothing is lost. Tap Retry, or send another photo.",
        )
        self.assertEqual(
            messages.ASK_LOCATION_TEXT,
            "Where is this? Tap the paperclip, choose Location, and send a pin. Or type the street address.",
        )
        self.assertEqual(
            messages.LOCATION_NOT_FOUND_TEXT,
            "I couldn't find that address. Please send a location pin, or type the street, area, and city.",
        )
        self.assertEqual(
            messages.NOT_LINKED_TEXT,
            "To report a problem, link your account first: open the website, go to "
            "Profile, and tap Connect Telegram.",
        )
        self.assertEqual(
            messages.GENERIC_ERROR_TEXT,
            "Something went wrong on my side. Nothing was lost. Please try again in a moment.",
        )
        self.assertEqual(
            messages.WATCHDOG_TEXT,
            "This is taking longer than usual. I'm still working on it.",
        )
        submitted = str(messages.report_submitted(7, "Road Damage", "High"))
        self.assertIn("Report #7 submitted. Category: Road Damage. Priority: High.", submitted)
        self.assertIn("/status 7", submitted)

    def test_every_situation_has_a_message(self):
        required = {
            "welcome",
            "menu",
            "help",
            "ask_location",
            "photo_mismatch",
            "photo_error_retry",
            "address_not_found",
            "not_linked",
            "report_submitted",
            "unsupported_sticker",
            "unsupported_voice",
            "empty_message",
            "unknown_command",
            "unknown_callback",
            "generic_error",
            "watchdog",
            "resolution_confirmed",
            "resolution_reopened",
        }
        self.assertTrue(required.issubset(messages.SITUATIONS))
        for name, factory in messages.SITUATIONS.items():
            value = factory()
            self.assertIsInstance(value, str, name)
            self.assertNotIsInstance(value, list, name)
            self.assertTrue(str(value).strip(), name)

    def test_bot_copy_avoids_technical_words(self):
        forbidden = ("ai", "draft", "session", "gateway")
        for name, factory in messages.SITUATIONS.items():
            text = str(factory()).lower()
            words = set(re.findall(r"[a-z]+", text))
            self.assertFalse(words & set(forbidden), f"{name} uses a technical word")

    def test_no_situation_repeats_the_same_sentence(self):
        for name, factory in messages.SITUATIONS.items():
            text = str(factory())
            sentences = [
                sentence.strip().lower()
                for sentence in re.split(r"(?<=[.!?])\s+|\n+", text)
                if sentence.strip()
            ]
            repeated = {sentence for sentence in sentences if sentences.count(sentence) > 1}
            self.assertFalse(repeated, f"{name} repeats {repeated}")

    def test_core_returns_no_inline_bot_text(self):
        tree = ast.parse(Path(core.__file__).read_text(encoding="utf-8"))
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Return) or node.value is None:
                continue
            values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    if value.value.strip():
                        offenders.append(value.value)
        self.assertEqual(offenders, [])

    def test_watchdog_sends_once_within_twenty_seconds(self):
        class FakeTimer:
            daemon = False

            def __init__(self, seconds, function):
                self.seconds = seconds
                self.function = function
                self.cancelled = False

            def start(self):
                self.started = True

            def cancel(self):
                self.cancelled = True

        sent = []
        watchdog = webhook.UpdateWatchdog(
            123,
            send=lambda chat_id, text: sent.append((chat_id, text)),
            timer_factory=FakeTimer,
        )
        watchdog.start()
        self.assertEqual(watchdog._timer.seconds, 20)
        watchdog._timer.function()
        watchdog._timer.function()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 123)
        self.assertIn("taking longer than usual", sent[0][1])
        watchdog.cancel()
        self.assertTrue(watchdog._timer.cancelled)

        sent.clear()
        quiet = webhook.UpdateWatchdog(
            123,
            send=lambda chat_id, text: sent.append((chat_id, text)),
            timer_factory=FakeTimer,
        )
        quiet.start()
        quiet.mark_sent()
        quiet._timer.function()
        self.assertEqual(sent, [])


class ChannelHelperTests(SimpleTestCase):
    def test_channel_adapter_interface_methods_are_abstract(self):
        adapter = ChannelAdapter()
        with self.assertRaises(NotImplementedError):
            adapter.send_text(ChannelSendTextInput(external_id="1", text="hi"))
        with self.assertRaises(NotImplementedError):
            adapter.send_buttons(ChannelSendButtonsInput(external_id="1", text="hi", buttons=["Yes|yes"]))
        with self.assertRaises(NotImplementedError):
            adapter.download_photo(ChannelDownloadPhotoInput(file_id="f", file_size=1))

    @override_settings(TELEGRAM_BOT_TOKEN="123:test-token")
    def test_telegram_interaction_helpers(self):
        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            self.assertTrue(telegram.send_chat_action(99))
            self.assertTrue(telegram.answer_callback_query("cb-1", "hi"))
            self.assertTrue(telegram.edit_message_reply_markup(99, 5))
            self.assertTrue(telegram.set_my_commands([("start", "Start")]))
            methods = [call.args[0].rsplit("/", 1)[-1] for call in mocked.post.call_args_list]
            self.assertEqual(
                methods,
                [
                    "sendChatAction",
                    "answerCallbackQuery",
                    "editMessageReplyMarkup",
                    "setMyCommands",
                ],
            )
            self.assertEqual(
                mocked.post.call_args_list[2].kwargs["json"]["reply_markup"],
                {"inline_keyboard": []},
            )

            mocked.post.side_effect = requests.RequestException("down")
            self.assertFalse(telegram.send_chat_action(99))
            self.assertFalse(telegram.answer_callback_query("cb-1"))
            self.assertFalse(telegram.edit_message_reply_markup(99, 5))
            self.assertFalse(telegram.set_my_commands([("start", "Start")]))

    def test_scrub_token_and_extract_update_id(self):
        with override_settings(TELEGRAM_BOT_TOKEN="123:secret-token"):
            self.assertEqual(telegram.scrub_token("bad 123:secret-token here"), "bad <bot-token> here")
        with override_settings(TELEGRAM_BOT_TOKEN=""):
            self.assertEqual(telegram.scrub_token("plain"), "plain")
        self.assertEqual(telegram.extract_update_id({"update_id": 7}), 7)
        self.assertIsNone(telegram.extract_update_id("not-a-dict"))

    @override_settings(TELEGRAM_BOT_TOKEN="123:test-token")
    def test_telegram_adapter_delegates_to_http_and_interface(self):
        adapter = TelegramAdapter()
        self.assertEqual(adapter.name, "telegram")
        self.assertIs(adapter._get_channel_adapter(), ChannelAdapter)

        with patch("reports.channels.telegram.requests") as mocked:
            mocked.post.return_value = FakeResponse({"ok": True})
            adapter.send_text({"external_id": "99", "text": "Hello"})
            first_call = mocked.post.call_args_list[0]
            self.assertEqual(first_call.kwargs["json"], {"chat_id": "99", "text": "Hello"})

            adapter.send_buttons({"external_id": "99", "text": "Pick", "buttons": ["Yes|yes", "No|no"]})
            second_text = mocked.post.call_args_list[1].kwargs["json"]["text"]
            self.assertIn("Buttons: Yes|yes | No|no", second_text)

            adapter.send_buttons({"external_id": "99", "text": "Plain", "buttons": []})
            third_text = mocked.post.call_args_list[2].kwargs["json"]["text"]
            self.assertEqual(third_text, "Plain")

            mocked.get.side_effect = [
                FakeResponse({"ok": True, "result": {"file_path": "photos/a.jpg"}}),
                FakeResponse(content=b"jpeg-bytes"),
            ]
            self.assertEqual(adapter.download_photo({"file_id": "f1", "file_size": 10}), b"jpeg-bytes")
            mocked.post.side_effect = requests.RequestException("down")
            with self.assertLogs("reports.channels.telegram", level="WARNING"):
                adapter.send_text({"external_id": "99", "text": "fail"})
