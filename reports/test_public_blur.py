import io
import os
import shutil
import tempfile
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.http import Http404
from django.test import RequestFactory, TestCase, override_settings
from PIL import Image, ImageChops, ImageStat

from civicconnect.urls import serve_media

from . import privacy_blur
from .ai.gateway import AIUnavailable
from .models import Profile, Report, StatusEvent


def _pattern_image(width=640, height=480, with_exif=False):
    image = Image.new("RGB", (width, height), (180, 200, 210))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            in_detail = (
                width * 0.2 <= x <= width * 0.6 and height * 0.2 <= y <= height * 0.6
            )
            if in_detail:
                pixels[x, y] = (
                    ((x // 3) * 53 + (y // 2) * 29) % 256,
                    ((x // 2) * 31 + (y // 3) * 71) % 256,
                    ((x + y) // 2 * 17) % 256,
                )
            else:
                pixels[x, y] = (
                    (x * 180) // max(1, width),
                    (y * 160) // max(1, height),
                    140,
                )
    buffer = io.BytesIO()
    if with_exif:
        exif = Image.Exif()
        exif[271] = "TestCameraMaker"
        exif[272] = "TestCameraModel"
        image.save(buffer, format="JPEG", quality=92, exif=exif)
    else:
        image.save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()


def _single_face_box():
    return {"boxes": [{"x1": 0.25, "y1": 0.25, "x2": 0.5, "y2": 0.5, "kind": "face"}]}


def _mean_diff(box_a, box_b, crop):
    diff = ImageChops.difference(box_a.crop(crop), box_b.crop(crop))
    return sum(ImageStat.Stat(diff).mean) / 3.0


@override_settings(GEMINI_API_KEY="", AI_FEATURES={"PUBLIC_BLUR": True})
class PublicPhotoBlurTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.mkdtemp()
        self.media_override = override_settings(MEDIA_ROOT=self.tmp)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self.owner = User.objects.create_user("blur_owner", "bo@e.com", "Pass12345")
        self.other = User.objects.create_user("blur_other", "bx@e.com", "Pass12345")
        self.admin_up = User.objects.create_user(
            "blur_admin_up", "bau@e.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_up, defaults={"role": "admin", "state": "UP"}
        )
        self.admin_mh = User.objects.create_user(
            "blur_admin_mh", "bam@e.com", "Pass12345", is_staff=True
        )
        Profile.objects.update_or_create(
            user=self.admin_mh, defaults={"role": "admin", "state": "MH"}
        )
        self.report = self._make_report()

    def tearDown(self):
        cache.clear()

    def _make_report(self, title="Blur test pothole"):
        return Report.objects.create(
            citizen=self.owner,
            title=title,
            description="A pothole used for the public blur tests.",
            category="road",
            state="UP",
            latitude=26.4499,
            longitude=80.3319,
        )

    def _attach_image(self, report, width=640, height=480, with_exif=False):
        data = _pattern_image(width=width, height=height, with_exif=with_exif)
        report.image.save("source.jpg", ContentFile(data), save=True)
        report.refresh_from_db()
        return data

    def _public_bytes(self, report):
        report.refresh_from_db()
        with report.public_image.open("rb") as handle:
            return handle.read()

    def test_build_blurs_inside_box_and_leaves_outside_similar(self):
        original_bytes = self._attach_image(self.report)
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "ready")
        self.assertEqual(self.report.blur_count, 1)
        self.assertTrue(self.report.public_image.name.startswith("public/"))

        original = Image.open(io.BytesIO(original_bytes)).convert("RGB")
        public = Image.open(io.BytesIO(self._public_bytes(self.report))).convert("RGB")
        inside = _mean_diff(original, public, (180, 140, 300, 220))
        outside = _mean_diff(original, public, (460, 320, 610, 450))
        self.assertGreater(inside, 12)
        self.assertGreater(inside, outside * 3)

    def test_large_image_is_downscaled_and_boxes_clamped(self):
        original_bytes = self._attach_image(self.report, width=1600, height=1000)
        out_of_range = {
            "boxes": [
                {"x1": -2, "y1": -1, "x2": 3, "y2": 4, "kind": "number_plate"},
                {"x1": 0.2, "y1": 0.2, "x2": 0.4, "y2": 0.4, "kind": "not-a-kind"},
            ]
        }
        with (
            patch("reports.privacy_blur.call_gemini", return_value=out_of_range),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "ready")
        self.assertEqual(self.report.blur_count, 1)
        public = Image.open(io.BytesIO(self._public_bytes(self.report)))
        self.assertLessEqual(max(public.size), privacy_blur.MAX_PUBLIC_SIDE)
        self.assertEqual(public.size, (800, 500))
        original = Image.open(io.BytesIO(original_bytes)).convert("RGB").resize((800, 500))
        self.assertGreater(
            _mean_diff(original, public.convert("RGB"), (200, 150, 500, 350)), 5
        )

    def test_person_box_only_blurs_upper_head(self):
        original_bytes = self._attach_image(self.report)
        box = {"boxes": [{"x1": 0.25, "y1": 0.2, "x2": 0.55, "y2": 0.9, "kind": "person"}]}
        with (
            patch("reports.privacy_blur.call_gemini", return_value=box),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        original = Image.open(io.BytesIO(original_bytes)).convert("RGB")
        public = Image.open(io.BytesIO(self._public_bytes(self.report))).convert("RGB")
        upper = _mean_diff(original, public, (190, 110, 320, 190))
        lower = _mean_diff(original, public, (190, 320, 320, 410))
        self.assertGreater(upper, 10)
        self.assertGreater(upper, lower * 3)

    def test_output_has_no_exif(self):
        self._attach_image(self.report, with_exif=True)
        with (
            patch("reports.privacy_blur.call_gemini", return_value={"boxes": []}),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        public = Image.open(io.BytesIO(self._public_bytes(self.report)))
        self.assertEqual(dict(public.getexif()), {})
        self.assertNotIn("exif", public.info)

    def test_gemini_failure_marks_withheld(self):
        self._attach_image(self.report)
        with patch(
            "reports.privacy_blur.call_gemini", side_effect=AIUnavailable("timeout")
        ):
            privacy_blur.build_public_image(self.report)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "withheld")
        self.assertFalse(self.report.public_image)
        self.assertEqual(self.report.blur_count, 0)

    def test_preview_and_serving_rules(self):
        self._attach_image(self.report)
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        report = self.report
        report.refresh_from_db()
        original = report.image.url
        thumb = report.image_thumb.url if report.image_thumb else ""
        public = report.public_image.url

        preview = self.client.get(f"/transparency/report/{report.id}/").json()
        self.assertEqual(preview["image"], public)
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.client.get(public).status_code, 200)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(original).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(original).status_code, 200)
        if thumb:
            self.assertEqual(self.client.get(thumb).status_code, 200)

        self.client.logout()
        Report.objects.filter(pk=report.pk).update(public_image_status="withheld")
        preview = self.client.get(f"/transparency/report/{report.id}/").json()
        self.assertEqual(preview["image"], "")
        self.assertEqual(self.client.get(public).status_code, 404)

    def test_withhold_button_is_permission_checked_and_audited(self):
        self._attach_image(self.report)
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(self.report)
        self.report.refresh_from_db()
        public_path = self.report.public_image.path
        url = f"/reports/{self.report.id}/withhold-public-photo/"

        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin_mh)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "ready")

        self.client.force_login(self.admin_up)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "withheld")
        self.assertFalse(self.report.public_image)
        self.assertFalse(os.path.exists(public_path))
        event = StatusEvent.objects.filter(
            report=self.report, actor=self.admin_up, note__icontains="withheld"
        ).first()
        self.assertIsNotNone(event)

    @override_settings(AI_FEATURES={"PUBLIC_BLUR": False})
    def test_replacing_image_resets_public_status_to_pending(self):
        self._attach_image(self.report)
        Report.objects.filter(pk=self.report.pk).update(
            public_image="public/old.jpg",
            public_image_status="ready",
            blur_count=4,
        )
        new_upload = SimpleUploadedFile(
            "new.jpg", _pattern_image(320, 240), content_type="image/jpeg"
        )
        matched = {
            "draft": {
                "title": "Pothole on the road",
                "description": "A large pothole on the road.",
                "category": "road",
                "hazards": [],
                "department": "public_works",
                "language": "en",
                "confidence": 0.9,
            },
            "image_check": "match",
            "retry": False,
            "failed_index": None,
            "photo_results": ["match"],
            "message": "",
        }
        self.client.force_login(self.owner)
        with patch(
            "reports.ai.quick_draft.generate_quick_draft", return_value=matched
        ):
            response = self.client.post(
                f"/reports/{self.report.id}/edit/",
                {
                    "title": "Updated blur test pothole",
                    "description": "Updated description for the blur replacement test.",
                    "category": "road",
                    "priority": "medium",
                    "state": "UP",
                    "address": "",
                    "latitude": "",
                    "longitude": "",
                    "image": new_upload,
                },
            )
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.public_image_status, "pending")
        self.assertEqual(self.report.blur_count, 0)
        self.assertFalse(self.report.public_image)
        self.assertNotEqual(self.report.title, "Blur test pothole")

    def test_rebuild_command_respects_limit(self):
        self._attach_image(self.report)
        second = self._make_report(title="Second blur report")
        self._attach_image(second)
        with (
            patch("reports.privacy_blur.call_gemini", return_value={"boxes": []}),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            call_command("rebuild_public_images", limit=1)
        ready = Report.objects.filter(public_image_status="ready").count()
        self.assertEqual(ready, 1)


    def _build_public(self, report):
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
        ):
            privacy_blur.build_public_image(report)
        report.refresh_from_db()

    def test_upload_and_replace_run_public_blur(self):
        self.client.force_login(self.owner)
        upload = SimpleUploadedFile(
            "new.jpg", _pattern_image(320, 240), content_type="image/jpeg"
        )
        matched = {
            "draft": {
                "title": "Uploaded blur test report",
                "description": "A photo report used to verify upload blurring.",
                "category": "road",
                "hazards": [],
                "department": "public_works",
                "language": "en",
                "confidence": 0.9,
            },
            "image_check": "match",
            "retry": False,
            "failed_index": None,
            "photo_results": ["match"],
            "message": "",
        }
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=matched),
        ):
            response = self.client.post(
                "/report/new/",
                {
                    "title": "Uploaded blur test report",
                    "description": "A photo report used to verify upload blurring.",
                    "category": "road",
                    "priority": "medium",
                    "state": "UP",
                    "address": "",
                    "latitude": "26.4499",
                    "longitude": "80.3319",
                    "other_issue": "",
                    "image": upload,
                },
            )
        self.assertEqual(response.status_code, 302)
        created = Report.objects.exclude(pk=self.report.pk).latest("pk")
        self.assertEqual(created.public_image_status, "ready")
        self.assertTrue(created.public_image.name.startswith("public/"))
        old_public_name = created.public_image.name
        old_public_path = created.public_image.path

        replacement = SimpleUploadedFile(
            "replacement.jpg", _pattern_image(360, 260), content_type="image/jpeg"
        )
        with (
            patch("reports.privacy_blur.call_gemini", return_value=_single_face_box()),
            patch("reports.privacy_blur._opencv_boxes", return_value=[]),
            patch("reports.ai.quick_draft.generate_quick_draft", return_value=matched),
        ):
            response = self.client.post(
                f"/reports/{created.id}/edit/",
                {
                    "title": "Replaced blur test report",
                    "description": "Updated photo report used to verify replacement blurring.",
                    "category": "road",
                    "priority": "medium",
                    "state": "UP",
                    "address": "",
                    "latitude": "",
                    "longitude": "",
                    "other_issue": "",
                    "image": replacement,
                },
            )
        self.assertEqual(response.status_code, 302)
        created.refresh_from_db()
        self.assertEqual(created.public_image_status, "ready")
        self.assertTrue(created.public_image.name.startswith("public/"))
        self.assertNotEqual(created.public_image.name, old_public_name)
        self.assertFalse(os.path.exists(old_public_path))

    def test_rebuild_command_reports_ready_pending_withheld_counts(self):
        first = self._make_report(title="Ready count report")
        second = self._make_report(title="Pending count report")
        third = self._make_report(title="Withheld count report")
        for report in (first, second, third):
            self._attach_image(report)
        statuses = {first.pk: "ready", second.pk: "pending", third.pk: "withheld"}

        def fake_build(report_id):
            Report.objects.filter(pk=report_id).update(
                public_image_status=statuses[report_id]
            )
            return report_id

        out = StringIO()
        with patch(
            "reports.management.commands.rebuild_public_images.build_public_image",
            side_effect=fake_build,
        ):
            call_command("rebuild_public_images", stdout=out)
        self.assertIn(
            "Processed 3 public photo(s): 1 ready, 1 pending, 1 withheld.",
            out.getvalue(),
        )

    def test_public_pages_show_label_and_only_ready_blurred_photo(self):
        self._attach_image(self.report)
        self._build_public(self.report)
        public_url = self.report.public_image.url
        original_url = self.report.image.url

        home = self.client.get("/").content.decode()
        self.assertIn(public_url, home)
        self.assertIn("Photo is blurred for privacy", home)
        self.assertNotIn(original_url, home)

        transparency = self.client.get("/transparency/").content.decode()
        self.assertIn("Photo is blurred for privacy", transparency)

        self.client.force_login(self.admin_up)
        staff_detail = self.client.get(f"/reports/{self.report.id}/").content.decode()
        self.assertIn("Photo is blurred for privacy", staff_detail)
        self.assertIn("Withhold public photo", staff_detail)

        self.client.logout()
        Report.objects.filter(pk=self.report.pk).update(
            public_image_status="withheld"
        )
        home = self.client.get("/").content.decode()
        self.assertNotIn(public_url, home)
        self.assertNotIn("Photo is blurred for privacy", home)
        self.assertNotIn(original_url, home)

    def test_staff_dashboard_keeps_original_thumbnail(self):
        self._attach_image(self.report)
        self.report.image_thumb.save(
            "thumb.jpg", ContentFile(_pattern_image(120, 90)), save=True
        )
        self._build_public(self.report)
        self.client.force_login(self.admin_up)
        body = self.client.get("/dashboard/").content.decode()
        self.assertIn(self.report.image_thumb.url, body)
        self.assertNotIn(self.report.public_image.url, body)

    def test_media_headers_scope_and_traversal(self):
        self._attach_image(self.report)
        self.report.image_thumb.save(
            "thumb.jpg", ContentFile(_pattern_image(120, 90)), save=True
        )
        self.report.resolution_image.save(
            "resolved.jpg", ContentFile(_pattern_image(120, 90)), save=True
        )
        self._build_public(self.report)
        report = self.report
        original = report.image.url
        thumb = report.image_thumb.url
        resolution = report.resolution_image.url
        public = report.public_image.url

        public_response = self.client.get(public)
        self.assertEqual(public_response.status_code, 200)
        self.assertEqual(public_response["Content-Type"], "image/jpeg")
        self.assertEqual(public_response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.client.get(thumb).status_code, 404)
        self.assertEqual(self.client.get(resolution).status_code, 404)

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(public).status_code, 200)
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.client.get(thumb).status_code, 404)
        self.assertEqual(self.client.get(resolution).status_code, 404)

        self.client.force_login(self.admin_up)
        for url in (original, thumb, resolution, public):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "image/jpeg")
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")

        self.client.force_login(self.admin_mh)
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.client.get(thumb).status_code, 404)
        self.assertEqual(self.client.get(resolution).status_code, 404)

        Report.objects.filter(pk=report.pk).update(flag_reason="spam")
        self.client.logout()
        self.assertEqual(self.client.get(public).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(public).status_code, 404)
        Report.objects.filter(pk=report.pk).update(flag_reason="", needs_review=True)
        self.client.logout()
        self.assertEqual(self.client.get(public).status_code, 404)

        factory = RequestFactory()
        for bad_path in (
            "public/../reports/source.jpg",
            "../source.jpg",
            "/reports/source.jpg",
            "reports\\source.jpg",
            "public/photo.html",
            "public/",
            "public/\x00.jpg",
        ):
            request = factory.get("/media/" + bad_path)
            request.user = AnonymousUser()
            with self.assertRaises(Http404):
                serve_media(request, bad_path)
        self.assertEqual(
            self.client.get("/media/public/../reports/source.jpg").status_code, 404
        )

    def test_form_notice_and_staff_controls(self):
        self._attach_image(self.report)
        self.client.force_login(self.owner)
        body = self.client.get("/report/new/").content.decode()
        self.assertIn(
            "Photos shown publicly have faces and number plates blurred automatically.", body
        )
        self.client.force_login(self.admin_up)
        body = self.client.get(f"/reports/{self.report.id}/").content.decode()
        self.assertIn("Withhold public photo", body)
        self.assertIn("Original (staff only)", body)
        self.assertIn("Public version", body)
