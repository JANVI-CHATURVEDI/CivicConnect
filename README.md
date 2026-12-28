# CivicConnect

**Report it. Follow it. See it fixed.**

CivicConnect is a college project for reporting public infrastructure problems and following the response. Residents can file a report and track its status, staff can manage work within their assigned jurisdiction, and everyone can explore public results in Civic Pulse.

[Explore the live site](https://civicconnect-z7u1.onrender.com/) · [Run it locally](#run-locally) · [Explore the API](#api)

## What it does

| Experience | Features |
| --- | --- |
| Residents | Report an issue with a category, description, location and photos; see nearby duplicate hints; follow a status timeline; comment and upvote; confirm a fix, rate it or reopen the report. |
| Staff | State and department scoped queues, assignment, status changes, bulk actions, internal notes, map view, CSV export, SLA alerts and service analytics. Officers see their assigned tasks and an optional route planner. |
| Public | Civic Pulse combines a report map, filters, trends, summary metrics and public previews. An optional analyst answers questions about public data, and an optional equity audit compares fix times. |
| Additional workflows | Optional safety escalation, resolution photo checks, similar-issue clusters, translation, Telegram reporting, SMS alerts and statistical fix-time estimates. |

The application uses **Django 5.2**, server-rendered templates, vanilla JavaScript, Leaflet and Django REST Framework. SQLite keeps local setup simple. PostgreSQL is supported for deployment. Redis and RQ can move email and AI work to a worker when configured. Gemini features are optional and controlled by feature flags.

## How a report moves

1. A resident selects a location, describes the problem and submits a report. The form validates the location and photos, and may show duplicate and AI suggestions before submission.
2. Staff review the report, assign an eligible officer and record each status change. Actions are checked against the staff member's state, department and assignment.
3. Staff can attach an after photo when the issue is resolved. The resident can confirm the fix or reopen the report. The timeline preserves the recorded actions.
4. Civic Pulse publishes a limited view of reports and aggregate outcomes. Reporter identity, precise coordinates and internal notes stay out of public responses.

Photo checks require a configured Gemini key. Text-only triage has a deterministic fallback. Automated suggestions never assign, merge or resolve reports on their own.

## Engineering highlights

- **Scoped access.** Server-side permissions apply to pages, API responses, maps, exports and mutations. Citizens see their own reports, officers see assigned work and their routing scope, state admins see their state, and superadmins see the national view.
- **Auditable lifecycle.** Status changes use a transition table, database row locks and `StatusEvent` records in the same transaction. Bulk priority changes also leave an audit event.
- **Controlled uploads.** Images are decoded, size-limited, re-encoded without EXIF metadata and served through a permission-checked media route. Report deletion schedules file cleanup after the database commits. Public photos appear only as derived blurred copies when ready.
- **Operational visibility.** `/healthz` checks liveness and `/readyz` checks the database. The project includes rate limits, security headers, Docker configuration and CI checks for SQLite and PostgreSQL.
- **Optional intelligence.** Rules provide explainable triage. Feature flags enable AI drafts, image checks, resolution verification, safety detection, translation, staff assistance, public-data questions, clustering and statistical predictions. Staff and residents remain responsible for decisions.

## Architecture

```text
Browser and REST clients
        │
        ▼
Django views and API ──► permissions and scoped queries
        │
        ├──► shared report services ──► lifecycle and audit events ──► database
        ├──► public data layer ──► Civic Pulse
        ├──► upload validation ──► protected media
        └──► rules and optional Gemini ──► inline work or Redis/RQ
```

The main boundaries are `reports/permissions.py` for access, `reports/lifecycle.py` for transitions, `reports/services.py` for shared web and API persistence, `reports/public.py` for public-safe data, and `reports/uploads.py` for image handling. `reports/work_queue.py` and `reports/analytics.py` provide staff filters and metrics.

## Run locally

Use Python 3.12 or newer. In PowerShell, copy `.env.example` for development settings, then migrate and seed a sample dataset.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

On macOS or Linux, activate the environment with `source venv/bin/activate` and copy the settings with `cp .env.example .env`.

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

`render.yaml` defines the Docker web service used for the hosted demo. Its required environment variables include `DATABASE_URL`, `GEOCODER_CONTACT_EMAIL`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and `SITE_URL`. The blueprint generates `DJANGO_SECRET_KEY`, disables debug mode and applies migrations through the Docker entrypoint. See `.env.example` for the full settings list.

The blueprint creates a web service. Supply a persistent PostgreSQL database separately. Uploaded media currently uses local filesystem storage, so a public deployment needs persistent private media storage before reports with photos can be relied on across redeploys. Keep `/media/` behind the application's permission checks. Set `GEMINI_API_KEY` for photo checks, configure email delivery as needed, and schedule the escalation and snapshot commands for enabled features. The default Render blueprint runs background work inline.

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
- The hosted service needs persistent media storage for durable photo uploads. The repository's local Docker stack includes a media volume.

The project is designed to make civic work visible while keeping personal report details within the appropriate role and scope.
