# CivicConnect

[Open CivicConnect](https://civicconnect-z7u1.onrender.com/) · [Explore Civic Pulse](https://civicconnect-z7u1.onrender.com/transparency/) · [Run locally](#run-locally) · [Deploy](#deploy)

A resident spots a broken water main, marks its location and sends a photo. A state team assigns the repair. The resident can follow the work, check the result and reopen the report if the leak continues. CivicConnect keeps that history in one place and publishes a limited public record of progress.

[![CivicConnect homepage with the Mumbai skyline, recent reports and service metrics](docs/screenshots/home-current.png)](https://civicconnect-z7u1.onrender.com/)

## See it in action

[Watch the 20-second demo](static/videos/civicconnect-portfolio.mp4) to see the homepage, report submission and Civic Pulse public search.

These screenshots use a local demo database. Select an image to inspect the interface at full size.

| Report an issue | Follow the repair |
| --- | --- |
| ![Guided report form with category choices and location steps](docs/screenshots/report-current.png) | ![Three reporting stages with the first step open](docs/screenshots/journey-current.png) |
| Choose a category, describe the problem and mark the location. | Scroll through Report, Track and Confirm, or select a step directly. |

### Civic Pulse

[![Interactive public map with clustered markers, status counts and a time series](docs/screenshots/pulse-current.png)](https://civicconnect-z7u1.onrender.com/transparency/)

Filter by state, period, category or status. Switch between muted and street colors, expand the map or reset the view. Open a marker to see a public preview. The [report directory](https://civicconnect-z7u1.onrender.com/transparency/reports/) offers a searchable list.

| My reports | Staff work queue |
| --- | --- |
| ![Resident report history in dark mode](docs/screenshots/my-reports-current.png) | ![Staff dashboard with work counts and safety alerts](docs/screenshots/dashboard-current.png) |
| Check open reports and revisit resolved issues. | Find overdue work, review safety alerts and assign reports within your jurisdiction. |

## Technology

Django 5.2 serves HTML and a Django REST Framework API. Leaflet renders maps. GSAP drives the scroll interactions, with static steps for reduced motion. SQLite supports local development. The hosted service uses Render and Supabase PostgreSQL. Redis and RQ are optional.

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

[Environment settings](docs/environment.md) · [Interface design](docs/ui-direction.md)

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
| `GET, POST /api/reports/` | Scoped report list. Create a report with multipart form data and an `image` attachment. |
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

CI runs lint, system checks, migration checks, tests and static collection. It tests against SQLite and PostgreSQL 16. The database concurrency checks require PostgreSQL. Run the suite against a dedicated test database before releasing changes to the report lifecycle.

For a local layout check with Node 22 and Chrome, run the following after starting Django.

```bash
node scripts/visual-check.mjs --url http://localhost:8000/ --width 1440 --height 900 --full false --out shots/home.png
```

## Release checks

1. Confirm the production database and uploaded media are backed up. Keep demo seeding disabled.
2. Verify HTTPS, trusted origins and proxy settings in the hosting environment. Run `python manage.py check --deploy` with production settings.
3. Deploy the tested commit to Render. Check [liveness](https://civicconnect-z7u1.onrender.com/healthz) and [database readiness](https://civicconnect-z7u1.onrender.com/readyz).
4. Open the homepage, Civic Pulse and the report directory. Check the browser's network panel for missing scripts, styles, images and map tiles.

## Routing and overdue reports

New reports use the existing reverse geocoder to check the selected state against the pin. If the check fails or disagrees, staff can review the location in **Manual routing** before assigning an officer. Evaluating official offline state and union territory boundaries is future work.

State admins receive incoming unassigned reports for their state. Active superadmins receive reports that need manual routing or have no active state admin. Schedule `python manage.py escalate_stale_reports` to send overdue unassigned notices to active superadmins. Each notice is recorded once per report and SLA deadline. The dashboard shows overdue flags independently of the scheduler.

## Current limits

- A new report requires a photo. During a checker outage the report is saved and its photo stays private while staff review it. Public title redaction covers recognisable contact details and personal identifiers. Avoid including other private details in titles.
- Public photo blurring and resolution verification are best-effort signals. Staff can withhold a public photo, and a verification result does not change the report status automatically.
- Fix-time estimates, breach risk, hotspots and the equity audit describe historical reports. They are not guarantees or forecasts.
- Escalation, briefings and snapshots need an external scheduler. Without Redis, optional background tasks run inline.
- Existing uploads on Render's local filesystem must be backed up and moved to private Supabase Storage before the storage switch. Missing files cannot be recovered from their database paths.

## Design credits

The category motion adapts the 3D testimonials pattern by sean0205. The reporting sequence adapts Works Wheel by crafterui. Both references came from [21st.dev](https://21st.dev/inspiration). Icons come from Keyline and Lucide. The map displays Esri tiles with attribution on the map.
