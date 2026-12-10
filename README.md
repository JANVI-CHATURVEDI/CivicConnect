# CivicConnect

**Civic reporting that shows its work.** Citizens report public infrastructure problems, staff resolve them through an auditable lifecycle, and everyone can explore the same non-sensitive data in Civic Pulse. AI triage is an optional assistant — never a verdict.

Built with Django 5.2, server-rendered templates, a small vanilla-JS layer, Leaflet, and optional Gemini analysis.

> **Demo credentials** (after `seed_demo_data`), password `DemoPass123!`:
> `demo_superadmin`, `demo_admin_up`, `demo_off_up`, `demo_citizen1`

![CivicConnect home page](docs/screenshots/home.jpeg)

## What is in the build

| Area | Behaviour |
|---|---|
| Reporting | Photo upload, category, description, map pin, address lookup, duplicate hints, AI suggestions shown *before* submission |
| Tracking | Citizen dashboard, status timeline, comments, upvotes, resolution photo, confirm/reopen with rating |
| Staff workflow | Scoped dashboard, assignment, status transitions, bulk actions, CSV export, internal notes, SLA alerts, service analytics |
| Civic Pulse | Public map with marker clustering and density, filters, summary metrics, 6/12-month trend, accessible list of reports, public preview dialog |
| Transparency | Every public field is deliberately chosen; exact coordinates, reporter identity and internal notes never leave the server |
| Operations | Docker entrypoint with DB wait, `/healthz` + `/readyz`, CI lint/test/migration gates, structured logging, security headers |

### Screenshots

| Civic Pulse explorer | Operations dashboard |
|---|---|
| ![Civic Pulse](docs/screenshots/civic-pulse.jpeg) | ![Operations dashboard](docs/screenshots/dashboard.jpeg) |

| Report form with map | Report detail & timeline |
|---|---|
| ![Report form](docs/screenshots/report-location.jpeg) | ![Report detail](docs/screenshots/report-detail.jpeg) |

| Citizen report list |
|---|
| ![My reports](docs/screenshots/my-reports.jpeg) |

Screenshots come from the seeded demo data set at a desktop viewport (roughly 1000–1112 px wide). Layouts collapse to a single column below 1020 px, where the navigation also becomes a keyboard-operable menu.

## Roles and scope

Roles live on `Profile`; every queryset and mutation re-checks them server-side. Templates hide actions for clarity, but they are not the security boundary.

| Role | Can see | Can do |
|---|---|---|
| Citizen | Own reports only, plus public Civic Pulse data | Create, edit, delete own reports, comment, upvote, confirm/reopen a resolved report, rate the resolution |
| Field Officer | Assigned reports, plus reports in their state **and** department | Move assigned reports through the lifecycle, comment, resolve |
| State Admin | Reports in their own state only | Acknowledge, assign eligible officers, progress, resolve, bulk actions, CSV export, internal notes |
| Super Admin | All reports and staff surfaces | Everything above, any state, staff console, promote/demote admins |

Important details:

- **Assignment requires POST** and an eligible officer: same state, matching department when both are set. A cross-state or wrong-department officer is rejected even if the form is hand-crafted.
- **Officers cannot change status of reports they do not own**; admins cannot act outside their state.
- **Citizens only confirm or reopen their own resolved/confirmed reports.** Resolution timestamps are preserved when a resolution is confirmed.
- **All mutations are POST + CSRF protected.** GET on a mutation endpoint returns 405.
- **Staff scope is centralised** in `reports/permissions.py` and reused by the dashboard, maps, CSV export, analytics, API and bulk actions, so the surfaces cannot drift apart.

## Report lifecycle

```mermaid
stateDiagram-v2
    [*] --> reported
    reported --> acknowledged
    reported --> assigned
    reported --> progress
    reported --> resolved
    acknowledged --> assigned
    acknowledged --> progress
    acknowledged --> resolved
    assigned --> acknowledged
    assigned --> progress
    assigned --> resolved
    progress --> resolved
    resolved --> confirmed
    resolved --> progress
    confirmed --> reopened
    resolved --> reopened
    reopened --> acknowledged
    reopened --> assigned
    reopened --> progress
    reopened --> resolved
    confirmed --> progress
```

The transition table lives in `reports/lifecycle.py`; the role rules are layered on top by `allowed_transitions`. Every accepted change writes a `StatusEvent` inside the same database transaction as the status update, so the timeline cannot disagree with the report.

**SLA targets** (`reports/constants.py`): critical 24 h, high 48 h, medium 5 days, low 10 days. `sla_due` is set at creation and reset on reopen; `escalate_stale_reports` emails a digest of breached or stale high-priority reports.

## Architecture

```mermaid
flowchart LR
    Citizen --> Web[Django views + templates]
    Web --> Lifecycle[reports.lifecycle]
    Web --> Perms[reports.permissions]
    Web --> AI[reports.ai.service]
    AI -->|key configured| Gemini[Gemini API]
    AI -->|missing key / error / bad JSON| Rules[Deterministic rule engine]
    AI --> Report[(Report + AIAnalysis + StatusEvent)]
    Web --> Public[reports.public]
    Public --> Cache[(Django cache, 5 min)]
    Public --> Pulse[Civic Pulse map + metrics]
    Staff --> Web
    API[REST API /api] --> Lifecycle
    API --> AI
    API --> Perms
```

- `reports/views.py` — HTML workflows, staff surfaces, public endpoints, exports, health checks.
- `reports/api.py` — DRF viewset sharing the same validation, triage and permissions.
- `reports/lifecycle.py` — transition matrix and atomic status events.
- `reports/permissions.py` — role/report scope, visibility, eligibility.
- `reports/public.py` — public-safe queryset, filters, metrics, trends, caching.
- `reports/uploads.py` — image validation, EXIF GPS extraction, metadata stripping, thumbnails.
- `reports/ai/` — Gemini client, deterministic rule engine, duplicate detection, service layer.
- `templates/` + `static/css/app.css` + `static/app.js` — one design system, no CSS framework.

## Civic Pulse: data and privacy

Civic Pulse (`/transparency/`) is built from real report rows, not curated demo numbers.

**Included:** reports where `needs_review = False` and `flag_reason != "spam"`.

**Public fields only:** id, title, category, status, state, rounded coordinates, created date, and whether a resolution exists. The JSON endpoints are tested to contain no reporter name, email, phone, street address, description, internal note, or exact coordinate.

**Coordinate handling:** latitude and longitude are rounded to **three decimal places** (roughly 100 m at Indian latitudes) before release. Exact points stay available only to the reporter and authorised staff.

**Metrics are operational, not proof of quality:**

- total / resolved / open counts over the selected period;
- resolved share and overdue share (open reports past `sla_due`);
- median and average resolution hours (median computed in Python for SQLite compatibility, capped at 5,000 resolved rows);
- monthly trend for the last 6 or 12 months;
- category and status breakdowns.

**Filters:** period (30 d, 90 d, 12 months, all time), state, category, status. The API applies the identical filters. The server renders an accessible text list of the same points so the map is not the only way to consume the data.

**Caching:** the dashboard payload is cached for 5 minutes under a key derived from the filters. LocMem is the default; point `CACHE_BACKEND` at Redis or Memcached for multi-process deployments.

**Density and clustering:** Leaflet marker clustering groups nearby points as you zoom out, and circle markers scale with local report density. The public preview dialog (`/transparency/report/<id>/`) returns a 404 for flagged or spam reports.

## AI triage: transparent and optional

`reports/ai/service.py::analyze_report_full` orchestrates:

1. **Gemini** (optional) with structured JSON output, bounded retries (3 total attempts), timeout from `GEMINI_TIMEOUT_S`, and strict output normalisation: category must be known, priority must be one of four labels, severity is clamped to 0–100, hazards/caption are length-limited, and URLs are not accepted.
2. **Deterministic rule engine** as the fallback whenever the key is absent, the request fails, the response is malformed, or the schema is invalid.

Both paths still run the rule engine for urgency, sensitivity, language detection, priority scoring, duplicate detection and department routing. Gemini can only shift the priority label when its own label is within one band of the computed score.

**Provenance is stored, not hidden.** Each `AIAnalysis` row records source (`gemini` or `rules`), model name, latency, confidence, the normalised payload, and a fallback reason such as `no_key_or_empty_input`, `http_429`, `timeout`, `bad_json` or `schema_mismatch`. The report detail page labels the block **"Suggestion only"** and shows the source, model, confidence and fallback reason.

**Priority score** is 0–100, combining severity, keyword urgency, category weight, sensitive-content signals, upvotes, age and nearby duplicate density. The score and its reason list are stored on the report.

**Duplicates** use a bounding-box prefilter, Haversine distance and token similarity; matches are surfaced as hints and never auto-merge reports.

**Rate limits:** `/api/ai-suggest/` uses `AI_SUGGEST_RATE_LIMIT` (default `30/h` per IP). Address lookup is login-only, GET-only, and separately rate-limited. Missing `GEMINI_API_KEY` is a supported mode, not an error: the demo works fully offline with deterministic rules.

**Geocoding** uses free OpenStreetMap Nominatim first (no key), with optional Geoapify fallback via `GEOAPIFY_API_KEY`. Results are validated against coordinate ranges and the state list before being trusted.

## Uploads

`reports/uploads.py` enforces, server-side:

- 5 MB maximum (`MAX_UPLOAD_BYTES`);
- JPEG, PNG or WEBP only, verified by decoding the image rather than trusting the extension or MIME header;
- minimum 32 × 32 px and a 24-megapixel decompression limit;
- EXIF GPS is extracted for the location pin **before** metadata is stripped;
- images are re-encoded to JPEG, saved under a random UUID filename, and paired with a thumbnail;
- a rejected upload produces a field error, never a partial report.

## REST API

Session-authenticated DRF endpoints; the browsable API is available at `/api/`.

| Endpoint | Methods | Notes |
|---|---|---|
| `/api/reports/` | GET, POST | Citizens see their own; staff see their scope. POST applies triage, SLA, `StatusEvent`, and ignores client-supplied status/priority/department. |
| `/api/reports/<id>/` | GET | Scoped exactly like the web detail view. |
| `/api/stats/` | GET | Public totals over the public-safe queryset. |
| `/api/public-map-data/` | GET | Public Civic Pulse points with rounded coordinates. |
| `/transparency/report/<id>/` | GET | Public-safe preview; 404 for flagged/spam. |
| `/healthz` | GET | Liveness, no database dependency. |
| `/readyz` | GET | Readiness, performs a database query. |

Validation is shared with the web UI: 4–160 character titles, 4,000 character descriptions, paired latitude/longitude with range checks, and a required description for `other`. Throttles default to **300/hour authenticated** and **60/hour anonymous** (`API_THROTTLE_USER`, `API_THROTTLE_ANON`).

## Local setup

Requires Python 3.12+.

**Windows (PowerShell):**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

**macOS / Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

`--offline` skips live Gemini calls during seeding. Seeding is deterministic and skips automatically when demo reports already exist, so restarting the app never piles up duplicates. To rebuild only demo data, use `seed_demo_data --reset`; this deletes `demo_*` users and their reports, not other data.

`run_project.sh` / `run_project.bat` wrap the same steps for a quick first run. Their seed step becomes a no-op once demo reports exist.

## Configuration

Copy `.env.example` to `.env`. Every value has a safe local default.

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | dev sentinel | Refuses to boot with `DEBUG=False` and a default key |
| `DJANGO_DEBUG` | `True` | Debug mode |
| `DJANGO_ALLOWED_HOSTS` | `*` in debug | Comma-separated hosts |
| `CSRF_TRUSTED_ORIGINS` | empty | Required behind an HTTPS proxy |
| `DATABASE_URL` | SQLite | Postgres URL; SSL auto-enabled for non-local hosts |
| `GEMINI_API_KEY` | empty | Optional; empty selects rule-engine fallback |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model identifier |
| `GEMINI_TIMEOUT_S` | `12` | Per-request timeout |
| `AI_SUGGEST_RATE_LIMIT` | `30/h` | Per-IP suggestion limit |
| `API_THROTTLE_USER` / `API_THROTTLE_ANON` | `300/hour` / `60/hour` | DRF throttles |
| `CACHE_BACKEND` / `CACHE_TIMEOUT` | LocMem / `300` | Civic Pulse cache |
| `SENTRY_DSN` | empty | Optional error reporting, PII disabled |
| `EMAIL_BACKEND` | console | SMTP settings for password reset and escalation digests |
| `SEED_DEMO_DATA` | `0` | Docker entrypoint seeding switch |
| `SEED_DEMO_COUNT` | `50` | Reports created when seeding is enabled |
| `SECURE_PROXY_SSL_HEADER` / `USE_X_FORWARDED_HOST` | `False` | Trust proxy headers only when your proxy sets them |

Security defaults: HSTS, secure cookies and SSL redirect activate when `DEBUG=False`; `X_FRAME_OPTIONS=DENY`, `nosniff`, same-origin referrer and opener policies are always on. File uploads are capped at 6 MB at the request layer and 5 MB in validation.

## Deployment

```bash
docker compose up --build
```

`docker-compose.yml` runs Postgres 16 and the app, waits for a healthy database, applies migrations, optional seed data, then starts Gunicorn behind the app health check. The image collects static files at build time and serves them through WhiteNoise.

Before exposing it publicly:

1. Set a strong `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, real `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`.
2. Terminate TLS at your proxy and enable `SECURE_SSL_REDIRECT` / secure cookies.
3. Use a managed Postgres `DATABASE_URL` and a shared cache backend if you run more than one process.
4. Schedule `python manage.py escalate_stale_reports` hourly (cron, systemd timer, or Windows Task Scheduler).
5. Keep `SEED_DEMO_DATA=0` in production.

## Quality gates

```bash
python -m ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test reports --noinput
python manage.py collectstatic --noinput
```

The CI workflow (`.github/workflows/ci.yml`) runs the same steps, with **no `|| true` escape hatches**. The suite covers the transition matrix, cross-state/cross-department access, assignment eligibility, POST-only mutations, bulk actions, upload limits, public-field privacy, coordinate rounding, caching, API validation/triage, AI normalisation and page rendering for every role. 84 tests pass locally on SQLite; CI runs the same suite, and the Docker stack exercises Postgres at runtime.

`Makefile` shortcuts: `make install`, `make migrate`, `make seed`, `make lint`, `make check`, `make migrations-check`, `make test`, `make ci`.

## Design decisions and trade-offs

- **One CSS system.** The old multi-file CSS/JS stack was removed in favour of `static/tokens.css`, `static/css/app.css` and `static/app.js`. Simpler to reason about, no build step, but less convenient than a component framework.
- **Server-rendered first.** Pages and forms work without JavaScript; the map, live suggestions, clustering and dialogs progressively enhance them.
- **Rules before models.** The deterministic engine is the baseline, so the app is testable, explainable and offline-capable. Gemini adds language and image understanding only when configured.
- **Public by construction.** Public data is produced by a dedicated module and tested for field leakage, rather than filtering a full serializer at the last moment.
- **Explicit lifecycle.** A single transition table prevents the UI, bulk actions and API from disagreeing about what a state change means.
- **No background worker.** Escalation is a management command, keeping deployment small; production needs an external scheduler.
- **SQLite locally, Postgres in Docker.** Keeps onboarding fast while exercising the real deployment path. Metric medians are computed in Python because SQLite lacks percentiles.

## Known limitations

- Escalation is cron-driven, not a queue/worker; there are no retries or delivery receipts for email.
- Bulk actions are atomic per request but not resumable; very large selections should be split.
- The public trend uses monthly buckets; it is a transparency view, not a statistical model.
- Duplicate detection is heuristic and never merges reports automatically.
- Gemini output is normalised and labelled as a suggestion, but it is still a third-party service: review its terms before sending citizen text or images in a real deployment.
- Demo photos are procedurally generated placeholders, not real infrastructure photos.
- Search is `icontains`-based; there is no full-text index yet.
- Tests run on SQLite by default; Postgres-specific behaviour is exercised through Docker rather than the local suite.

## Repository map

```
civicconnect/          settings, root URLs, WSGI
reports/
  views.py             HTML workflows + public endpoints + health checks
  api.py               DRF viewset and stats
  lifecycle.py         transition matrix + atomic audit events
  permissions.py       role scope and eligibility
  public.py            public-safe data, metrics, trends, caching
  uploads.py           image validation and sanitisation
  ai/                  Gemini client, rules, duplicates, service layer
  management/commands/ seed_demo_data, escalate_stale_reports
templates/             one template set, no duplicated nav
static/                tokens.css, css/app.css, app.js, images
docs/screenshots/      README screenshots
Dockerfile             python:3.12-slim + Gunicorn
docker-entrypoint.sh   DB wait, migrate, opt-in seed, exec
docker-compose.yml     Postgres + web with health checks
.github/workflows/     lint, checks, migration drift, tests, collectstatic
```
