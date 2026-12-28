"""Startup configuration guards: unsafe production settings must fail fast."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from civicconnect import settings as project_settings

BASE_DIR = Path(__file__).resolve().parent.parent
STRONG_SECRET = "test-only-secret-0123456789abcdefghijklmnopqrstuvwxyz"


def _run_settings(env_overrides, *, block_sentry=False):
    env = os.environ.copy()
    for key in (
        "DJANGO_DEBUG",
        "DJANGO_SECRET_KEY",
        "DJANGO_ALLOWED_HOSTS",
        "CSRF_TRUSTED_ORIGINS",
        "SITE_URL",
        "SECURE_SSL_REDIRECT",
        "SESSION_COOKIE_SECURE",
        "CSRF_COOKIE_SECURE",
        "SECURE_HSTS_SECONDS",
        "SENTRY_DSN",
        "GEOCODER_CONTACT_EMAIL",
        "DATABASE_URL",
        "POSTGRES_DB",
        "REDIS_URL",
        "SUPABASE_STORAGE_BUCKET",
        "SUPABASE_STORAGE_URL",
        "SUPABASE_STORAGE_SECRET_KEY",
        "SERVE_MEDIA",
    ):
        env.pop(key, None)
    env["DJANGO_SETTINGS_MODULE"] = "civicconnect.settings"
    env.update(env_overrides)
    lines = [
        "import sys, dotenv",
        "dotenv.load_dotenv = lambda *a, **k: False",
    ]
    if block_sentry:
        lines.append("sys.modules['sentry_sdk'] = None")
    lines.extend(
        [
            "import django",
            "from django.conf import settings",
            "import json",
            "print('SETTINGS_JSON', json.dumps({'DEBUG': settings.DEBUG, "
            "'ALLOWED_HOSTS': settings.ALLOWED_HOSTS, "
            "'MEDIA_BACKEND': settings.STORAGES['default']['BACKEND']}))",
        ]
    )
    return subprocess.run(  # noqa: S603 - fixed interpreter, literal script
        [sys.executable, "-c", "\n".join(lines)],
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


class ProductionConfigTests(SimpleTestCase):
    def test_supabase_storage_requires_complete_configuration(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "True",
                "SUPABASE_STORAGE_BUCKET": "civicconnect-media",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Supabase Storage requires", result.stderr)

    def test_supabase_storage_uses_private_backend(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "True",
                "SUPABASE_STORAGE_BUCKET": "civicconnect-media",
                "SUPABASE_STORAGE_URL": "https://project.supabase.co",
                "SUPABASE_STORAGE_SECRET_KEY": "test-secret-key",
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.split("SETTINGS_JSON", 1)[1].strip())
        self.assertEqual(payload["MEDIA_BACKEND"], "reports.storage.PrivateSupabaseStorage")

    def test_supabase_storage_rejects_non_supabase_endpoint(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "True",
                "SUPABASE_STORAGE_BUCKET": "civicconnect-media",
                "SUPABASE_STORAGE_URL": "https://storage.example.com",
                "SUPABASE_STORAGE_SECRET_KEY": "test-secret-key",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SUPABASE_STORAGE_URL", result.stderr)

    def test_refuses_short_secret_with_debug_false(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": "too-short",
                "DJANGO_ALLOWED_HOSTS": "civic.example.com",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to boot", result.stderr)

    def test_refuses_placeholder_secret_with_debug_false(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": "change-this-secret-key",
                "DJANGO_ALLOWED_HOSTS": "civic.example.com",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to boot", result.stderr)

    def test_missing_debug_env_defaults_to_false(self):
        result = _run_settings(
            {
                "DJANGO_SECRET_KEY": STRONG_SECRET,
                "GEOCODER_CONTACT_EMAIL": "ops@civicconnect.in",
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.split("SETTINGS_JSON", 1)[1].strip())
        self.assertFalse(payload["DEBUG"])
        self.assertEqual(payload["ALLOWED_HOSTS"], ["localhost", "127.0.0.1"])

    def test_refuses_wildcard_allowed_hosts_when_debug_false(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": STRONG_SECRET,
                "GEOCODER_CONTACT_EMAIL": "ops@civicconnect.in",
                "DJANGO_ALLOWED_HOSTS": "*",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wildcard DJANGO_ALLOWED_HOSTS", result.stderr)

    def test_refuses_missing_geocoder_contact_email_when_debug_false(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": STRONG_SECRET,
                "DJANGO_ALLOWED_HOSTS": "civic.example.com",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GEOCODER_CONTACT_EMAIL", result.stderr)

    def test_refuses_placeholder_geocoder_contact_email_when_debug_false(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": STRONG_SECRET,
                "DJANGO_ALLOWED_HOSTS": "civic.example.com",
                "GEOCODER_CONTACT_EMAIL": "Ops@Example.COM",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GEOCODER_CONTACT_EMAIL", result.stderr)

    def test_sentry_dsn_without_package_logs_startup_warning(self):
        result = _run_settings(
            {
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": STRONG_SECRET,
                "DJANGO_ALLOWED_HOSTS": "civic.example.com",
                "GEOCODER_CONTACT_EMAIL": "ops@civicconnect.in",
                "SENTRY_DSN": "https://public@example.invalid/1",
            },
            block_sentry=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SENTRY_DSN is set but sentry-sdk is not installed", result.stderr)

    def test_init_sentry_logs_warning(self):
        with patch.dict(sys.modules, {"sentry_sdk": None}):
            with self.assertLogs("civicconnect.settings", level="WARNING") as captured:
                project_settings._init_sentry("https://public@example.invalid/1")
        self.assertIn("sentry-sdk is not installed", captured.output[0])
