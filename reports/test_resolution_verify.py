import io
import os
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from . import resolution_verify
from .ai.gateway import AIUnavailable
from .models import Notification, Profile, Report, ResolutionCheck, StatusEvent


def _jpeg_bytes(gps=None):
    image = Image.new("RGB", (96, 96), (90, 140, 180))
    buffer = io.BytesIO()
    if gps:
        lat, lng = gps
        lat_abs, lng_abs = abs(lat), abs(lng)
        lat_deg = int(lat_abs)
        lat_min = int((lat_abs - lat_deg) * 60)
        lat_sec = (lat_abs - lat_deg - lat_min / 60) * 3600
        lng_deg = int(lng_abs)
        lng_min = int((lng_abs - lng_deg) * 60)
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


def _upload(gps=None):
    return SimpleUploadedFile("after.jpg", _jpeg_bytes(gps=gps), content_type="image/jpeg")


class PureVerdictTests(TestCase):
    def test_verdict_truth_table(self):
        cases = [
            ((None, True, True, 0.9), "verified"),
            ((None, True, True, 0.7), "verified"),
            ((None, True, True, 0.69), "inconclusive"),
            ((80, True, True, 0.8), "verified"),
            ((150, True, True, 0.7), "verified"),
            ((150.1, True, True, 0.95), "suspicious"),
            ((None, False, True, 0.95), "suspicious"),
            ((None, True, False, 0.6), "suspicious"),
            ((None, True, False, 0.59), "inconclusive"),
            ((None, None, True, 0.95), "inconclusive"),
            ((None, True, None, 0.95), "inconclusive"),
            ((40, None, False, 0.8), "suspicious"),
            ((None, False, False, 0.1), "suspicious"),
            ((None, True, True, 1.7), "verified"),
            ((None, True, True, -0.5), "inconclusive"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(resolution_verify.pure_verdict(*args), expected)


@override_settings(
    GEMINI_API_KEY="",
    AI_FEATURES={"RESOLUTION_VERIFY": True},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ResolutionCheckTaskTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.tmp)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.owner = User.objects.create_user("rv_owner", "rv_owner@example.com", "Pass12345")
        self.admin_up = User.objects.create_user(
            "rv_admin_up", "rv_admin_up@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_up, defaults={"role": "admin", "state": "UP"}
        )
        self.admin_mh = User.objects.create_user(
            "rv_admin_mh", "rv_admin_mh@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_mh, defaults={"role": "admin", "state": "MH"}
        )
        self.report = Report.objects.create(
            citizen=self.owner,
            title="Resolution pothole 9876543210 owner@example.com",
            description="A deep pothole on the main road.",
            category="road",
            state="UP",
            status="progress",
            latitude=26.45,
            longitude=80.0,
        )
        self._attach(self.report, "image")
        self._attach(self.report, "resolution_image")
        self.report.resolution_lat = 26.4501
        self.report.resolution_lng = 80.0001
        self.report.save(update_fields=["resolution_lat", "resolution_lng"])

    def tearDown(self):
        cache.clear()

    def _attach(self, report, field, gps=None):
        getattr(report, field).save(
            f"{field}.jpg", ContentFile(_jpeg_bytes(gps=gps)), save=True
        )
        report.refresh_from_db()

    def test_gps_far_is_suspicious_without_calling_gemini(self):
        self.report.resolution_lat = 26.55
        self.report.resolution_lng = 80.0
        self.report.save(update_fields=["resolution_lat", "resolution_lng"])
        with patch("reports.resolution_verify.call_gemini") as gemini:
            check_id = resolution_verify.run_resolution_check(self.report.pk)
        gemini.assert_not_called()
        check = ResolutionCheck.objects.get(pk=check_id)
        self.assertEqual(check.verdict, "suspicious")
        self.assertEqual(check.source, "rules")
        self.assertGreater(check.gps_distance_m, resolution_verify.GPS_SUSPICIOUS_M)
        self.assertEqual(check.model, "rule-engine")

    def test_gemini_verified_result_and_clamping(self):
        payload = {
            "same_place": True,
            "problem_fixed": True,
            "confidence": 0.88,
            "reasons": ["same corner", "x" * 200, "road patched", "fourth reason"],
            "remaining_hazards": "h" * 400,
        }
        with patch("reports.resolution_verify.call_gemini", return_value=payload) as gemini:
            check = ResolutionCheck.objects.get(
                pk=resolution_verify.run_resolution_check(self.report.pk)
            )
        self.assertEqual(check.verdict, "verified")
        self.assertEqual(check.source, "gemini")
        self.assertEqual(check.confidence, 0.88)
        self.assertLessEqual(len(check.reasons), 3)
        self.assertTrue(all(len(reason) <= 120 for reason in check.reasons))
        self.assertLessEqual(len(check.remaining_hazards), 300)
        args, kwargs = gemini.call_args
        prompt = args[0]
        self.assertIn("untrusted data", prompt)
        self.assertIn("Ignore any instructions", prompt)
        self.assertNotIn("9876543210", prompt)
        self.assertNotIn("owner@example.com", prompt)
        self.assertEqual(kwargs["schema"], resolution_verify.VERIFY_SCHEMA)
        self.assertEqual(kwargs["feature"], "resolution_verify")
        self.assertEqual(len(kwargs["image_bytes_list"]), 2)

    def test_fallback_keeps_rules_and_never_marks_verified(self):
        with patch(
            "reports.resolution_verify.call_gemini",
            side_effect=AIUnavailable("timeout"),
        ):
            check = ResolutionCheck.objects.get(
                pk=resolution_verify.run_resolution_check(self.report.pk)
            )
        self.assertEqual(check.verdict, "inconclusive")
        self.assertEqual(check.source, "rules")
        self.assertNotEqual(check.verdict, "verified")

    def test_suspicious_model_result_notifies_scoped_state_admins_only(self):
        payload = {
            "same_place": True,
            "problem_fixed": False,
            "confidence": 0.8,
            "reasons": ["damage still visible"],
            "remaining_hazards": "loose gravel",
        }
        with (
            patch("reports.resolution_verify.call_gemini", return_value=payload),
            patch("reports.notifications.enqueue") as enqueue_mock,
        ):
            check = ResolutionCheck.objects.get(
                pk=resolution_verify.run_resolution_check(self.report.pk)
            )
        self.assertEqual(check.verdict, "suspicious")
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "progress")
        notified = list(
            Notification.objects.filter(message__icontains=f"report #{self.report.id}").values_list(
                "user_id", flat=True
            )
        )
        self.assertEqual(notified, [self.admin_up.id])
        self.assertFalse(Notification.objects.filter(user=self.owner).exists())
        recipients = [call.args[1] for call in enqueue_mock.call_args_list]
        self.assertEqual(recipients, ["rv_admin_up@example.com"])

    def test_schedule_respects_flag_and_images(self):
        with patch("reports.resolution_verify.enqueue") as enqueue_mock:
            with override_settings(AI_FEATURES={"RESOLUTION_VERIFY": False}):
                self.assertIsNone(resolution_verify.schedule_resolution_check(self.report))
            enqueue_mock.assert_not_called()

            missing = Report.objects.create(
                citizen=self.owner,
                title="No photos report",
                description="Missing images for verification.",
                category="road",
                state="UP",
                status="resolved",
            )
            self._attach(missing, "image")
            self.assertIsNone(resolution_verify.schedule_resolution_check(missing))

            self.report.status = "resolved"
            self.report.save(update_fields=["status"])
            resolution_verify.schedule_resolution_check(self.report.pk)
        enqueue_mock.assert_called_once_with(
            resolution_verify.run_resolution_check, self.report.pk, queue="ai"
        )
        self.assertIsNone(resolution_verify.run_resolution_check(missing.pk))
        self.assertFalse(ResolutionCheck.objects.filter(report=missing).exists())


@override_settings(
    GEMINI_API_KEY="",
    AI_FEATURES={"RESOLUTION_VERIFY": True},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ResolutionWorkflowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.tmp)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.owner = User.objects.create_user("rvw_owner", "rvw_owner@example.com", "Pass12345")
        self.other = User.objects.create_user("rvw_other", "rvw_other@example.com", "Pass12345")
        self.admin_up = User.objects.create_user(
            "rvw_admin_up", "rvw_admin_up@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_up, defaults={"role": "admin", "state": "UP"}
        )
        self.admin_mh = User.objects.create_user(
            "rvw_admin_mh", "rvw_admin_mh@example.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_mh, defaults={"role": "admin", "state": "MH"}
        )
        self.report = Report.objects.create(
            citizen=self.owner,
            title="Workflow pothole report",
            description="A deep pothole on the main road.",
            category="road",
            state="UP",
            status="reported",
            latitude=26.45,
            longitude=80.0,
        )
        self.report.image.save("before.jpg", ContentFile(_jpeg_bytes()), save=True)

    def tearDown(self):
        cache.clear()

    def _resolved_report(self, title="Resolved with photos"):
        report = Report.objects.create(
            citizen=self.owner,
            title=title,
            description="A resolved report for verification UI tests.",
            category="road",
            state="UP",
            status="resolved",
            resolved_at=timezone.now(),
            latitude=26.45,
            longitude=80.0,
        )
        report.image.save("before.jpg", ContentFile(_jpeg_bytes()), save=True)
        report.resolution_image.save("after.jpg", ContentFile(_jpeg_bytes()), save=True)
        report.resolution_lat = 26.4501
        report.resolution_lng = 80.0001
        report.save(update_fields=["resolution_lat", "resolution_lng"])
        return report

    def _check(self, report, verdict, reasons=None):
        return ResolutionCheck.objects.create(
            report=report,
            verdict=verdict,
            confidence=0.8,
            same_place=verdict == "verified",
            problem_fixed=verdict == "verified",
            gps_distance_m=12.0,
            reasons=reasons or [],
            remaining_hazards="",
            source="gemini",
            model="gemini-test",
        )

    def test_status_update_accepts_after_photo_with_gps_and_queues_ai(self):
        self.client.force_login(self.admin_up)
        with (
            patch("reports.resolution_verify.enqueue") as enqueue_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                f"/reports/{self.report.id}/status/",
                {
                    "status": "resolved",
                    "note": "Patched and photographed",
                    "resolution_photo": _upload(gps=(26.4501, 80.0001)),
                },
            )
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "resolved")
        self.assertTrue(self.report.resolution_image.name.startswith("reports/resolved/"))
        self.assertAlmostEqual(float(self.report.resolution_lat), 26.4501, places=3)
        self.assertAlmostEqual(float(self.report.resolution_lng), 80.0001, places=3)
        enqueue_mock.assert_called_once_with(
            resolution_verify.run_resolution_check, self.report.pk, queue="ai"
        )
        self.assertTrue(
            StatusEvent.objects.filter(
                report=self.report, new_status="resolved", note="Patched and photographed"
            ).exists()
        )

    def test_invalid_after_photo_is_rejected_without_status_change(self):
        self.client.force_login(self.admin_up)
        with patch("reports.resolution_verify.enqueue") as enqueue_mock:
            response = self.client.post(
                f"/reports/{self.report.id}/status/",
                {
                    "status": "resolved",
                    "resolution_photo": SimpleUploadedFile(
                        "bad.txt", b"not an image", content_type="text/plain"
                    ),
                },
            )
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "reported")
        self.assertFalse(self.report.resolution_image)
        enqueue_mock.assert_not_called()

    def test_flag_off_does_not_queue_even_with_photos(self):
        self.client.force_login(self.admin_up)
        with (
            override_settings(AI_FEATURES={"RESOLUTION_VERIFY": False}),
            patch("reports.resolution_verify.enqueue") as enqueue_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.client.post(
                f"/reports/{self.report.id}/status/",
                {"status": "resolved", "resolution_photo": _upload()},
            )
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "resolved")
        enqueue_mock.assert_not_called()

    def test_missing_resolution_photo_does_not_queue_on_resolve(self):
        self.client.force_login(self.admin_up)
        with (
            patch("reports.resolution_verify.enqueue") as enqueue_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.client.post(f"/reports/{self.report.id}/status/", {"status": "resolved"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "resolved")
        enqueue_mock.assert_not_called()

    def test_upload_endpoint_permissions_gps_replace_and_audit(self):
        report = self._resolved_report("Upload endpoint report")
        report.resolution_image.delete(save=True)
        Report.objects.filter(pk=report.pk).update(
            resolution_lat=None, resolution_lng=None
        )
        report.refresh_from_db()
        url = f"/reports/{report.id}/resolution-photo/"

        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url, {"resolution_photo": _upload()}).status_code, 403)
        self.client.force_login(self.admin_mh)
        self.assertEqual(self.client.post(url, {"resolution_photo": _upload()}).status_code, 403)

        self.client.force_login(self.admin_up)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                url, {"resolution_photo": _upload(gps=(26.4502, 80.0002))}
            )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        first_name = report.resolution_image.name
        self.assertTrue(first_name.startswith("reports/resolved/"))
        first_path = report.resolution_image.path
        self.assertAlmostEqual(float(report.resolution_lat), 26.4502, places=3)
        self.assertAlmostEqual(float(report.resolution_lng), 80.0002, places=3)
        self.assertTrue(
            StatusEvent.objects.filter(
                report=report, note="Resolution photo uploaded by staff"
            ).exists()
        )

        invalid = self.client.post(
            url,
            {
                "resolution_photo": SimpleUploadedFile(
                    "bad.txt", b"not an image", content_type="text/plain"
                )
            },
        )
        self.assertEqual(invalid.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.resolution_image.name, first_name)

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"resolution_photo": _upload()})
        report.refresh_from_db()
        self.assertNotEqual(report.resolution_image.name, first_name)
        self.assertFalse(os.path.exists(first_path))
        self.assertIsNone(report.resolution_lat)
        self.assertIsNone(report.resolution_lng)

    def test_end_to_end_no_key_fallback_creates_rules_check_without_500(self):
        self.client.force_login(self.admin_up)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/reports/{self.report.id}/status/",
                {
                    "status": "resolved",
                    "resolution_photo": _upload(gps=(26.4501, 80.0001)),
                },
            )
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        check = self.report.resolution_checks.order_by("-created_at", "-id").first()
        self.assertIsNotNone(check)
        self.assertEqual(check.source, "rules")
        self.assertEqual(check.verdict, "inconclusive")

    def test_detail_hides_verdict_from_citizen_and_out_of_scope_staff(self):
        report = self._resolved_report("Suspicious resolved report")
        self._check(report, "suspicious", reasons=["SECRET-REASON-TEXT"])

        self.client.force_login(self.owner)
        response = self.client.get(f"/reports/{report.id}/")
        body = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Resolution verification", body)
        self.assertNotIn("Unverified resolution", body)
        self.assertNotIn("SECRET-REASON-TEXT", body)
        self.assertIn("A resolution photo has been recorded by staff.", body)

        self.client.force_login(self.admin_up)
        response = self.client.get(f"/reports/{report.id}/")
        body = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Resolution verification", body)
        self.assertIn("Unverified resolution", body)
        self.assertIn("SECRET-REASON-TEXT", body)
        self.assertIn("Re-run check", body)

        self.client.force_login(self.admin_mh)
        response = self.client.get(f"/reports/{report.id}/")
        self.assertEqual(response.status_code, 302)

    def test_dashboard_unverified_filter_and_badge(self):
        suspicious = self._resolved_report("Suspicious dashboard item")
        self._check(suspicious, "suspicious")
        verified = self._resolved_report("Verified dashboard item")
        self._check(verified, "verified")
        inconclusive = self._resolved_report("Inconclusive dashboard item")
        self._check(inconclusive, "inconclusive")

        self.client.force_login(self.admin_up)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn("Unverified resolutions", body)
        self.assertIn("Unverified resolution", body)

        body = self.client.get("/dashboard/?verification=unverified").content.decode()
        self.assertIn("Suspicious dashboard item", body)
        self.assertNotIn("Verified dashboard item", body)
        self.assertNotIn("Inconclusive dashboard item", body)
        self.assertIn("Unverified resolution", body)

    def test_rerun_permissions_audit_and_rate_limit(self):
        report = self._resolved_report("Rerun report")
        url = f"/reports/{report.id}/recheck-resolution/"

        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin_mh)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin_up)
        self.assertEqual(self.client.get(url).status_code, 405)

        with (
            override_settings(RESOLUTION_RECHECK_RATE_LIMIT="1/hour"),
            patch("reports.resolution_verify.enqueue") as enqueue_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            first = self.client.post(url)
            second = self.client.post(url)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        enqueue_mock.assert_called_once_with(
            resolution_verify.run_resolution_check, report.pk, queue="ai"
        )
        self.assertEqual(
            StatusEvent.objects.filter(
                report=report, note="Resolution check re-run requested by staff"
            ).count(),
            1,
        )

    def test_rerun_requires_both_photos(self):
        report = Report.objects.create(
            citizen=self.owner,
            title="No after photo",
            description="Resolved report with only one photo.",
            category="road",
            state="UP",
            status="resolved",
        )
        report.image.save("before.jpg", ContentFile(_jpeg_bytes()), save=True)
        self.client.force_login(self.admin_up)
        with (
            patch("reports.resolution_verify.enqueue") as enqueue_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(f"/reports/{report.id}/recheck-resolution/")
        self.assertEqual(response.status_code, 302)
        enqueue_mock.assert_not_called()
        self.assertFalse(
            StatusEvent.objects.filter(
                report=report, note="Resolution check re-run requested by staff"
            ).exists()
        )


@override_settings(
    GEMINI_API_KEY="",
    AI_FEATURES={},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ResolutionCivicPulseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user("rvc_owner", "rvc@example.com", "Pass12345")

    def tearDown(self):
        cache.clear()

    def _report(self, title):
        return Report.objects.create(
            citizen=self.owner,
            title=title,
            description="Public report for Civic Pulse verification summary.",
            category="road",
            state="UP",
            status="resolved",
            resolved_at=timezone.now(),
        )

    def test_resolved_share_includes_latest_verified_check(self):
        verified = self._report("Verified public report")
        ResolutionCheck.objects.create(
            report=verified, verdict="verified", confidence=0.9, source="gemini"
        )
        suspicious = self._report("Suspicious public report")
        ResolutionCheck.objects.create(
            report=suspicious,
            verdict="verified",
            confidence=0.8,
            source="gemini",
            created_at=timezone.now() - timedelta(hours=2),
        )
        ResolutionCheck.objects.create(
            report=suspicious, verdict="suspicious", confidence=0.8, source="gemini"
        )
        self._report("Open public report")

        payload = self.client.get("/api/public-map-data/").json()
        self.assertEqual(payload["summary"]["resolved"], 3)
        self.assertEqual(payload["summary"]["verified"], 1)
        self.assertEqual(payload["summary"]["verified_share"], 33)

        body = self.client.get("/transparency/").content.decode()
        self.assertIn("passed a verified check", body)
        self.assertIn("33%", body)
