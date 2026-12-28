from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings

from reports.models import Report
from reports.storage import PrivateSupabaseStorage


class PrivateSupabaseStorageTests(SimpleTestCase):
    def setUp(self):
        self.storage = PrivateSupabaseStorage(
            project_url="https://project.supabase.co",
            bucket="civicconnect-media",
            secret_key="test-secret-key",
        )

    def test_file_url_uses_permission_checked_media_route(self):
        self.assertEqual(self.storage.url("public/road photo.jpg"), "/media/public/road%20photo.jpg")

    @patch("reports.storage.requests.post")
    def test_upload_keeps_file_private(self, post):
        post.return_value = Mock(status_code=200)
        name = self.storage._save("reports/photo.jpg", ContentFile(b"image-bytes"))
        self.assertEqual(name, "reports/photo.jpg")
        post.assert_called_once_with(
            "https://project.supabase.co/storage/v1/object/civicconnect-media/reports/photo.jpg",
            headers={"apikey": "test-secret-key", "Content-Type": "image/jpeg"},
            data=b"image-bytes",
            timeout=30,
        )

    @patch("reports.storage.requests.get")
    def test_download_uses_authenticated_object_route(self, get):
        get.return_value = Mock(status_code=200, content=b"image-bytes")
        with self.storage.open("reports/photo.jpg") as stored_file:
            self.assertEqual(stored_file.read(), b"image-bytes")
        self.assertEqual(
            get.call_args.args[0],
            "https://project.supabase.co/storage/v1/object/authenticated/civicconnect-media/reports/photo.jpg",
        )
        self.assertEqual(get.call_args.kwargs["headers"], {"apikey": "test-secret-key"})

    @patch("reports.storage.requests.head")
    def test_missing_object_is_not_reported_as_available(self, head):
        head.return_value = Mock(status_code=404)
        self.assertFalse(self.storage.exists("public/missing.jpg"))

    @patch("reports.storage.requests.get")
    def test_missing_object_raises_file_not_found(self, get):
        get.return_value = Mock(status_code=404)
        with self.assertRaises(FileNotFoundError):
            self.storage.open("reports/missing.jpg")

    @patch("reports.storage.requests.delete")
    def test_delete_uses_server_key(self, delete):
        delete.return_value = Mock(status_code=200)
        self.storage.delete("reports/photo.jpg")
        delete.assert_called_once_with(
            "https://project.supabase.co/storage/v1/object/civicconnect-media/reports/photo.jpg",
            headers={"apikey": "test-secret-key"},
            timeout=30,
        )


@override_settings(
    STORAGES={
        "default": {
            "BACKEND": "reports.storage.PrivateSupabaseStorage",
            "OPTIONS": {
                "project_url": "https://project.supabase.co",
                "bucket": "civicconnect-media",
                "secret_key": "test-secret-key",
            },
        },
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class SupabaseMediaProxyTests(TestCase):
    @patch("reports.storage.requests.get")
    @patch("reports.storage.requests.head")
    def test_public_blurred_photo_is_served_but_original_is_private(self, head, get):
        head.return_value = Mock(status_code=200)
        get.return_value = Mock(status_code=200, content=b"blurred-image")
        resident = User.objects.create_user("storage_resident", password="Pass12345")
        Report.objects.create(
            citizen=resident,
            title="Water leak",
            description="A leaking water pipe",
            category="water",
            state="UP",
            latitude=26.85,
            longitude=80.95,
            image="reports/original.jpg",
            public_image="public/blurred.jpg",
            public_image_status="ready",
        )

        public_response = self.client.get("/media/public/blurred.jpg")
        self.assertEqual(public_response.status_code, 200)
        self.assertEqual(b"".join(public_response.streaming_content), b"blurred-image")
        self.assertEqual(public_response["Cache-Control"], "public, max-age=300")
        self.assertEqual(self.client.get("/media/reports/original.jpg").status_code, 404)
        head.assert_called_once()
        get.assert_called_once()
