# CivicConnect

**Report it. Follow it. See it fixed.**

CivicConnect turns a civic complaint into a visible record. Residents report damaged public infrastructure and follow each update. Staff manage the work within their jurisdiction. Civic Pulse gives everyone a public view of reported issues and outcomes. The live application runs on Render with Supabase PostgreSQL.

[Explore the live site](https://civicconnect-z7u1.onrender.com/) · [See the screenshots](#see-it-in-action) · [Run it locally](#run-locally)

## See it in action

[![CivicConnect homepage showing the reporting journey and live public statistics](docs/screenshots/home-current.png)](https://civicconnect-z7u1.onrender.com/)

The screenshots below were captured from the current application with local sample data. Counts and report titles change with the connected database.

| Public data explorer | Resident report form |
| --- | --- |
| ![Civic Pulse filters, public metrics and report map](docs/screenshots/pulse-current.png) | ![Guided civic issue report form](docs/screenshots/report-current.png) |

| Resident report history | Staff operations |
| --- | --- |
| ![Resident report list with live statuses](docs/screenshots/my-reports-current.png) | ![Staff work queue with scoped counts and attention alerts](docs/screenshots/dashboard-current.png) |

## What it does

| Experience | Features |
| --- | --- |
| Residents | Report an issue with a category, description, location and photos; see nearby duplicate hints; follow a status timeline; comment and upvote; confirm a fix, rate it or reopen the report. |
| Staff | State and department scoped queues, assignment, status changes, bulk actions, internal notes, map view, CSV export, SLA alerts and service analytics. Officers see their assigned tasks and an optional route planner. |
| Public | Civic Pulse combines a report map, filters, trends, summary metrics and public previews. An optional analyst answers questions about public data, and an optional equity audit compares fix times. |
| Additional workflows | Optional safety escalation, resolution photo checks, similar-issue clusters, translation, Telegram reporting, SMS alerts and statistical fix-time estimates. |

The application uses **Django 5.2**, server-rendered templates, vanilla JavaScript, Leaflet and Django REST Framework. SQLite supports local development; the hosted deployment uses Supabase PostgreSQL and a Render Docker web service. Redis and RQ can move email and AI work to a worker when configured. Gemini features are controlled by feature flags.

## How a report moves

1. A resident selects a location, describes the problem and submits a report. The form validates the location and photos, and may show duplicate and AI suggestions before submission.
2. Staff review the report, assign an eligible officer and record each status change. Actions are checked against the staff member's state, department and assignment.
3. Staff can attach an after photo when the issue is resolved. The resident can confirm the fix or reopen the report. The timeline preserves the recorded actions.
4. Civic Pulse publishes a limited view of reports and aggregate outcomes. Reporter identity, precise coordinates and internal notes stay out of public responses.

Photo checks require a configured Gemini key. Text-only triage has a deterministic fallback. Automated suggestions are recorded as suggestions. Staff make assignment and resolution decisions.

## Engineering highlights

- **Scoped access.** Server-side permissions apply to pages, API responses, maps, exports and mutations. Citizens see their own reports, officers see assigned work and their routing scope, state admins see their state, and superadmins see the national view.
- **Auditable lifecycle.** Status changes use a transition table, database row locks and `StatusEvent` records in the same transaction. Bulk priority changes also leave an audit event.
- **Controlled uploads.** Images are decoded, size-limited, re-encoded without EXIF metadata and served through a permission-checked media route. Report deletion schedules file cleanup after the database commits. Public photos appear only as derived blurred copies when ready.
- **Public data boundary.** `reports/public.py` excludes flagged reports and exposes rounded map coordinates. Reporter identity, contact details, exact locations and internal notes stay in authenticated workflows.
- **Operational visibility.** `/healthz` checks liveness and `/readyz` checks the database. The project includes rate limits, security headers, Docker configuration and CI checks for SQLite and PostgreSQL.
- **Optional intelligence.** Rules provide explainable triage. Feature flags enable AI drafts, image checks, resolution verification, safety detection, translation, staff assistance, public-data questions, clustering and statistical predictions. Staff and residents remain responsible for decisions.

### Roles and workflow

| Role | Scope | Typical actions |
| --- | --- | --- |
| Resident | Own reports and public Civic Pulse data | File, follow, comment, upvote, confirm or reopen a resolution |
| Officer | Assigned reports and state/department routing scope | Work assigned issues, update status, add an after photo |
| State admin | Reports in their state | Triage, assign, bulk update, review alerts and export |
| Superadmin | National staff view | Review cross-state operations and manage staff accounts |

The report lifecycle moves through reported, acknowledged, assigned, in progress, resolved and citizen confirmed states. A resident can reopen a resolved issue. `reports/lifecycle.py` validates every transition and writes its audit event atomically. The same service and permission rules are used by the web UI, bulk operations and REST API.

### Optional capabilities

Feature flags in `.env.example` control the advanced workflows:

- **Quick report and AI triage** suggest a category, priority and draft from text. Photo-assisted drafting and photo checks use Gemini. Suggestions are visible before submission.
- **Safety lane** raises urgent hazards for staff acknowledgement, applies a short target and records escalation or a reasoned downgrade.
- **Resolution verification** compares the original and after photos with location and optional vision signals. Suspicious results prompt staff review.
- **Prediction and equity** use resolved-report history for fix-time ranges, SLA risk, seasonal hotspots and a coarse-area fix-time audit.
- **Clustering and Civic Pulse analyst** propose related issue groups and answer supported questions over public report data.
- **Translation, copilot and channels** support selected multilingual text, staff draft assistance, route planning and an optional Telegram reporting flow.

These features depend on their configured providers, flags and scheduled commands. The defaults are documented in `.env.example`.

## Architecture

```text
Browser and REST clients
        │
        ▼
Django views and API ──► permissions and scoped queries
        │
        ├──► shared report services ──► lifecycle and audit events ──► Supabase PostgreSQL
        ├──► public data layer ──► Civic Pulse
        ├──► upload validation ──► protected media
        └──► rules and optional Gemini ──► inline work or Redis/RQ
```

The main boundaries are `reports/permissions.py` for access, `reports/lifecycle.py` for transitions, `reports/services.py` for shared web and API persistence, `reports/public.py` for public-safe data, and `reports/uploads.py` for image handling. `reports/work_queue.py` and `reports/analytics.py` provide staff filters and metrics. `reports/tasks.py` dispatches optional background work after commit.

## Run locally

Use Python 3.12 or newer. Local development uses SQLite unless `DATABASE_URL` or `POSTGRES_DB` is set. In PowerShell, copy `.env.example` for development settings, then migrate and seed a sample dataset.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

On macOS or Linux, activate the environment with `source venv/bin/activate`. Copy the example settings with `cp .env.example .env` when no `.env` exists.

The local seed creates `demo_citizen1`, `demo_admin_up` and `demo_off_up` with the password `DemoPass123!`. They demonstrate the resident, state-admin and officer workflows. Do not use these accounts in a public deployment.

For the local Docker stack with PostgreSQL, Redis, a worker and persistent volumes, set a strong `DJANGO_SECRET_KEY` and a real `GEOCODER_CONTACT_EMAIL` in `.env`, then run `docker compose up --build`.

## API

The Django REST Framework API uses session authentication and the same report validation and access rules as the web application.

| Endpoint | Purpose |
| --- | --- |
| `GET, POST /api/reports/` | Scoped, paginated reports and report creation |
| `GET /api/reports/<id>/` | Report detail within the caller's scope |
| `GET /api/stats/` | Public aggregate statistics |
| `GET /api/public-map-data/` | Public map points with reduced location precision |
| `GET /transparency/report/<id>/` | Public-safe report preview |
| `GET /healthz`, `GET /readyz` | Liveness and database readiness |

## Deploy

The [live application](https://civicconnect-z7u1.onrender.com/) runs as a Docker web service on Render and stores application data in Supabase PostgreSQL. `render.yaml` defines the web service and its environment variables; it does not create the Supabase database. The Render service receives the Supabase connection string through `DATABASE_URL`. The blueprint generates `DJANGO_SECRET_KEY` and sets `DJANGO_DEBUG=False`. The Docker image collects static files at build time, and its entrypoint waits for the database and applies migrations before starting Gunicorn.

To configure the same deployment, create a Supabase project, obtain its PostgreSQL connection string, deploy the Render blueprint, and set the service's environment variables in Render. Keep the database URL and other secrets out of the repository. See `.env.example` for optional settings and local defaults.

| Setting | Production use |
| --- | --- |
| `DATABASE_URL` | Supabase PostgreSQL connection string, with TLS enabled |
| `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL` | Render hostname, HTTPS origin and public base URL |
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG` | Unique secret and `False` for debug mode |
| `GEOCODER_CONTACT_EMAIL` | Real contact address required by the production configuration |
| `GEMINI_API_KEY` | Required for photo checks; other AI workflows are enabled separately |
| `REDIS_URL`, `BACKGROUND_TASKS` | Optional shared cache and queued background work |

Supabase PostgreSQL stores reports, while Supabase Storage can hold uploaded photos. Create a **private** bucket named `civicconnect-media`, then set `SUPABASE_STORAGE_BUCKET`, `SUPABASE_STORAGE_URL` and `SUPABASE_STORAGE_SECRET_KEY` on the Render service. Get the project URL and server-only secret key from Supabase Settings. The three settings activate the storage backend together; without them, local filesystem storage remains the default. Uploaded files continue to use CivicConnect's permission-checked `/media/` route, so only approved blurred copies are public.

Back up any photos still available on the current Render instance before changing storage or redeploying. Switching backends does not migrate existing files, and a database path cannot restore a lost image. Set `GEMINI_API_KEY` for photo checks, configure email delivery as needed, and schedule the escalation and snapshot commands for enabled features. The default Render blueprint runs background work inline.

## Verify

```bash
python -m ruff check .
python -m ruff format --check .
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test reports --noinput
python manage.py collectstatic --noinput
```

CI runs lint, system checks, migration checks, tests and static collection. It tests against SQLite and PostgreSQL 16. The latest local verification passed **491 tests on PostgreSQL** and **491 on SQLite**, where two PostgreSQL concurrency tests were skipped.

## Current limits

- Photo submission depends on a working Gemini image check. Text-only suggestions retain their rules fallback.
- Public photo blurring and resolution verification are best-effort signals. Staff can withhold a public photo, and a verification result does not change the report status automatically.
- Fix-time estimates, breach risk, hotspots and the equity audit describe historical reports. They are not guarantees or forecasts.
- Escalation, briefings and snapshots need an external scheduler. Without Redis, optional background tasks run inline.
- Existing uploads on Render's local filesystem must be backed up and moved to private Supabase Storage before the storage switch. Missing files cannot be recovered from their database paths.

The project is designed to make civic work visible while keeping personal report details within the appropriate role and scope.
