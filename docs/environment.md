# Environment settings

Copy [the local defaults](../.env.example) to a private `.env` file. Only add optional settings when you need them. Never commit credentials. Generate a production secret with `python -c "import secrets; print(secrets.token_urlsafe(50))"`.

## Core Django

| Variable | Example | Use |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | `replace-with-50-char-random-secret` | Secret key used for signing sessions and CSRF tokens; production refuses placeholders or values under 32 chars. |
| `DJANGO_DEBUG` | `True` | Debug mode; keep False in production (the test runner defaults to True when unset). |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated host names Django will serve; wildcard "*" is refused when DJANGO_DEBUG=False. |
| `CSRF_TRUSTED_ORIGINS` | Empty | Comma-separated scheme+host origins trusted for CSRF on POST requests (e.g. https://civic.example.org). |
| `SITE_URL` | `http://localhost:8000` | Public base URL used in notifications, sitemap links and Telegram replies, without a trailing slash. |
| `SECURE_SSL_REDIRECT` | `False` | Redirect all HTTP requests to HTTPS; False for local HTTP development only. |
| `SECURE_PROXY_SSL_HEADER` | `False` | Trust X-Forwarded-Proto: https from a TLS-terminating reverse proxy. |
| `TRUST_PROXY_HEADERS` | `False` | Honour X-Forwarded-For / X-Real-IP for rate limits and client IP logging (only behind a trusted proxy). |
| `USE_X_FORWARDED_HOST` | `False` | Honour X-Forwarded-Host from a reverse proxy (only when the proxy overwrites the header). |
| `SESSION_COOKIE_SECURE` | `False` | Send session cookies only over HTTPS; False for local HTTP development only. |
| `CSRF_COOKIE_SECURE` | `False` | Send CSRF cookies only over HTTPS; False for local HTTP development only. |
| `SECURE_HSTS_SECONDS` | `0` | HSTS max-age in seconds; use 31536000 behind HTTPS, 0 disables it locally. |
| `LOG_LEVEL` | `INFO` | Root logging level: DEBUG, INFO, WARNING, ERROR or CRITICAL. |
| `SENTRY_DSN` | Empty | Sentry DSN for error reporting (PII disabled); empty disables it and a missing sentry-sdk logs a warning. |
| `CSP_POLICY` | `default-src 'self'; script-src 'self' https://unpkg.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com` | Override the built-in Content-Security-Policy header; leave unset to keep the default policy. |

## Data and cache

| Variable | Example | Use |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://user:password@host/dbname?sslmode=require` | Postgres connection URL; takes precedence over POSTGRES_* and defaults to SQLite when unset. |
| `DATABASE_SSL_REQUIRED` | Empty | For Supabase web requests, use the shared pooler's transaction URL (port 6543). Force TLS for Postgres when the URL has no sslmode; blank auto-requires TLS for remote dotted hosts. |
| `POSTGRES_DB` | `civicconnect` | Postgres database name (used only when DATABASE_URL is unset); leave unset for local SQLite. |
| `POSTGRES_USER` | `civic` | Postgres user name paired with POSTGRES_DB. |
| `POSTGRES_PASSWORD` | `civic` | Postgres password paired with POSTGRES_DB; compose also reads this for its db service. |
| `POSTGRES_HOST` | `localhost` | Postgres host paired with POSTGRES_DB. |
| `POSTGRES_PORT` | `5432` | Postgres port paired with POSTGRES_DB. |
| `SUPABASE_STORAGE_BUCKET` | `civicconnect-media` | Private Supabase Storage bucket for uploaded report photos. Set all three values together. |
| `SUPABASE_STORAGE_URL` | `https://your-project-ref.supabase.co` | Project URL from Supabase Settings > API. |
| `SUPABASE_STORAGE_SECRET_KEY` | Empty | Server-only secret key from Supabase Settings > API Keys; never expose it to the browser. |
| `REDIS_URL` | `redis://127.0.0.1:6379/1` | Redis URL for shared cache, rate limits and RQ queues; unset uses LocMemCache and inline background work. |
| `CACHE_BACKEND` | `django.core.cache.backends.locmem.LocMemCache` | Cache backend class when REDIS_URL is unset or during tests. |
| `CACHE_LOCATION` | `civicconnect` | Cache location name (or URL for backends that need one) when REDIS_URL is unset. |
| `CACHE_TIMEOUT` | `300` | Default cache timeout in seconds for cached lookups and AI suggestions. |

## Side effects and media

| Variable | Example | Use |
| --- | --- | --- |
| `BACKGROUND_TASKS` | `False` | Queue email and AI work through Redis/RQ when REDIS_URL is set; False runs background work inline. |
| `SERVE_MEDIA` | `True` | Keep enabled to enforce report permissions on uploaded files. |

## Email

| Variable | Example | Use |
| --- | --- | --- |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | Django email backend; console prints mail locally, use smtp.EmailBackend in production. |
| `EMAIL_HOST` | Empty | SMTP server hostname for the SMTP backend. |
| `EMAIL_PORT` | `587` | SMTP server port (587 for STARTTLS, 465 for SSL). |
| `EMAIL_HOST_USER` | Empty | SMTP username, if the server requires authentication. |
| `EMAIL_HOST_PASSWORD` | Empty | SMTP password, if the server requires authentication. |
| `EMAIL_USE_TLS` | `True` | Use STARTTLS when connecting to the SMTP server. |
| `EMAIL_TIMEOUT` | `10` | SMTP connection timeout in seconds. |
| `DEFAULT_FROM_EMAIL` | `CivicConnect <noreply@civicconnect.local>` | Default From address for outbound email. |

## AI infrastructure

| Variable | Example | Use |
| --- | --- | --- |
| `AI_DAILY_CALL_LIMIT` | `500` | Daily Gemini call cap shared by all features; 0 disables the cap. |
| `AI_CIRCUIT_FAILURE_THRESHOLD` | `5` | Consecutive Gemini failures before the circuit breaker opens. |
| `AI_CIRCUIT_OPEN_SECONDS` | `60` | Seconds the Gemini circuit breaker stays open after tripping. |
| `AI_FEATURE_RESOLUTION_VERIFY` | `False` | Feature flag for resolution verification of after-photos (off by default). |
| `AI_FEATURE_QUICK_REPORT` | `False` | Feature flag for AI quick-report drafts on the report form (off by default). |
| `AI_FEATURE_CHANNELS` | `False` | Feature flag for Telegram reporting channel and profile linking (off by default). |
| `AI_FEATURE_PHOTO_LOCATION_HINTS` | `False` | Feature flag for optional visible-signage photo location hints (off by default; never saved as a location). |
| `AI_FEATURE_PUBLIC_BLUR` | `False` | Feature flag for public blurring of report photos (off by default). |
| `AI_FEATURE_CLUSTERING` | `False` | Feature flag for nearby similar-report clustering suggestions (off by default). |
| `AI_FEATURE_ANALYST` | `False` | Feature flag for the Civic Pulse natural-language analyst (off by default). |
| `AI_FEATURE_COPILOT` | `False` | Feature flag for the officer copilot drafts and routing hints (off by default). |
| `AI_FEATURE_PREDICTION` | `False` | Feature flag for SLA prediction ranges, breach risk and hotspots (off by default). |
| `AI_FEATURE_EQUITY` | `False` | Feature flag for the fix-time equity audit page and console table (off by default). |
| `AI_FEATURE_SAFETY_LANE` | `False` | Feature flag for the safety-critical fast lane, banner and escalation (off by default). |
| `AI_FEATURE_TRANSLATION` | `False` | Feature flag for report/comment translation and language preferences (off by default). |

## AI providers and geocoding

| Variable | Example | Use |
| --- | --- | --- |
| `GEMINI_API_KEY` | Empty | Gemini API key; empty keeps every AI feature on its rules-based fallback. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model name used by the shared gateway. |
| `GEMINI_TIMEOUT_S` | `12` | Per-request timeout in seconds for Gemini calls. |
| `GEMINI_MAX_ATTEMPTS` | `2` | Maximum attempts per Gemini call before falling back to rules. |
| `GEOAPIFY_API_KEY` | Empty | Optional Geoapify API key; when set, Telegram address searches try Geoapify first (Nominatim fallback). |
| `GEOCODER_CONTACT_EMAIL` | Empty | Contact email in the geocoder User-Agent "CivicConnect/1.0 (<email>)"; required in production (example.com rejected). |

## Translation

| Variable | Example | Use |
| --- | --- | --- |
| `TRANSLATION_RATE_LIMIT` | `60/hour` | Per-user rate limit for /api/translate/. |
| `TRANSLATION_CACHE_TIMEOUT` | `3600` | Cache lifetime in seconds for translated text. |
| `TRANSLATION_NOTIFY_TIMEOUT_S` | `2` | Best-effort timeout in seconds for translating notifications. |

## Rate limits (window units: s, m, h, d; e.g. 20/5m, 30/h, 300/hour)

| Variable | Example | Use |
| --- | --- | --- |
| `AI_SUGGEST_RATE_LIMIT` | `30/h` | Per-user rate limit for AI suggest endpoints. |
| `AI_SUGGEST_CACHE_TIMEOUT` | `600` | Cache lifetime in seconds for AI suggest responses. |
| `GEOCODE_RATE_LIMIT` | `30/hour` | Per-user rate limit for address/geocode lookups. |
| `LOGIN_RATE_LIMIT` | `20/5m` | Per-IP rate limit for login attempts. |
| `SIGNUP_RATE_LIMIT` | `10/hour` | Per-IP rate limit for signup requests. |
| `COMMENT_RATE_LIMIT` | `20/hour` | Per-user rate limit for posting comments. |
| `REPORT_RATE_LIMIT` | `30/hour` | Per-user rate limit for creating reports. |
| `RESOLUTION_RECHECK_RATE_LIMIT` | `10/hour` | Per-user rate limit for requesting a resolution recheck. |
| `RESOLUTION_UPLOAD_RATE_LIMIT` | `20/hour` | Per-user rate limit for uploading resolution after-photos. |
| `QUICK_DRAFT_RATE_LIMIT` | `10/hour` | Per-user rate limit for the quick-draft endpoint. |
| `COPILOT_RATE_LIMIT` | `20/hour` | Per-user rate limit for officer copilot calls. |
| `COPILOT_ROUTE_RATE_LIMIT` | `60/hour` | Per-user rate limit for copilot route suggestions. |
| `ANALYST_RATE_LIMIT` | `6/minute` | Per-user short-window rate limit for the Civic Pulse analyst. |
| `ANALYST_DAILY_RATE_LIMIT` | `60/day` | Per-user daily cap for Civic Pulse analyst questions. |
| `API_THROTTLE_USER` | `300/hour` | DRF throttle rate for authenticated API users. |
| `API_THROTTLE_ANON` | `60/hour` | DRF throttle rate for anonymous API users. |
| `API_PAGE_SIZE` | `20` | Page size for paginated REST API responses. |

## Safety-critical fast lane

| Variable | Example | Use |
| --- | --- | --- |
| `SAFETY_SLA_HOURS` | `4` | Response SLA in hours for safety-critical reports. |
| `SAFETY_ACK_MINUTES` | `30` | Minutes before an unacknowledged safety-critical report is escalated. |
| `SAFETY_ACK_RATE_LIMIT` | `60/hour` | Per-staff rate limit for acknowledging safety-critical reports. |
| `SAFETY_DOWNGRADE_RATE_LIMIT` | `30/hour` | Per-staff rate limit for downgrading safety flags. |
| `SAFETY_KEYWORDS_FILE` | Empty | Optional path to an extended keyword JSON file (default reports/safety_keywords.json). |

## Telegram and SMS

| Variable | Example | Use |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Empty | Telegram bot token from BotFather; empty disables the Telegram webhook and bot replies. |
| `TELEGRAM_BOT_USERNAME` | Empty | Bot username without @, used for t.me start links (e.g. civicconnect_bot). |
| `TELEGRAM_WEBHOOK_SECRET` | Empty | Secret in the webhook URL path and X-Telegram-Bot-Api-Secret-Token header; empty turns the webhook off (404). |
| `STAFF_ALERT_TELEGRAM_CHAT_ID` | Empty | Staff Telegram chat id that receives safety-critical alerts; empty disables Telegram staff alerts. |
| `SMS_BACKEND` | `console` | SMS backend: console (default, never raises) or http (generic HTTP endpoint). |
| `SMS_HTTP_URL` | Empty | Endpoint URL for SMS_BACKEND=http; receives POST JSON {"to": ..., "text": ...}. |

## Demo seeding (Docker entrypoint)

| Variable | Example | Use |
| --- | --- | --- |
| `SEED_DEMO_DATA` | `0` | Set to 1 to seed demo data once on container start; keep 0 so redeploys never duplicate data. |
| `SEED_DEMO_COUNT` | `50` | Number of demo reports created by seed_demo_data when SEED_DEMO_DATA=1. |
