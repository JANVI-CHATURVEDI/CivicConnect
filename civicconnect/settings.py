import logging
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def database_ssl_required(url, explicit=None):
    """Return whether a Postgres ``url`` should demand TLS.

    Precedence: ``?sslmode=`` in the URL, then the explicit
    ``DATABASE_SSL_REQUIRED`` setting (passed in tests), then a safe default
    that requires TLS for remote dotted hosts while allowing loopback and
    single-label container service names such as ``db``.
    """
    parts = urlsplit(url or "")
    if not parts.scheme.startswith("postgres"):
        return False
    sslmode = parse_qs(parts.query).get("sslmode")
    if sslmode:
        return sslmode[-1].strip().lower() not in {"disable", "allow", "prefer"}
    if explicit is None:
        explicit = os.getenv("DATABASE_SSL_REQUIRED")
    if explicit is not None and explicit.strip() != "":
        return explicit.strip().lower() in ("1", "true", "yes", "on")
    host = (parts.hostname or "").strip().lower()
    if host in {"", "localhost", "127.0.0.1", "::1"}:
        return False
    # Docker/Kubernetes service names are single-label; remote DB hosts are FQDNs.
    return "." in host


def database_url_config(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    shared_pooler = host.endswith(".pooler.supabase.com")
    transaction_pooler = (
        parts.scheme.startswith("postgres")
        and parts.port == 6543
        and (shared_pooler or host.endswith(".supabase.co"))
    )
    config = dj_database_url.parse(
        url,
        conn_max_age=0 if shared_pooler or transaction_pooler else 600,
        ssl_require=database_ssl_required(url),
    )
    if transaction_pooler:
        config["DISABLE_SERVER_SIDE_CURSORS"] = True
    return config


_RUNNING_TESTS = "test" in sys.argv
RUNNING_TESTS = _RUNNING_TESTS

GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY")
GEOCODER_CONTACT_EMAIL = os.getenv("GEOCODER_CONTACT_EMAIL", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_TIMEOUT_S = float(os.getenv("GEMINI_TIMEOUT_S", "12"))
GEMINI_MAX_ATTEMPTS = int(os.getenv("GEMINI_MAX_ATTEMPTS", "2"))
AI_SUGGEST_RATE_LIMIT = os.getenv("AI_SUGGEST_RATE_LIMIT", "30/h")
AI_SUGGEST_CACHE_TIMEOUT = int(os.getenv("AI_SUGGEST_CACHE_TIMEOUT", "600"))
GEOCODE_RATE_LIMIT = os.getenv("GEOCODE_RATE_LIMIT", "30/hour")
LOGIN_RATE_LIMIT = os.getenv("LOGIN_RATE_LIMIT", "20/5m")
SIGNUP_RATE_LIMIT = os.getenv("SIGNUP_RATE_LIMIT", "10/hour")
COMMENT_RATE_LIMIT = os.getenv("COMMENT_RATE_LIMIT", "20/hour")
REPORT_RATE_LIMIT = os.getenv("REPORT_RATE_LIMIT", "30/hour")
RESOLUTION_RECHECK_RATE_LIMIT = os.getenv("RESOLUTION_RECHECK_RATE_LIMIT", "10/hour")
RESOLUTION_UPLOAD_RATE_LIMIT = os.getenv("RESOLUTION_UPLOAD_RATE_LIMIT", "20/hour")
SENTRY_DSN = os.getenv("SENTRY_DSN", "")
QUICK_DRAFT_RATE_LIMIT = os.getenv("QUICK_DRAFT_RATE_LIMIT", "10/hour")
COPILOT_RATE_LIMIT = os.getenv("COPILOT_RATE_LIMIT", "20/hour")
COPILOT_ROUTE_RATE_LIMIT = os.getenv("COPILOT_ROUTE_RATE_LIMIT", "60/hour")
ANALYST_RATE_LIMIT = os.getenv("ANALYST_RATE_LIMIT", "6/minute")
ANALYST_DAILY_RATE_LIMIT = os.getenv("ANALYST_DAILY_RATE_LIMIT", "60/day")
SITE_URL = os.getenv("SITE_URL", "http://localhost:8000").rstrip("/")
SAFETY_SLA_HOURS = float(os.getenv("SAFETY_SLA_HOURS", "4"))
SAFETY_ACK_MINUTES = float(os.getenv("SAFETY_ACK_MINUTES", "30"))
STAFF_ALERT_TELEGRAM_CHAT_ID = os.getenv("STAFF_ALERT_TELEGRAM_CHAT_ID", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
SMS_BACKEND = os.getenv("SMS_BACKEND", "console")
SMS_HTTP_URL = os.getenv("SMS_HTTP_URL", "")
SAFETY_ACK_RATE_LIMIT = os.getenv("SAFETY_ACK_RATE_LIMIT", "60/hour")
SAFETY_DOWNGRADE_RATE_LIMIT = os.getenv("SAFETY_DOWNGRADE_RATE_LIMIT", "30/hour")
SAFETY_KEYWORDS_FILE = os.getenv("SAFETY_KEYWORDS_FILE", "")

# Only these language codes may be used for preferred languages and translation.
SUPPORTED_LANGUAGES = ("en", "hi", "bn", "ta", "te", "mr", "gu", "kn", "pa", "ml", "ur")
LANGUAGE_LABELS = {
    "en": "English",
    "hi": "Hindi",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "pa": "Punjabi",
    "ml": "Malayalam",
    "ur": "Urdu",
}
TRANSLATION_RATE_LIMIT = os.getenv("TRANSLATION_RATE_LIMIT", "60/hour")
TRANSLATION_CACHE_TIMEOUT = int(os.getenv("TRANSLATION_CACHE_TIMEOUT", "3600"))
TRANSLATION_NOTIFY_TIMEOUT_S = float(os.getenv("TRANSLATION_NOTIFY_TIMEOUT_S", "2"))

# Shared Redis cache / RQ worker. Without REDIS_URL the app stays on LocMem
# and runs background work inline, which is the supported local mode.
REDIS_URL = os.getenv("REDIS_URL", "")
AI_DAILY_CALL_LIMIT = int(os.getenv("AI_DAILY_CALL_LIMIT", "500"))
AI_CIRCUIT_FAILURE_THRESHOLD = int(os.getenv("AI_CIRCUIT_FAILURE_THRESHOLD", "5"))
AI_CIRCUIT_OPEN_SECONDS = int(os.getenv("AI_CIRCUIT_OPEN_SECONDS", "60"))
AI_FEATURE_NAMES = (
    "RESOLUTION_VERIFY",
    "QUICK_REPORT",
    "CHANNELS",
    "PUBLIC_BLUR",
    "CLUSTERING",
    "ANALYST",
    "COPILOT",
    "PREDICTION",
    "EQUITY",
    "SAFETY_LANE",
    "TRANSLATION",
    "PHOTO_LOCATION_HINTS",
)
AI_FEATURES = {name: _env_bool(f"AI_FEATURE_{name}", False) for name in AI_FEATURE_NAMES}
RQ_QUEUES = {
    "default": {"URL": REDIS_URL or "redis://127.0.0.1:6379/1"},
    "ai": {"URL": REDIS_URL or "redis://127.0.0.1:6379/1"},
}

_DEFAULT_SECRET = "change-this-secret-key"  # noqa: S105 — local dev sentinel only
_INSECURE_SECRETS = {
    _DEFAULT_SECRET,
    "change-this-to-a-random-string",
    "local-compose-only-change-me",
    "replace-with-50-char-random-secret",
    "ci-only-secret-not-used-in-production",
    "",
}
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", _DEFAULT_SECRET)
# Safe default: production must opt into debug explicitly. Test runs default
# to debug so local `manage.py test` works without a .env file.
DEBUG = _env_bool("DJANGO_DEBUG", _RUNNING_TESTS)
if not DEBUG and (SECRET_KEY in _INSECURE_SECRETS or len(SECRET_KEY) < 32):
    raise RuntimeError(
        "Refusing to boot with DEBUG=False and a missing/short/placeholder DJANGO_SECRET_KEY. "
        "Set a strong random value."
    )
if not DEBUG and (not GEOCODER_CONTACT_EMAIL or "example.com" in GEOCODER_CONTACT_EMAIL.lower()):
    raise RuntimeError(
        "Refusing to boot with DEBUG=False and a missing/placeholder GEOCODER_CONTACT_EMAIL. "
        "Set a real contact email for geocoder requests."
    )
ALLOWED_HOSTS = [h for h in os.getenv("DJANGO_ALLOWED_HOSTS", "").split(",") if h] or (
    ["*"] if DEBUG else ["localhost", "127.0.0.1"]
)
if not DEBUG and "*" in ALLOWED_HOSTS:
    raise RuntimeError(
        "Refusing to boot with DEBUG=False and a wildcard DJANGO_ALLOWED_HOSTS. Set explicit host names."
    )
CSRF_TRUSTED_ORIGINS = [h for h in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if h]
# Defaults follow DEBUG; the test runner assumes plain HTTP so a production
# .env with DJANGO_DEBUG=False cannot silently redirect the test client.
SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", not DEBUG and not _RUNNING_TESTS)
SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", not DEBUG and not _RUNNING_TESTS)
CSRF_COOKIE_SECURE = _env_bool("CSRF_COOKIE_SECURE", not DEBUG and not _RUNNING_TESTS)
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000" if not DEBUG else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
if _env_bool("SECURE_PROXY_SSL_HEADER", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = _env_bool("USE_X_FORWARDED_HOST", False)
TRUST_PROXY_HEADERS = _env_bool("TRUST_PROXY_HEADERS", False)
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # templates read the token from the DOM, never a JS cookie
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

CONTENT_SECURITY_POLICY = os.getenv(
    "CSP_POLICY",
    "default-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "img-src 'self' data: https://server.arcgisonline.com https://*.arcgisonline.com https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "script-src 'self' https://unpkg.com; "
    "connect-src 'self'; "
    "media-src 'self'; "
    "worker-src 'self'",
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "rest_framework",
    "reports",
]
try:
    import django_rq  # noqa: F401

    INSTALLED_APPS.append("django_rq")
except ImportError:
    pass
try:
    import whitenoise  # noqa: F401

    _HAS_WHITE = True
except ImportError:
    _HAS_WHITE = False
MIDDLEWARE = (
    [
        "django.middleware.security.SecurityMiddleware",
    ]
    + (["whitenoise.middleware.WhiteNoiseMiddleware"] if _HAS_WHITE else [])
    + [
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "django.middleware.clickjacking.XFrameOptionsMiddleware",
        "reports.middleware.SecurityHeadersMiddleware",
    ]
)
ROOT_URLCONF = "civicconnect.urls"
WSGI_APPLICATION = "civicconnect.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "reports.context_processors.user_profile",
            ]
        },
    }
]

if database_url := os.getenv("DATABASE_URL"):
    DATABASES = {"default": database_url_config(database_url)}
elif os.getenv("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB"),
            "USER": os.getenv("POSTGRES_USER"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD"),
            "HOST": os.getenv("POSTGRES_HOST", "localhost"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "").strip()
SUPABASE_STORAGE_URL = os.getenv("SUPABASE_STORAGE_URL", "").strip()
SUPABASE_STORAGE_SECRET_KEY = os.getenv("SUPABASE_STORAGE_SECRET_KEY", "").strip()

_supabase_storage_values = (
    SUPABASE_STORAGE_BUCKET,
    SUPABASE_STORAGE_URL,
    SUPABASE_STORAGE_SECRET_KEY,
)
if any(_supabase_storage_values) and not all(_supabase_storage_values):
    raise ImproperlyConfigured("Supabase Storage requires a bucket, project URL, and secret key.")
if all(_supabase_storage_values):
    storage_endpoint = urlsplit(SUPABASE_STORAGE_URL)
    if (
        storage_endpoint.scheme != "https"
        or not storage_endpoint.hostname
        or not storage_endpoint.hostname.endswith(".supabase.co")
        or storage_endpoint.path not in ("", "/")
        or storage_endpoint.query
        or storage_endpoint.fragment
        or storage_endpoint.username
        or storage_endpoint.password
    ):
        raise ImproperlyConfigured("SUPABASE_STORAGE_URL must be the HTTPS project URL from Supabase.")

STORAGES = {
    # Manifest storage needs collectstatic before every test run; the plain
    # compressed backend still serves gzip via WhiteNoise with no manifest.
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
        if _HAS_WHITE
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
}
if all(_supabase_storage_values):
    STORAGES["default"] = {
        "BACKEND": "reports.storage.PrivateSupabaseStorage",
        "OPTIONS": {
            "project_url": SUPABASE_STORAGE_URL,
            "bucket": SUPABASE_STORAGE_BUCKET,
            "secret_key": SUPABASE_STORAGE_SECRET_KEY,
        },
    }
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# Controlled media view in civicconnect/urls.py serves public thumbnails
# anonymously and other uploads only to authorised viewers. Disable
# SERVE_MEDIA=False only when another permission-aware service handles /media/.
SERVE_MEDIA = _env_bool("SERVE_MEDIA", True)
if all(_supabase_storage_values) and not SERVE_MEDIA:
    raise ImproperlyConfigured("SERVE_MEDIA must be enabled with private Supabase Storage.")
# Optional in-process thread pool for outbound email. Off by default (sync);
# forced off under the test runner so a local/production .env cannot make
# assertions race against background threads.
BACKGROUND_TASKS = _env_bool("BACKGROUND_TASKS", False) and not _RUNNING_TESTS
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "std"}},
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "user": os.getenv("API_THROTTLE_USER", "300/hour"),
        "anon": os.getenv("API_THROTTLE_ANON", "60/hour"),
    },
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": int(os.getenv("API_PAGE_SIZE", "20")),
}

CACHE_TIMEOUT = int(os.getenv("CACHE_TIMEOUT", "300"))
if REDIS_URL and not _RUNNING_TESTS:
    _cache_backend = "django.core.cache.backends.redis.RedisCache"
    _cache_location = REDIS_URL
else:
    _cache_backend = os.getenv("CACHE_BACKEND", "django.core.cache.backends.locmem.LocMemCache")
    _cache_location = os.getenv("CACHE_LOCATION", "civicconnect")
CACHES = {
    "default": {
        "BACKEND": _cache_backend,
        "LOCATION": _cache_location,
        "TIMEOUT": CACHE_TIMEOUT,
    }
}


def _init_sentry(dsn):
    if not dsn:
        return
    try:
        import sentry_sdk
    except ImportError:
        logging.getLogger(__name__).warning(
            "SENTRY_DSN is set but sentry-sdk is not installed; error reporting is disabled."
        )
        return
    sentry_sdk.init(dsn=dsn, traces_sample_rate=0.1, send_default_pii=False)


_init_sentry(SENTRY_DSN)

EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "CivicConnect <noreply@civicconnect.local>")
