# CivicConnect

**Report it. Follow it. See it fixed.**

CivicConnect is a college project built around a practical problem: residents can report damaged public infrastructure, but they rarely get a clear view of what happens next. The application connects reporting, staff action, and public accountability in one workflow. Residents follow each status change, staff work from a scoped operations queue, and anyone can explore non-sensitive results in Civic Pulse.

**Live site** [civicconnect-z7u1.onrender.com](https://civicconnect-z7u1.onrender.com/) · **Stack** Django 5.2, PostgreSQL or SQLite, server-rendered templates, vanilla JavaScript, Leaflet, optional Gemini, Redis and RQ.

The live site is a hosted demonstration. Features that need external services depend on its environment configuration. The source includes a local demo dataset for exploring every role.

## Start here

- [Features](#what-is-in-the-build) and [screenshots](#screenshots) show the resident, staff, and public experiences.
- [Demo walkthrough](#demo-walkthrough) gives a short route through the product.
- [Architecture](#architecture) explains the Django modules and data flow.
- [Local setup](#local-setup) and [configuration](#configuration) cover development.
- [Deployment](#deployment), [quality gates](#quality-gates), and [known limitations](#known-limitations) cover operation and verification.

For a local tour, follow [local setup](#local-setup) and seed the demo data.

![CivicConnect home page](docs/screenshots/home.jpeg)

## What is in the build

| Area | Behaviour |
|---|---|
| Resident reporting | Guided report form, category and description, map pin or verified address, multi-photo upload, duplicate hints, text-only rule fallback, optional AI draft and photo checks |
| Follow-up | Personal report list, status timeline, comments, upvotes, after photo, resolution confirmation or reopening, rating, and an optional estimate based on past fixes |
| Staff operations | State and department scoped queues, assignment, status transitions, bulk actions, internal notes, CSV export, SLA alerts, high-risk filter, route planning, and service analytics |
| Public accountability | Civic Pulse map, location/category/status filters, trends, public previews, optional natural-language questions, and a fix-time equity audit |
| Safety and quality | Safety-critical escalation, acknowledgement and audit trail, optional resolution-photo verification, proposed issue clusters, and optional translation |
| Channels | In-app and email updates, optional Telegram reporting and staff alerts, optional SMS integration |
| Production foundations | PostgreSQL support, Docker and Render configuration, health and readiness checks, role permissions, rate limits, security headers, and CI on SQLite and PostgreSQL |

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

These repository screenshots were captured with seeded demo data and may differ from the current live interface. The shared navigation supports light and dark themes, smaller screens, and role-specific account links. The homepage presents public statistics, recent reports, and a keyboard-accessible walkthrough.

## Demo walkthrough

A short tour using the seeded demo data:

1. **Home** — browse live reports or use “How it works” to trace an example filing through to repair.
2. **File a report as a citizen** — upload a photo, write in English/Hindi/Hinglish, pick the map pin; the AI panel suggests a category, priority score and reasons (rules-only when no Gemini key is configured).
3. **Duplicate hint** — similar nearby reports appear with an upvote shortcut instead of auto-merging.
4. **Report detail** — priority score, hazards, timeline, comments, map and resolution actions; the AI block is labelled "Suggestion only".
5. **State admin dashboard** — daily briefing card, safety-critical banner when relevant, assignment to an eligible officer, bulk actions and exports.
6. **Officer My Tasks** — SLA countdown/risk, route planning, resolution photo upload and resolve.
7. **Citizen confirm and rate** — confirm a resolved report with a star rating or reopen it; reopening notifies responsible staff.
8. **Civic Pulse and transparency** — public map, filters, metrics, "Ask Civic Pulse" analyst and the fix-time equity audit.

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

**Lifecycle guarantees:** status transitions lock the report row inside a transaction (`select_for_update`) and write their `StatusEvent` in that same transaction, so the timeline cannot disagree with the report. Status/assignment fields are read-only in Django admin so the lifecycle cannot be bypassed there. Bulk updates lock each report and write audit events for priority changes too. Reopening notifies responsible staff (assigned officer, state admins, superadmins) - never the reporter - and status-change emails go to the reporter. Email delivery is best-effort; with `BACKGROUND_TASKS=True` and `REDIS_URL` configured, email and AI work are queued through RQ after commit, otherwise they run inline.

**Account security:** passwords use Django's four validators (`UserAttributeSimilarityValidator`, `MinimumLengthValidator` min 8, `CommonPasswordValidator`, `NumericPasswordValidator`). Session-authenticated web flows and the API share cache-backed rate limits for sign-in, sign-up, report creation, comments, AI suggestions and address lookup. API list responses are paginated (`API_PAGE_SIZE`, default 20).

**Open redirects:** login honours only safe `next` URLs. CSV exports neutralise spreadsheet formula prefixes, and admin list editing cannot mutate lifecycle fields.

**Infrastructure:** Docker runs as a non-root user with a persistent media volume and a healthcheck. Compose refuses to start without a real `DJANGO_SECRET_KEY`; a short or placeholder secret fails fast when `DEBUG=False`. Responses carry `Content-Security-Policy` with no inline-script allowance, `Permissions-Policy`, `Referrer-Policy: same-origin` and `Cross-Origin-Opener-Policy: same-origin`.

Architecture notes: `reports/services.py` holds shared triage and persistence used by both web and API. `reports/notifications.py` handles email and notification delivery. The `/media/` view checks permissions on every request. Anonymous visitors can only read ready blurred photos of public reports. Originals, thumbnails, resolution photos and withheld or flagged uploads require authorization. Deleting a report removes its stored uploads.

The transition table lives in `reports/lifecycle.py`; the role rules are layered on top by `allowed_transitions`. Shared triage/persistence lives in `reports/services.py`, so the web views and API apply the same validation and audit events.

**SLA targets** (`reports/constants.py`): critical 24 h, high 48 h, medium 5 days, low 10 days. `sla_due` is set at creation and reset on reopen; `escalate_stale_reports` emails a digest of breached or stale high-priority reports.

## Architecture

```mermaid
flowchart LR
    Residents[Residents] --> Web[Django views and templates]
    Staff[Staff] --> Web
    Web --> Scope[Role permissions and scoped queries]
    Web --> Services[Shared report services]
    API[Session-authenticated REST API] --> Scope
    API --> Services
    Services --> Lifecycle[Atomic lifecycle and audit events]
    Services --> Triage[Rules and optional Gemini]
    Services --> DB[(SQLite or PostgreSQL)]
    Lifecycle --> DB
    Web --> Media[Permission-checked media]
    Web --> Pulse[Civic Pulse public data]
    Pulse --> DB
    Pulse --> Cache[(Local or shared cache)]
    Services --> Jobs[Inline work or Redis and RQ]
```

- `reports/views.py` — HTML workflows, staff surfaces, public endpoints, exports, health checks.
- `reports/api.py` — DRF viewset sharing the same validation, triage and permissions.
- `reports/lifecycle.py` — transition matrix and atomic status events.
- `reports/permissions.py` — role/report scope, visibility, eligibility.
- `reports/public.py` — public-safe queryset, filters, metrics, trends, caching.
- `reports/prediction.py` — plain-statistics SLA estimates, breach risk, ETA ranges and historical hotspot grouping (no ML libraries).
- `reports/services.py` – shared analysis, apply/persist and AI provenance helpers.
- `reports/notifications.py` / `reports/tasks.py` – citizen/staff notifications and optional bounded background email.
- `reports/ratelimit.py` / `reports/middleware.py` — cache-backed rate limits and CSP/Permissions-Policy headers.
- `reports/uploads.py` — image validation, EXIF GPS extraction, metadata stripping, thumbnails, media access policy.
- `reports/resolution_verify.py` — after-photo resolution checks (rules first, optional Gemini vision, staff-only suggestion).
- `reports/ai/` — Gemini client, deterministic rule engine, duplicate detection, service layer.
- `templates/` + `static/css/app.css` + `static/app.js` — one design system, no CSS framework.

## Civic Pulse: data and privacy

Civic Pulse (`/transparency/`) is built from real report rows, not curated demo numbers.

**Included:** reports where `needs_review = False` and `flag_reason != "spam"`.

**Public fields only:** id, title, category, status, state, rounded coordinates, created date, and whether a resolution exists. The preview page also includes the blurred public image URL only when it is ready. The JSON endpoints are tested to contain no reporter name, email, phone, street address, description, internal note, or exact coordinate.

**Coordinate handling:** latitude and longitude are rounded to **three decimal places** (roughly 100 m at Indian latitudes) before release. Exact points stay available only to the reporter and authorised staff.

**Metrics are operational, not proof of quality:**

- total / resolved / open counts over the selected period;
- resolved share and overdue share (open reports past `sla_due`);
- verified-resolution count and share of resolved reports whose latest automated check passed (`verified_share`), shown beside the resolved metric;
- median and average resolution hours (median computed in Python for SQLite compatibility, capped at 5,000 resolved rows);
- trend aligned to the selected period: daily buckets for 30 days, weekly buckets for 90 days, and 12 monthly buckets for 12 months/all time;
- category and status breakdowns.

**Filters:** period (30 d, 90 d, 12 months, all time), state, category, status. The page and JSON endpoints share one filter validator (`public.clean_public_filters`). The server renders an accessible text list of the same points so the map is not the only way to consume the data.

**Browsing and caching:** the list shows 12 reports per page and keeps the selected filters as you move between pages. The map shows up to 1,500 points. Aggregate metrics are cached per filter set for `CACHE_TIMEOUT` seconds (default 300). The list, map points and preview read the current public queryset, so a flagged report disappears on the next request. Use Redis or Memcached for a shared cache across workers.

**Density and clustering:** Leaflet marker clustering groups nearby points as you zoom out, and circle markers scale with local report density. The public preview dialog (`/transparency/report/<id>/`) returns a 404 for flagged or spam reports and only ever emits the ready blurred public image URL, never the original or old thumbnail. Ready public photos are readable anonymously; originals, thumbnails and withheld images require an authenticated user who can view the report.

## AI triage: transparent and optional

`reports/ai/service.py::analyze_report_full` orchestrates:

1. **Gemini** (optional) with structured JSON output, bounded retries (`GEMINI_MAX_ATTEMPTS`, default 2; retries only timeouts, connection errors, 429s and 5xx responses with backoff and `Retry-After`), timeout from `GEMINI_TIMEOUT_S`, and strict output normalisation: category must be known, priority must be one of four labels, severity is clamped to 0–100, hazards/caption are length-limited, and URLs are not accepted.
2. **Deterministic rule engine** as the fallback whenever the key is absent, the request fails, the response is malformed, or the schema is invalid.

Both paths still run the rule engine for urgency, sensitivity, language detection, priority scoring, duplicate detection and department routing. Gemini can only shift the priority label when its own label is within one band of the computed score. Rule-engine spam/vague signals always win over an optimistic model flag, and unrecognised department names fall back to deterministic routing.

**Provenance is stored, not hidden.** Each `AIAnalysis` row records source (`gemini` or `rules`), model name, latency, confidence, the normalised payload, and a fallback reason such as `no_key_or_empty_input`, `http_429`, `timeout`, `connection_error`, `malformed_json`, `invalid_schema` or `model_unavailable`. The report detail page labels the block **"Suggestion only"** and shows the source, model, confidence and fallback reason.

**Priority score** is 0–100, combining severity, keyword urgency, category weight, sensitive-content signals, upvotes, age and nearby duplicate density. The score and its reason list are stored on the report.

**Duplicates** use a bounding-box prefilter, Haversine distance and token similarity; only public-safe (non-flagged, non-spam) reports are eligible, and hints return bounded `id`, `title` (max 80 chars), `status`, `distance_m` and `similarity` fields. Matches are never auto-merged.

**Rate limits:** `/api/ai-suggest/` uses `AI_SUGGEST_RATE_LIMIT` (default `30/h` per signed-in user). Address lookup is login-only, GET-only, and separately rate-limited (`GEOCODE_RATE_LIMIT`, default `30/hour` per IP). Proxy headers are trusted only when `TRUST_PROXY_HEADERS=True`. Missing `GEMINI_API_KEY` is a supported mode, not an error: text-only triage and text-only quick drafts fall back to deterministic rules, while photo checks and photo-based drafts/reports require Gemini and keep the draft/photo and ask for a retry instead of inventing a title or category.

**Geocoding** uses free OpenStreetMap Nominatim first for the website/API (no key), with optional Geoapify fallback via `GEOAPIFY_API_KEY`; the Telegram address assistant tries Geoapify first when the key is set, then Nominatim. Every geocoder request sends `User-Agent: CivicConnect/1.0 (<GEOCODER_CONTACT_EMAIL>)`; production (`DEBUG=False`) refuses to boot when `GEOCODER_CONTACT_EMAIL` is missing or contains `example.com`. Results are cached, deduplicated, filtered to India and any known state, and a provider that returns HTTP 403/429 rests for 10 minutes.

**Quick draft (`AI_FEATURE_QUICK_REPORT`).** The new-report form shows an optional **Quick draft** panel ("Start with photos" / "Short note") that fills the form with a suggestion for the resident to review and edit; it never submits the report. `POST /api/ai/quick-draft/` is login-only, POST-only with CSRF, and limited per user by `QUICK_DRAFT_RATE_LIMIT` (default `10/hour`). It accepts multipart `images` (also `image`, `photo` or `photos`; each validated and sanitised through `uploads.validate_and_clean_image` without saving), `transcript` (up to 1,500 characters), `lang`, `lat` and `lng`; at least one photo or transcript is required. Transcript text is scrubbed with `scrub_text()` and framed as untrusted data before it and the photos go through the shared gateway schema (`quick_draft`). Returned title (≤120), description (≤800), known category, hazards (≤5), normalised department, ISO language and confidence (0–1) are validated and clamped. **Text-only requests** fall back to deterministic rules when Gemini is unavailable or errors, drafting title and category from the transcript with the message "AI is not available. A basic draft was created from your text. Please check everything before you submit." **Any request with photos requires Gemini:** every photo must be judged a public infrastructure problem (`photo_match: match`) before a draft is filled. An unrelated (`mismatch`) or unclear (`unclear`) photo is refused immediately with an empty draft and a request to send another photo. If Gemini is unavailable or errors, the response keeps the draft empty (no invented title or category), sets `image_check: error` and `retry: true`, and returns "AI could not check the photo right now. Your draft and photo were kept. Please try again."; the browser keeps the resident's typed draft and selected photo and asks them to retry. The response includes the draft, reverse-geocoded location (`source` is `pin`, `exif` or `none`), bounded public-safe duplicate hints, `photo_location_hints`, `ai_source`, `image_check`, `retry`, `failed_index` and `photo_results`. With `AI_FEATURE_PHOTO_LOCATION_HINTS` on (off by default), a verified photo may also return up to 3 short hints copied from visible signage, cleaned server-side to drop people, faces, licence plates, contact details and coordinates; the Telegram bot offers each as a question and never saves it as a location, and photos are never sent to the address assistant. It never creates a report, changes status, merges duplicates or attaches the quick-draft photos to the submitted report. In the browser, AI-filled fields carry an "AI suggested" tag that disappears when edited, and applying a draft over typed text asks first. Voice notes use the browser's Web Speech API when available (nine languages in the picker; the backend accepts eleven), interim text, and fall back to typing; audio is not uploaded to CivicConnect.

**Officer copilot (`AI_FEATURE_COPILOT`).** Staff can request suggestions from a report detail page: `POST /api/copilot/<report_id>/summary/`, `/reply/` and `/resolution-note/`. They require a staff role, check `permissions.can_view_report` (outside-scope reports return 404 and citizens 403), are POST-only with CSRF, and are limited per user by `COPILOT_RATE_LIMIT` (default `20/hour`). Input is bounded to report fields, the last 20 comments (including staff-only notes because the caller is staff) and 20 timeline events; every text field is scrubbed with `scrub_text()`, the reporter's account identifiers are stripped, the context is framed as untrusted `report_data`, and the prompt never includes the reporter's name, email, phone or other identity. Through the shared gateway feature `copilot`, a summary returns up to 6 bullets (what happened, what is pending, next action), a reply is written in the detected report language (at most 120 words, plain words, no date promises unless an SLA date exists), and a resolution note is at most 80 words and includes `[add what was done]` when the record has no facts. With no key, a timeout or invalid output, deterministic templates filled with status, SLA date, category and bounded record facts return a draft labelled `source: template` ("Template"). Each draft is stored in `CopilotDraft`; `used` is set when the officer submits the prefilled comment or status form. Nothing is posted or sent automatically. On the detail page, three buttons insert reply text into `#commentText` and resolution text into `#statusNote`, show "AI draft: review before sending", and put the summary in a collapsible box; the officer still submits the normal form. `GET /api/copilot/my-route/` is for field officers only (rate-limited by `COPILOT_ROUTE_RATE_LIMIT`, default `60/hour`): pure-Python rules order the officer's open assigned reports that have coordinates, with overdue and critical stops first and the rest by nearest-neighbour from optional `start_lat`/`start_lng` (or the first stop), returning distances and a Google Maps directions URL built from coordinates with no API key or tracking. My Tasks has a "Plan my route" button that renders the ordered list and link.

**Civic Pulse analyst and weekly briefing (`AI_FEATURE_ANALYST`).** `POST /api/analyst/` lets anyone ask a plain-language question about public aggregate data (CSRF protected, 300 character maximum, per-IP limits `ANALYST_RATE_LIMIT` default `6/minute` and `ANALYST_DAILY_RATE_LIMIT` default `60/day`, plus the gateway's global daily cap). The model only maps the scrubbed question to a strict intent (metric, group_by, state/category/period filters, optional comparison filters) and later phrases the computed result in one or two sentences; every number is computed by Python from `reports/public.py` (public, non-flagged reports only), and a sentence is rejected unless every number in it appears in the data after rounding. With no key, a timeout, a bad response or a failed number check, a keyword matcher builds the intent and a Python template writes the answer. Groups with fewer than 5 public reports are suppressed (not enough data), the response contains only labels, values, units, aggregate sample size, intent and the fixed note "Based on public aggregate data only", and never report ids, titles, descriptions or coordinates. The Civic Pulse page shows an "Ask Civic Pulse" panel with example chips, an accessible chart (inline SVG built by `static/app.js`) and a text table. `python manage.py generate_weekly_briefing` (also accepts `--week-start YYYY-MM-DD`) computes this week versus last week from public aggregates (volume, resolution rate, median resolution hours, and best/worst category by median hours with the 5-report minimum), asks the gateway for 4–6 neutral sentences, verifies the numbers and falls back to a deterministic template. `PublicBriefing` is unique on `week_start`, so rerunning the command updates that week's single row. The latest briefing is shown on Civic Pulse, and when `AI_FEATURE_ANALYST` is off the endpoint returns 404 and the panel/briefing are hidden.

**SLA prediction and seasonal hotspots (`AI_FEATURE_PREDICTION`).** `reports/prediction.py` uses plain statistics on CivicConnect's own resolved history; no machine-learning libraries and no Gemini calls are involved. History is resolved or confirmed reports from the last 365 days, excluding spam and `needs_review`, with duration measured from `created_at` to `resolved_at`. `estimate(report)` tries `(state, category, priority)`, `(state, category)`, `(category, priority)`, `(category)`, then all history, and uses the first group with at least 20 samples; `confidence` is `min(1, sample_size / 100)` and `level` records the group used. Percentiles are `percentile_cont` on PostgreSQL and the same linear-interpolation definition in Python on SQLite; each group result is cached for 1 hour in the shared cache. When even global history has fewer than 20 samples, no estimate is returned. For open reports, the ETA range subtracts elapsed hours from the p50/p80 values with a 4-hour floor. The report detail page shows "Similar reports are usually fixed in about X to Y days (based on N past reports)." plus "This is an estimate, not a promise." only when an estimate exists; it never promises a calendar date. `breach_risk(report)` uses the same 365-day history, keeps historical durations longer than the report's elapsed hours, returns `None` with fewer than 10 comparable cases, labels under 30% **Low**, 30–60% **Medium**, over 60% **High**, and marks already-overdue open reports **Breached**. Staff dashboards and My Tasks load the history group tables once per request, show an **SLA risk** column/tag with label and percentage, and offer a **High risk** filter. `python manage.py notify_sla_risk` notifies the assigned officer, or state admins when unassigned, once per open report at 70% or higher risk; `Report.risk_notified_at` prevents repeats, and notifications/emails are written after the row update. Schedule it daily, for example with cron `15 7 * * * cd /app && python manage.py notify_sla_risk` or Windows Task Scheduler. `python manage.py compute_hotspots` counts drainage/waterlogging reports (category `water` or drain/waterlog/flood/sewer/storm-water keywords) per 0.01-degree grid cell per month over the last 3 years, skips cells with fewer than 5 reports, and replaces the top 20 rows in `HotspotSnapshot`. Superadmins see them on the national console with the note "Historical pattern, not a forecast." Both commands are no-ops when `AI_FEATURE_PREDICTION` is off, and the related UI, filters and estimates are hidden.

**Root-cause clustering (`AI_FEATURE_CLUSTERING`).** When a report is created and the flag is on, `reports/clustering.py::suggest_clusters(report_id)` is queued after commit (inline when no worker is configured). It compares the new report with open reports in the same category and state created in the last 30 days, excluding spam and `needs_review`, using a bounding box first and then Haversine distance; `score = 0.6 * distance_score + 0.4 * token_similarity`, with candidates inside 150 m scoring 0.55 or more. If a matching candidate already belongs to a confirmed or proposed group, a pending `ClusterSuggestion` is added to that group; otherwise, when at least two high-scoring candidates exist, a proposed `IssueCluster` is created with suggestions for each member. Suggestions are unique per report and group, and detection never links reports, changes statuses, merges or deletes anything. Optional AI naming asks the shared gateway (`feature="clustering"`) for a short title and summary from scrubbed member titles only; with no key, a timeout or invalid output the group keeps the primary report's title and "N similar reports near `<address>`". `python manage.py rebuild_clusters [--limit N]` backfills suggestions for existing open reports (a no-op when the flag is off).

Staff in their `staff_scope` see a **Suggested groups** panel on the dashboard showing members with distance, and can POST Accept, Reject or Remove report (existing groups only). Accept sets `Report.cluster` for the pending members, picks the oldest report as `primary_report`, records `confirmed_by`/`confirmed_at` without changing any report status, and writes an audited `StatusEvent`; Reject and Remove are audited too. **Apply to group** applies an assignment and/or status change to every member in one atomic block with `select_for_update()` row locks, calling the existing `transition_report()` per report; members whose transition or assignment is not allowed are skipped and listed to the officer. Citizens viewing a grouped report see only "Part of a group of N similar reports" and the combined upvote total, never other reporters' titles, names or ids. Civic Pulse exposes only the confirmed open group count ("N grouped issues"), hidden when the flag is off.

**Fix-time equity audit (`AI_FEATURE_EQUITY`).** `reports/equity.py` compares fix times for the same kind of problem without guessing why differences exist. History is public, non-flagged reports with status `resolved` or `confirmed` and a `resolved_at`, created in the last 12 months. Areas are states and coarse 0.05-degree grid cells (about 5 km, keyed `<state>:<lat_cell>:<lng_cell>`, with the cell function in one place). For each report, `ratio = actual_hours / expected_hours`, where expected is the median for the same `(state, category, priority)` group from the prediction feature's stored repair-time tables, falling back to `(category, priority)` when that group has fewer than 20 reports. An area's ratio is the median of its report ratios and is evaluated only with at least 30 reports; smaller areas are hidden from the public page, tables, map data and console. A 95% confidence interval of the median ratio is computed by pure-Python bootstrap (1000 resamples, fixed seed, no quota). An area is labelled **Slower than typical** only if the lower bound is above 1.0 and the median ratio is at least 1.25, **Faster than typical** only if the upper bound is below 1.0 and the ratio is at most 0.8, otherwise **No clear difference**. `EquitySnapshot` stores `computed_at`, `scope` (`state` or `cell`), `key`, `n_reports`, `ratio`, `ci_low`, `ci_high` and `label`; `python manage.py compute_equity` is idempotent for the day and keeps the latest 12 daily snapshot batches (a no-op when the flag is off). Public page `/transparency/equity/` shows the state table, the evaluated cell table with report counts behind every row, a leaflet map of coarse cell squares using the colour-blind-safe Okabe-Ito palette with text labels and a legend (not colour alone), and the explanation "This compares fix times for the same kind of problem. It does not explain why differences exist. More reports come from some areas than others, and reporting habits differ." A neutral 3–5 sentence summary asks the shared gateway (`feature="equity"`) with the scrubbed aggregate JSON framed as untrusted data, verifies every number against the payload, rejects causal claims and role/people names, and falls back to a deterministic template. No report-level data, exact coordinates, reporter identity, officer or department performance is published. When `AI_FEATURE_EQUITY` is on, superadmins see the same state/cell table on the national console and Civic Pulse links to the audit page; when off, the page returns 404 and both are hidden.

### Safety-critical fast lane (`AI_FEATURE_SAFETY_LANE`)

Some reports describe immediate danger: an open manhole, a live wire on the road, a gas leak, a fallen tree, deep flooding, structural collapse risk or a sinkhole. When the flag is on, `reports/safety.py::detect_safety(text, hazards)` checks two independent sources and treats either as enough (OR):

- **Rules.** `reports/safety_keywords.json` holds an extendable keyword list per hazard type in English, Hindi and Hinglish, plus negative phrases for common harmless/fixed wording. Point `SAFETY_KEYWORDS_FILE` at another JSON file with the same shape to extend it without a deploy.
- **AI hazards.** The hazards already returned by triage or the vision step. The model can only add a hazard; it can never clear a rules-based critical flag.

When a report is created or edited, detection runs in the same transaction as the save. On a hit the report gets `safety_critical=True`, `safety_type`, the highest priority and a short SLA of `SAFETY_SLA_HOURS` (default 4). After commit, `reports/notifications.py` alerts the assigned officer, or every officer in the matching state **and** department when unassigned, plus state admins, in-app and by best-effort email. If `STAFF_ALERT_TELEGRAM_CHAT_ID` and `TELEGRAM_BOT_TOKEN` are set a short Telegram alert is sent; opted-in staff with a `Profile.phone` can also receive an SMS through `reports/sms.py`. Alerts contain only the report id, hazard label and a link — never the citizen's text, name or contact details.

Staff in scope see a red banner with the count of unacknowledged critical reports at the top of the dashboard, red row/detail badges, and a **Safety critical** filter. They can POST **I have seen this** to set `safety_ack_at`/`safety_ack_by`, or downgrade a false alarm with a mandatory reason, which clears `safety_critical` and writes an audited `StatusEvent` without deleting history. `python manage.py escalate_safety` (schedule every 5 minutes) notifies state admins and superadmins once when a report is still unacknowledged after `SAFETY_ACK_MINUTES` (default 30), and superadmins once more after double that time. Citizens see a fixed line, "Please stay away from the danger. In an emergency call 112.", which is not presented as an AI result. Civic Pulse may show only the aggregate count of critical reports resolved within their SLA — no locations.

**SMS:** `SMS_BACKEND=console` (default) prints a masked line and never raises; `SMS_BACKEND=http` POSTs JSON `{to, text}` to `SMS_HTTP_URL`. No paid provider is bundled. **Limitations:** keyword matching is deliberately sensitive and will flag some harmless text; negative phrases cover common cases, and staff can downgrade with a reason. Detection is best effort, not a substitute for emergency services.

### Auto-translation (`AI_FEATURE_TRANSLATION`)

A citizen can write in their own language and staff can read it in theirs, while the original text is always kept and one click away. The allowlist in `civicconnect/settings.py` (`SUPPORTED_LANGUAGES`) is `en, hi, bn, ta, te, mr, gu, kn, pa, ml, ur`; unsupported language codes are rejected at the profile form and in `reports/ai/translate.py` (`UnsupportedLanguage`).

`Profile.preferred_language` (default `en`) is editable on `/profile/` (linked from the main navigation for signed-in users) and drives translation targets and notification localisation. `reports/ai/translate.py::translate(text, target_lang, source_lang=None)` looks up a normalised SHA-256 text hash in the shared cache first, then in `TextTranslation` (unique on `content_hash + source_lang + target_lang`, indexed by language pair), and only then calls `reports/ai/gateway.py::call_gemini`. The prompt says to translate only, preserve names, numbers, addresses and emojis, treat the text inside `<source_text>` as untrusted data and ignore instructions inside it, and return JSON `{text, detected_lang}` validated against a strict schema. Outputs shorter than 0.3× or longer than 3× the source are rejected, source text over 6,000 characters falls back, and text already in the target language is returned as is without a gateway call. Translation deliberately does **not** scrub phone numbers, emails or names from the user's own words, because those words are the content; account identifiers are not included in the prompt, and the privacy notices on the report form and profile page disclose this separately from other AI helpers.

Staff reading a report whose detected language differs from their `preferred_language` see the translated title, description and comments lazily via `POST /api/translate/`, labelled `Translated from <language>` with a `Show original` toggle. The endpoint accepts only a positive `report_id` or `comment_id` object reference (never arbitrary text or unknown keys), rejects malformed/ambiguous payloads with 400, enforces `permissions.can_view_report` for that object (403 for citizens outside scope, 404 for staff outside scope and hidden internal notes), requires CSRF, and is rate-limited per user by `TRANSLATION_RATE_LIMIT` (default `60/hour`). All translation JavaScript lives in `static/app.js` and CSS in `static/css/app.css`; no inline scripts are added.

In the staff reply form, ticking `Translate to citizen’s language` stores both `body_original` and `body_translated` (plus `body_translated_lang`) while keeping `Comment.text` as the original text, and offers a `Preview translation` button before posting. Staff-only internal notes are never translated or exposed to citizens. Citizens see a stored translation when it matches their preferred language with a `Show original` toggle, retaining the original in the response; otherwise a staff comment in another language offers a `Translate` button through the same permission-checked endpoint. With no AI key, a timeout, a bad response, a rejected length ratio or a failed call, the original text is returned with the notice `Translation not available right now.` and no translation row is stored. Status-change notifications use a best-effort fast translation (`TRANSLATION_NOTIFY_TIMEOUT_S`, default 2 seconds) for in-app messages and email subject/body in the citizen's preferred language; if translation fails or is disabled the original is sent and delivery never blocks or raises. Public pages never translate automatically. As with other AI features the flag defaults off.

**Limitations:** language detection is rule/script based (Devanagari is treated as Hindi and Hinglish maps to `hi`) and can mislabel short or mixed text; translations are model suggestions cached by source hash and should be reviewed by staff where accuracy matters; preservation of names, numbers and emojis is instructed but not guaranteed by the model; old cached rows are not pruned automatically; and the profile language sets translation and notification preferences, not a full interface localisation.

### Telegram reporting channel (`AI_FEATURE_CHANNELS`)

When `AI_FEATURE_CHANNELS` is on and a bot token is configured, citizens can link a Telegram chat from `/profile/` (**Connect Telegram**) and file reports through the bot. The profile button POSTs to `/channels/telegram/connect/` with CSRF (a GET just redirects back to the profile without creating a code). Linking creates an 8-character lowercase-alphanumeric one-time code from a CSPRNG, valid for 10 minutes, at most 5 codes per user per hour; the profile page builds `https://t.me/<TELEGRAM_BOT_USERNAME>?start=<code>` (falling back to `civicconnect_bot`). Sending `/start <code>` to the bot consumes the code and stores a `ChannelLink` for that chat; invalid or expired codes are rejected, and unlinking/re-linking replaces the chat's previous link.

The bot webhook is `POST /channels/telegram/webhook/<secret>/` (CSRF-exempt because it is a third-party callback, protected by a secret instead). It returns 404 when the feature flag is off or `TELEGRAM_BOT_TOKEN`/`TELEGRAM_WEBHOOK_SECRET` is missing, 403 when either the URL secret or the `X-Telegram-Bot-Api-Secret-Token` header does not match (constant-time compare), 400 for malformed JSON, and 200 for valid updates. Every valid update is answered: unsupported content (stickers, voice notes, video, documents, contacts, polls), group posts, forwarded or edited messages and unknown commands get a short explanation with menu buttons, and any unexpected failure gets a fixed apology with a **Try again** button while the real error is logged without the bot token or user data. Duplicate `update_id` values are ignored for 24 hours through the shared cache (the first copy was already answered). `python manage.py set_telegram_webhook <url> <secret>`, `delete_telegram_webhook` and `set_telegram_commands` call Telegram's API; the secret must also be set as `TELEGRAM_WEBHOOK_SECRET` in the environment.

Supported commands are `/start`, `/new`, `/menu`, `/status <id>`, `/myreports`, `/cancel` and `/help`; the same actions are available as inline buttons (**Report a problem**, **My reports**, **Help**, **Cancel**, **Retry**, **Submit**, **Edit category**, **View status**, **Add another photo**, **New report**). The `/new` flow stores a `ChannelSession` per chat (older than 24 hours is reset) and accepts up to 6 photos per report (up to 5 MB each, downloaded through the Telegram adapter with a 10 s timeout). The bot sends one "Got your photo. Checking it now..." message and edits it with the result instead of adding a second bubble. Every photo is checked with `generate_quick_draft`; an unrelated or unclear photo is refused with a friendly explanation and can be replaced, while an AI failure keeps the draft and photos and offers **Retry** or another photo. No title or category is invented for an image when the check fails; with no `GEMINI_API_KEY` the photo check cannot pass, so the bot does not complete photo reports end to end. After the photos pass, the bot requires a valid location. A typed message goes once to the address assistant (`reports/ai/address_assistant.py`), which returns strict JSON with parsed fields, `language` (`en`, `hi`, `hinglish`, `other`), ordered `search_queries` (up to 5, specific to broad, spelling variants/transliterations, always ending with city/state/India), `missing` (`city`, `area`, `landmark`), one short localised `next_question` and `confidence`; coordinate keys returned by the model are discarded with a warning, prompt text is framed as untrusted data and personal data is scrubbed first, and assistant output never saves coordinates. `reports/geocode.py::search_address_queries` runs the queries in order (Geoapify first when configured, then Nominatim), filters to India and the known state, deduplicates, and shows up to 3 places as buttons plus **None of these**; a candidate is saved only when the resident taps it. If nothing is found the bot asks the assistant's next question, appends the answer to the conversation and repeats; after 3 rounds it offers a pin, Google Maps link, typed coordinates or **Cancel**, keeping the draft and photos throughout. If the assistant is unavailable, out of budget, times out or returns invalid output, deterministic parsing and fixed localised questions still reply. The assistant is capped at one call per message and four per report session. A location pin saves immediately as an explicit location; a Google Maps link (including short links), typed coordinates, and a photo's EXIF GPS are offered only with explicit confirmation (**Yes use this** / **Send my location**) and are never used silently; declining clears the candidate. Link/coordinate candidates are rejected if they are outside India or the chosen state. Missing or invalid EXIF coordinates count as no location; the state comes from geocoding, and when it cannot be determined the bot asks for a state name or code before confirming. With `AI_FEATURE_PHOTO_LOCATION_HINTS` on, a checked photo may offer one visible-signage hint as a question ("I can see 'Sharma Medical' in your photo. Is it near there?") without ever treating it as a location. The summary shows the problem, details, category, location, state and hazards with **Submit** / **Edit category** / **Cancel** buttons. Nothing is created until the user confirms; confirmation re-validates every photo with the shared upload pipeline, runs the same triage and `persist_new_report` as the web/API paths, stores the first photo as `Report.image` and any extra photos as `ReportPhoto` rows, schedules public blur, and replies with the numbered report, category, priority and `SITE_URL` link plus **View status** / **Add another photo** / **New report** buttons. Status-change notifications use plain words and, when a report is marked resolved, **Yes, fixed** / **No, still broken** buttons that confirm or reopen it through the same lifecycle rules as the website. Chats are limited to 20 messages/minute and linked users to 5 new reports/day. `/status` and `/myreports` only expose reports owned by the linked user. A watchdog sends one "still working" notice if an update takes longer than 20 seconds without any reply. The adapter never logs the bot token (errors are scrubbed). **Limitations:** the bot only runs through a webhook (no long-polling mode); old `ChannelSession` rows are cleaned lazily when that channel is next used; photo reporting requires Gemini for image checks; and Telegram itself is a third party that receives the citizen's messages and photos.

## AI infrastructure

Every AI feature shares the foundation in `reports/ai/`:

- **One gateway.** `reports/ai/gateway.py::call_gemini` is the only place that calls Gemini. It validates the response against a strict per-feature schema, downsizes images to 1024 px and re-encodes them as JPEG, retries transient failures with backoff and `Retry-After`, and returns an `AIUnavailable` reason (`no_key`, `timeout`, `http`, `bad_json`, `budget`, `circuit_open`) so callers can fall back to rules.
- **Circuit breaker and daily cap.** Five consecutive gateway failures open the circuit for 60 seconds. `AI_DAILY_CALL_LIMIT` (default 500, `0` disables) caps calls per day across features; both use the shared cache.
- **Privacy scrubber.** `reports/ai/privacy.py::scrub_text` replaces Indian phone numbers, emails and Aadhaar-like ids with `[phone]`, `[email]` and `[id]` before any text is sent to the model.
- **Feature flags.** `reports/ai/flags.py::feature_enabled(name)` reads `AI_FEATURE_<NAME>`; every feature defaults to off. The twelve names are listed in `.env.example`:

| Flag | Feature | Section |
|---|---|---|
| `AI_FEATURE_PUBLIC_BLUR` | Public photo blurring | Uploads |
| `AI_FEATURE_RESOLUTION_VERIFY` | After-photo resolution check | Uploads |
| `AI_FEATURE_QUICK_REPORT` | Quick-report drafts | AI triage |
| `AI_FEATURE_PHOTO_LOCATION_HINTS` | Visible-signage photo location hints | Quick draft and Telegram |
| `AI_FEATURE_COPILOT` | Officer copilot and route planning | AI triage |
| `AI_FEATURE_ANALYST` | Civic Pulse analyst and weekly briefing | AI triage |
| `AI_FEATURE_PREDICTION` | SLA prediction, risk and hotspots | AI triage |
| `AI_FEATURE_CLUSTERING` | Similar-report cluster suggestions | AI triage |
| `AI_FEATURE_EQUITY` | Fix-time equity audit | AI triage |
| `AI_FEATURE_SAFETY_LANE` | Safety-critical fast lane | Safety-critical fast lane |
| `AI_FEATURE_TRANSLATION` | Auto-translation | Auto-translation |
| `AI_FEATURE_CHANNELS` | Telegram reporting channel | Telegram reporting channel |

- **Background work.** `reports/tasks.py::enqueue` runs inline when `BACKGROUND_TASKS=False`, during tests, or when `REDIS_URL` is unset. With Redis configured it queues through django-rq after `transaction.on_commit`, with up to three retries and increasing delays.
- **Job tracking.** `AIJob` records feature, owner, optional report, status, result and timings. `GET /api/ai-jobs/<id>/` is visible only to the owner or staff who can view the linked report.

Docker Compose starts `redis` and a `worker` (`python manage.py rqworker default ai`) alongside `web` and `db`. To run locally without Redis, leave `REDIS_URL` unset: the app uses LocMemCache and executes background work inline. Tests always use LocMemCache and never spend Gemini quota.

## Uploads

`reports/uploads.py` enforces, server-side:

- 5 MB maximum per photo (`MAX_UPLOAD_BYTES`);
- JPEG, PNG or WEBP only, verified by decoding the image rather than trusting the extension or MIME header;
- minimum 32 × 32 px and a 24-megapixel decompression limit;
- multiple photos are supported: the first is stored as `Report.image`, and every extra photo is stored as a `ReportPhoto` row with its own thumbnail;
- every uploaded photo must pass the AI image check before a report is saved; an unrelated or unclear photo is refused with a field error, and an AI failure keeps the quick-draft draft/photo and asks the resident to retry without inventing a title or category;
- a valid location is mandatory: a map pin, a verified typed address, or photo EXIF GPS (the web form uses extracted EXIF coordinates when no pin is chosen; Telegram only uses EXIF GPS after explicit confirmation); missing or invalid EXIF coordinates count as no location;
- EXIF GPS is extracted for the location pin **before** metadata is stripped;
- images are re-encoded to JPEG, saved under a random UUID filename, and paired with a thumbnail;
- a rejected upload produces a field error, never a partial report;
- replaced uploads and files belonging to a deleted report are removed from storage (best effort);
- public pages show only a derived blurred photo (`Report.public_image`) when `public_image_status=ready`; originals and old thumbnails are never served anonymously or to non-owner citizens;
- the controlled `/media/` view serves only known image types with `X-Content-Type-Options: nosniff`, rejects path traversal and unknown extensions, and gives signed-in owners and in-scope staff access to originals, thumbnails and resolution photos.

### Public photo blur (`AI_FEATURE_PUBLIC_BLUR`)

`reports/privacy_blur.py::build_public_image` creates the public copy after an upload or replacement (queued on the `ai` worker; run `python manage.py rebuild_public_images --limit N` for existing reports). It applies EXIF orientation, caps the longest side at 800 px, unions Gemini vision detections (through the gateway, up to 30 boxes) with OpenCV Haar frontal/profile face cascades, expands each box by 25%, and pixelates then Gaussian-blurs it. `person` boxes blur only the upper 40% (the head). The result is a fresh UUID-named JPEG with no EXIF. `rebuild_public_images` reports the processed total split into `ready`, `pending` and `withheld` counts.

The blur is **best effort, not a guarantee**. With no Gemini key, a timeout, or a bad response the image is marked `withheld` and the public page shows the category icon; OpenCV alone is not trusted for number plates. Public pages label shown blurred photos with "Photo is blurred for privacy". Staff in scope can inspect original vs public side by side on the report detail page and POST **Withhold public photo** (audited). Staff-only dashboard rows keep the original thumbnail so triage is not impaired; the upload form discloses that public photos have faces and number plates blurred automatically.

### Resolution verification (`AI_FEATURE_RESOLUTION_VERIFY`)

When staff resolve a report they can attach an after photo in the same status update, or add/replace one later from the staff actions panel. `reports/uploads.py` validates the image, extracts EXIF GPS into `Report.resolution_lat`/`resolution_lng`, then strips the metadata. If both the original and after photos exist when the report becomes `resolved`, `reports/lifecycle.py` queues `reports.resolution_verify.run_resolution_check` on the `ai` worker after commit.

The check always starts with deterministic rules: a Haversine distance over 150 m between the report location and the after-photo GPS is **suspicious**; a near or missing GPS is **inconclusive**. Rules never produce `verified`. If the distance is decisive, the model is not called. Otherwise both images and a scrubbed title/category go through the shared gateway with a strict schema (`same_place`, `problem_fixed`, confidence, up to three reasons of 120 characters, remaining hazards). The final verdict is suspicious when GPS is far, `same_place` is false, or the problem is reported unfixed with confidence at least 0.6; verified only when both booleans are true, confidence is at least 0.7, and GPS is near or unknown; everything else is inconclusive. With no key, a timeout, or malformed output the rules result is stored, so the feature never returns a 500.

A suspicious result notifies **state admins in the report's state** in-app and by best-effort email after commit. It never changes status, reopens a report, merges work, or alerts the reporter. Staff see a yellow **Unverified resolution** badge, a detail panel with source/confidence/reasons, a dashboard **Unverified resolutions** filter, and a POST **Re-run check** action (audited and rate-limited by `RESOLUTION_RECHECK_RATE_LIMIT`, default `10/hour`). Citizens see only a neutral line that a resolution photo was recorded. Civic Pulse exposes only aggregate verified counts, never report-level checks.

**Limitations:** this is a best-effort visual and GPS signal, not an inspection. EXIF GPS can be missing or edited, images can be staged, and the model can be wrong. Staff still make the final decision. Resolution-photo uploads are rate-limited by `RESOLUTION_UPLOAD_RATE_LIMIT` (default `20/hour`); checks require both photos and are never run automatically for reports without them.

## REST API

Session-authenticated DRF endpoints; the browsable API is available at `/api/`.

| Endpoint | Methods | Notes |
|---|---|---|
| `/api/reports/` | GET, POST | Paginated list (`API_PAGE_SIZE`, default 20). Citizens see their own; staff see their scope. POST applies the same shared triage, SLA, `StatusEvent`, and ignores client-supplied status/priority/department. `state` is required and validated against the state list. |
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
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

**macOS / Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100 --offline
python manage.py runserver
```

`--offline` skips live Gemini calls during seeding. Seeding is deterministic and skips automatically when demo reports already exist, so restarting the app never piles up duplicates. To rebuild only demo data, use `seed_demo_data --reset`; this deletes `demo_*` users and their reports, not other data.

The local seed creates `demo_citizen1`, `demo_admin_up`, and `demo_off_up`, all with the password `DemoPass123!`. They demonstrate the resident, state-admin, and officer workflows. These accounts are for local development and are not credentials for the live site.

`requirements.txt` holds runtime dependencies only (used by the Docker image). `requirements-dev.txt` includes it and adds the pinned development/lint tool (`ruff`); `run_project.sh` / `run_project.bat` wrap the same runtime steps for a quick first run, and their seed step becomes a no-op once demo reports exist. Optional production error reporting is not installed by default: `pip install sentry-sdk` separately when `SENTRY_DSN` is set, otherwise startup logs a warning and continues without it.

## Configuration

Copy `.env.example` to `.env`. The example enables local debug mode. Without a `.env`, the app defaults to `DJANGO_DEBUG=False` and refuses to boot with a missing/short/placeholder `DJANGO_SECRET_KEY`; the management test command defaults to debug when `DJANGO_DEBUG` is unset, and `manage.py check`/`collectstatic` run against `.env` or exported variables.

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | dev sentinel | Refuses to boot with `DEBUG=False` and a placeholder or shorter than 32 chars |
| `DJANGO_DEBUG` | `False` (test command: `True`) | Debug mode; keep `False` in production |
| `DJANGO_ALLOWED_HOSTS` | `*` in debug, localhost otherwise | Comma-separated hosts; a wildcard is refused when `DEBUG=False` |
| `SITE_URL` | `http://localhost:8000` | Absolute links in email and `robots.txt` |
| `CSRF_TRUSTED_ORIGINS` | empty | Required behind an HTTPS proxy |
| `DATABASE_URL` | SQLite | Postgres URL; TLS required for dotted (remote) hosts, not for `localhost` or single-label service names such as `db`; override with `?sslmode=` or `DATABASE_SSL_REQUIRED` |
| `DATABASE_SSL_REQUIRED` | empty | Force or disable TLS for Postgres when the URL has no `sslmode` |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_HOST` / `POSTGRES_PORT` | unset / unset / unset / `localhost` / `5432` | Used only when `DATABASE_URL` is unset; compose also reads `POSTGRES_PASSWORD` for its `db` service |
| `REDIS_URL` | unset | Shared cache and RQ queue URL; unset uses LocMemCache and inline background work |
| `GEMINI_API_KEY` | empty | Optional; empty keeps text-only triage and text-only quick drafts on rule-engine fallback, while photo checks require Gemini |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model identifier |
| `GEMINI_TIMEOUT_S` / `GEMINI_MAX_ATTEMPTS` | `12` / `2` | Per-request timeout / attempts (retries transient errors only) |
| `AI_DAILY_CALL_LIMIT` / `AI_CIRCUIT_FAILURE_THRESHOLD` / `AI_CIRCUIT_OPEN_SECONDS` | `500` / `5` / `60` | Shared daily Gemini call cap and circuit breaker |
| `GEOAPIFY_API_KEY` | empty | Optional; Telegram address searches try Geoapify first when set, and it is a reverse-geocoding fallback |
| `GEOCODER_CONTACT_EMAIL` | empty (required when `DEBUG=False`) | Contact email in the geocoder `User-Agent: CivicConnect/1.0 (<email>)`; missing or `example.com` refuses production boot |
| `AI_SUGGEST_RATE_LIMIT` | `30/h` | Per-user AI suggestion limit |
| `AI_SUGGEST_CACHE_TIMEOUT` | `600` | Cache lifetime for repeated suggestion payloads |
| `GEOCODE_RATE_LIMIT` | `30/hour` | Per-IP address lookup limit |
| `QUICK_DRAFT_RATE_LIMIT` | `10/hour` | Per-user quick-draft request limit |
| `COPILOT_RATE_LIMIT` | `20/hour` | Per-user staff copilot draft limit |
| `COPILOT_ROUTE_RATE_LIMIT` | `60/hour` | Per-officer route planning limit |
| `ANALYST_RATE_LIMIT` / `ANALYST_DAILY_RATE_LIMIT` | `6/minute` / `60/day` | Per-IP Civic Pulse analyst question limits |
| `RESOLUTION_RECHECK_RATE_LIMIT` / `RESOLUTION_UPLOAD_RATE_LIMIT` | `10/hour` / `20/hour` | Per-user resolution recheck and after-photo upload limits |
| `SAFETY_SLA_HOURS` / `SAFETY_ACK_MINUTES` | `4` / `30` | Safety-critical SLA target and acknowledgement window before escalation |
| `SAFETY_ACK_RATE_LIMIT` / `SAFETY_DOWNGRADE_RATE_LIMIT` | `60/hour` / `30/hour` | Per-user safety acknowledgement and false-alarm downgrade limits |
| `SAFETY_KEYWORDS_FILE` | empty (bundled JSON) | Optional extended keyword data file for safety detection |
| `TRANSLATION_RATE_LIMIT` / `TRANSLATION_CACHE_TIMEOUT` | `60/hour` / `3600` | Per-user `/api/translate/` (and reply preview) limit and translation cache lifetime in seconds |
| `TRANSLATION_NOTIFY_TIMEOUT_S` | `2` | Best-effort timeout for translating notification text; failures send the original |
| `STAFF_ALERT_TELEGRAM_CHAT_ID` / `TELEGRAM_BOT_TOKEN` | empty | Optional Telegram staff alert for safety-critical reports and the Telegram reporting bot |
| `TELEGRAM_BOT_USERNAME` | empty (falls back to `civicconnect_bot`) | Bot username used in the profile's `t.me` link |
| `TELEGRAM_WEBHOOK_SECRET` | empty | Secret expected in the webhook URL and header; empty disables the webhook (404) |
| `SMS_BACKEND` / `SMS_HTTP_URL` | `console` / empty | Safety SMS channel; `console` never raises, `http` POSTs JSON `{to, text}` |
| `LOGIN_RATE_LIMIT` / `SIGNUP_RATE_LIMIT` | `20/5m` / `10/hour` | Sign-in and registration limits |
| `REPORT_RATE_LIMIT` / `COMMENT_RATE_LIMIT` | `30/hour` / `20/hour` | Submission and comment limits |
| `API_THROTTLE_USER` / `API_THROTTLE_ANON` | `300/hour` / `60/hour` | DRF throttles |
| `API_PAGE_SIZE` | `20` | DRF list pagination size |
| `CACHE_BACKEND` / `CACHE_LOCATION` / `CACHE_TIMEOUT` | LocMem / `civicconnect` / `300` | Civic Pulse and rate-limit cache |
| `LOG_LEVEL` | `INFO` | Root logging level |
| `SENTRY_DSN` | empty | Optional error reporting, PII disabled; install `sentry-sdk` separately (not in `requirements.txt`), otherwise a startup warning is logged |
| `EMAIL_BACKEND` | console | SMTP backend for password reset, status and escalation email |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | empty / `587` / empty / empty | SMTP connection details |
| `EMAIL_USE_TLS` / `EMAIL_TIMEOUT` | `True` / `10` | SMTP TLS and socket timeout |
| `DEFAULT_FROM_EMAIL` | `CivicConnect <noreply@civicconnect.local>` | Sender address |
| `BACKGROUND_TASKS` | `False` | `True` queues email and AI work through Redis/RQ after commit; runs inline without `REDIS_URL` |
| `SERVE_MEDIA` | `True` | Serve `/media/` through the permission-checked view |
| `CSP_POLICY` | built-in policy | Override the Content-Security-Policy header |
| `SECURE_SSL_REDIRECT` / `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` / `SECURE_HSTS_SECONDS` | follow `DEBUG` (`False` / `0` in debug) | HTTPS redirect, secure cookies and HSTS |
| `SECURE_PROXY_SSL_HEADER` / `USE_X_FORWARDED_HOST` / `TRUST_PROXY_HEADERS` | `False` | Trust proxy headers only when your proxy sets them |
| `SEED_DEMO_DATA` | `0` | Docker entrypoint only (compose passes it): `1` seeds demo data on container start |
| `SEED_DEMO_COUNT` | `50` | Docker entrypoint only: reports created when `SEED_DEMO_DATA=1` |
| `RUN_MIGRATIONS` | `1` | Docker entrypoint only. Set `0` for processes started after a separate migration step. |

`.env.example` lists all settings read by `civicconnect/settings.py` plus the Docker-entrypoint/compose-only `SEED_DEMO_DATA` and `SEED_DEMO_COUNT`. Commented entries are optional: `POSTGRES_*`, `DATABASE_URL`, `DATABASE_SSL_REQUIRED`, `REDIS_URL` and `CSP_POLICY`.

Security defaults: HSTS, secure cookies and SSL redirect activate when `DEBUG=False`; CSP (no inline scripts), `Permissions-Policy`, `X_FRAME_OPTIONS=DENY`, `nosniff`, same-origin referrer and opener policies are always on. File uploads are capped at 6 MB at the request layer and 5 MB in validation. Passwords require at least 8 characters and are checked against common/numeric/similarity validators.

## Deployment

### Hosted demonstration on Render

The repository includes `render.yaml` for a Docker-based web service with `/healthz` as its health check. Set `DATABASE_URL` to a persistent PostgreSQL database, `GEOCODER_CONTACT_EMAIL` to a real contact address, and `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, and `SITE_URL` to the deployed domain. The blueprint generates `DJANGO_SECRET_KEY` and sets `DJANGO_DEBUG=False`. The Docker entrypoint waits for the database and applies migrations. Verify database connectivity with `/readyz` after deployment.

The Render blueprint provisions the web service only. It does not provision PostgreSQL, Redis, a worker, or persistent upload storage. `MEDIA_ROOT` currently uses a local filesystem, so uploaded evidence needs a persistent private volume or a storage integration before relying on it across redeploys. Keep media behind the permission-checked route. Photo checks require `GEMINI_API_KEY`, and `BACKGROUND_TASKS=False` in this blueprint runs background work inline. Scheduled escalation and snapshot commands need a scheduler when those features are enabled. Do not seed public demo accounts into a real deployment.

### Local Docker stack

```bash
docker compose up --build
```

`docker-compose.yml` is a **local demo stack** at `http://127.0.0.1:8000`. Configure a long random `DJANGO_SECRET_KEY` and a real `GEOCODER_CONTACT_EMAIL` in `.env` before starting. Set `SEED_DEMO_DATA=1` to populate the demo. The web container applies migrations and optionally seeds the database. The RQ worker starts after `/readyz` confirms the app can query PostgreSQL. PostgreSQL, Redis and media files use named volumes. WhiteNoise serves static assets collected during the image build.

Use the following settings as a starting point for a separately managed production deployment. Run migrations once as a release step and set `RUN_MIGRATIONS=0` on web and worker replicas that use the Docker entrypoint.

```dotenv
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=<50+ random characters from secrets.token_urlsafe(50)>
DJANGO_ALLOWED_HOSTS=civic.example.org
CSRF_TRUSTED_ORIGINS=https://civic.example.org
SITE_URL=https://civic.example.org
SECURE_SSL_REDIRECT=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
SECURE_HSTS_SECONDS=31536000
SECURE_PROXY_SSL_HEADER=True
USE_X_FORWARDED_HOST=True
TRUST_PROXY_HEADERS=True
SERVE_MEDIA=True
GEOCODER_CONTACT_EMAIL=<real monitored contact email>
SEED_DEMO_DATA=0
DATABASE_URL=postgresql://civic:<password>@db.example.internal:5432/civicconnect?sslmode=require
REDIS_URL=redis://redis.example.internal:6379/1
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.org
EMAIL_HOST_USER=civicconnect
EMAIL_HOST_PASSWORD=<smtp password>
```

- **TLS proxy:** terminate HTTPS at Nginx/Caddy/Traefik and forward to the web container. Enable `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and HSTS, and add the public scheme+host to `CSRF_TRUSTED_ORIGINS`. Turn on `SECURE_PROXY_SSL_HEADER`, `USE_X_FORWARDED_HOST` and `TRUST_PROXY_HEADERS` only when the proxy overwrites `X-Forwarded-Proto`, `X-Forwarded-Host` and `X-Forwarded-For`.
- **Secrets:** generate a fresh `DJANGO_SECRET_KEY`; never reuse the local `.env` values. A missing/short/placeholder secret or wildcard `DJANGO_ALLOWED_HOSTS` refuses to boot when `DEBUG=False`.
- **Media:** keep `SERVE_MEDIA=True` and route `/media/` through Django. Keep the upload volume private and backed up.
- **Backups:** back up the Postgres `pgdata` volume with e.g. `docker compose exec -T db pg_dump -U civic civicconnect > civicconnect-$(date +%F).sql` (schedule it and store copies off-host), and back up the `media` volume (snapshot or `docker run --rm -v civicconnect_media:/data -v "$PWD":/backup alpine tar czf /backup/media.tgz -C /data .`). `redisdata` only holds cache and RQ queues and is not a system of record.

Before exposing it publicly:

1. Set a strong `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, real `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and `SITE_URL`.
2. Terminate TLS at your proxy and enable `SECURE_SSL_REDIRECT` / secure cookies.
3. Keep uploads behind the permission-checked media view. Restore a database and media backup together in a staging environment before launch.
4. Use a managed Postgres `DATABASE_URL` and a shared cache backend (`CACHE_BACKEND`/`CACHE_LOCATION`) if you run more than one process.
5. Configure real SMTP (`EMAIL_BACKEND`, `EMAIL_HOST`, ...) and optionally `BACKGROUND_TASKS=True` so slow SMTP does not block requests.
6. Schedule `python manage.py escalate_stale_reports` hourly (cron, systemd timer, or Windows Task Scheduler).
7. Schedule `python manage.py notify_sla_risk` daily (for example `15 7 * * *`) and `python manage.py compute_hotspots` weekly or monthly; both respect `AI_FEATURE_PREDICTION` and have no built-in scheduler.
8. Schedule `python manage.py escalate_safety` every 5 minutes (for example `*/5 * * * *`); it respects `AI_FEATURE_SAFETY_LANE` and has no built-in scheduler.
9. Schedule `python manage.py compute_equity` nightly (for example `30 2 * * *`); it respects `AI_FEATURE_EQUITY`, keeps the latest 12 daily snapshot batches and has no built-in scheduler.
10. Keep `SEED_DEMO_DATA=0` in production. Use a fresh database or remove seeded demo accounts before making an existing demo database publicly reachable.
11. Before upgrading an existing database through migration `0022`, record verified coordinates for any legacy reports missing a latitude or longitude. The migration reports affected IDs and stops rather than guessing their locations.

## Engineering invariants

These rules keep the codebase safe to extend:

- **AI suggests, humans decide.** AI output only creates suggestions, drafts, flags and notifications; it never closes, rejects, merges, assigns or changes the status of a report on its own.
- **Every AI feature has a non-AI fallback.** With no `GEMINI_API_KEY`, a timeout or invalid output, deterministic rules/templates answer instead and the request never fails with a 500.
- **One gateway, scrubbed input, strict output.** All Gemini calls go through `reports/ai/gateway.py`; personal identifiers are removed with `scrub_text()`, user text and image contents are framed as untrusted data in a delimited prompt section, and model JSON is validated and clamped against a per-feature schema.
- **Server-side permissions and POST+CSRF.** Every view and API path re-checks roles with `reports/permissions.py`; hiding a button is not security. Mutations are POST with CSRF, except the secret-verified Telegram webhook. New endpoints use `reports/ratelimit.py`.
- **CSP stays strict.** No inline `<script>`, no inline event handlers and no new external hosts; JavaScript lives in `static/` (or vendored under `static/vendor/` with its licence).
- **Database safety.** Model changes ship with migrations; status/counter changes use `select_for_update()` inside `transaction.atomic()` (status changes also write a `StatusEvent` in the same transaction); filtered fields are indexed; notifications and emails fire after commit via `transaction.on_commit`. Report status/assignment fields are read-only in Django admin.
- **Upload cleanup.** Report deletion removes stored evidence after the database commits. A rollback keeps the report and its files available. Cleanup failures are logged without file names.
- **Feature flags default off.** Every new feature sits behind `feature_enabled("name")` (`AI_FEATURE_<NAME>`), is documented in `.env.example` and this README, and has an honest limitations entry.
- **Shared helpers own shared logic.** Reuse `reports/permissions.py`, `lifecycle.py`, `services.py`, `public.py`, `uploads.py`, `notifications.py`, `ratelimit.py`, `tasks.py`; `services.py` records AI provenance without rolling back a report on storage failure.
- **Tests cover four paths.** Normal, fallback/no-key, permission (403/404) and bad input; tests live in `reports/tests.py` and `reports/test_*.py`, force an empty Gemini key so they never spend quota, and the full suite must pass on SQLite and PostgreSQL.
- **Keep docs honest.** Update this README and `.env.example` with any behaviour, setting or limitation change.

## Quality gates

With `.env` copied from `.env.example` (or `DJANGO_DEBUG`/`DJANGO_SECRET_KEY` exported):

```bash
python -m ruff check .
python -m ruff format --check .
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test reports --noinput
python manage.py collectstatic --noinput
```

The CI workflow (`.github/workflows/ci.yml`) runs the same steps, with **no `|| true` escape hatches**, on both SQLite and PostgreSQL 16. The suite covers the transition matrix, cross-state/cross-department access, assignment eligibility, POST-only mutations, bulk actions/audit events, concurrency on PostgreSQL (`select_for_update` transitions and vote toggles), upload limits and cleanup, media access control, public-field privacy, coordinate rounding, caching, API validation/pagination/triage, AI normalisation/fallback, quick draft, copilot, analyst, prediction percentiles/fallbacks/risk boundaries/hotspots, clustering, equity, safety detection tables/OR logic/alerts/escalation, auto-translation cache/allowlist/permissions/fallback, Telegram channels, notification routing, rate limits, production config guards, CSP and page rendering for every role. The latest local verification ran **491 tests on SQLite** (two PostgreSQL-only concurrency tests skipped) and **491 on PostgreSQL** (both concurrency tests passed). CI runs the same suite against SQLite and PostgreSQL.

`Makefile` shortcuts: `make install` (installs `requirements-dev.txt`), `make migrate`, `make seed`, `make lint`, `make check`, `make migrations-check`, `make test`, `make ci`.

`scripts/visual-check.mjs` is an optional headless-Chrome layout/overflow/screenshot probe (Node 22+, no npm dependencies): run it against a local server at widths 1440, 1280, 1024, 768 and 390 and expect `overflow: 0`. `scripts/build-icons.mjs` regenerates `static/icons/keyline.svg` from `@keyline-icons/react` after `npm ci` (`npm run icons`); the Django app itself has no build step.

## Design decisions and trade-offs

- **Shared templates and tokens.** Pages extend `templates/base.html` for navigation, typography and common controls. CSS and vanilla JavaScript are served directly by Django in development and collected at build time for Docker.
- **Server-rendered first.** Pages and forms work without JavaScript; the map, live suggestions, clustering and dialogs progressively enhance them.
- **Rules before models.** The deterministic engine handles text triage and text-only quick drafts, so those paths are testable, explainable and offline-capable. Gemini adds language and image understanding only when configured; image checks require Gemini and fail closed (no invented title or category).
- **Public by construction.** Public data is produced by a dedicated module and tested for field leakage, rather than filtering a full serializer at the last moment.
- **Explicit lifecycle.** A single transition table prevents the UI, bulk actions and API from disagreeing about what a state change means.
- **No mandatory background worker.** Escalation is a management command, keeping deployment small; production needs an external scheduler. With `BACKGROUND_TASKS=True` and Redis, email and AI work are queued through RQ after commit with bounded retries; without Redis they run inline. Delivery receipts are not tracked.
- **SQLite locally, Postgres in CI and Docker.** Keeps onboarding fast while exercising the real deployment path. Metric medians are computed in Python because SQLite lacks percentiles.

## Known limitations

- Escalation is cron-driven, not a durable queue/worker; `BACKGROUND_TASKS=True` uses Redis/RQ when configured (inline otherwise) with retries but no delivery receipts.
- Bulk actions are atomic per request but not resumable; very large selections should be split.
- The public trend uses daily buckets for 30 days, weekly buckets for 90 days and monthly buckets for 12 months/all time; it is a transparency view, not a statistical model.
- Duplicate detection is heuristic and never merges reports automatically.
- Gemini output is normalised and labelled as a suggestion, but it is still a third-party service: review its terms before sending citizen text or images in a real deployment.
- Public photo blurring is best effort and combines two detectors; it can miss a face or plate, especially at low resolution or unusual angles. Withheld images fall back to a category icon and staff can withhold any public photo. It is not a guarantee of anonymity.
- Demo photos are procedurally generated placeholders, not real infrastructure photos.
- The Civic Pulse keyword fallback only covers common phrasings and public aggregate filters; unsupported questions return a prompt to use the example questions, and weekly briefings must be scheduled by cron or an operator running `generate_weekly_briefing` (there is no built-in scheduler). Fallback templates and briefing text are English-only, and analyst answers cover only the public non-flagged dataset, never live operational rows.
- Quick draft is a suggestion, not a submission: model output is clamped, text-only requests fall back to rules when Gemini is unavailable, and any request with photos requires Gemini. An unrelated or unclear photo is refused immediately; an AI failure keeps the resident's draft/photo and asks them to retry, with no title or category invented for the image. EXIF GPS can be missing or altered, reverse geocoding depends on Nominatim (or Geoapify) availability, visible-signage photo hints are off by default and can miss or misread signage (never people/plates), and browser voice input depends on the Web Speech API and is governed by that browser's audio handling. Quick-draft photos are not kept or attached to the report by the draft step.
- Staff copilot drafts are suggestions only and are never sent automatically. Templates fill in known fields but reply templates are localised only for Hindi and English, and summaries do not verify facts beyond the report thread.
- Route planning orders only open assigned reports with coordinates using straight-line distance and one nearest-neighbour pass; it does not know live traffic, road closures or travel time, and the Google Maps link opens whichever maps app or browser the officer uses.
- SLA estimates and breach risk are descriptive statistics over at most 365 days of resolved public history, not a guarantee or a causal model. Thin groups fall back to broader history, each group result can be up to 1 hour stale in cache, breach risk uses the full filtered history rather than a single category group, and already-overdue reports are labelled breached rather than scored. The 4-hour ETA floor means late reports still show a short remaining range.
- Seasonal hotspots are historical counts from the last 3 years (current month excluded), based on category `water` or drainage/waterlogging keywords, and are not a forecast. `notify_sla_risk` and `compute_hotspots` rely on an external scheduler (cron/Task Scheduler) and the shared cache must be configured for multi-process deployments.
- Safety detection is deliberately sensitive keyword matching (English/Hindi/Hinglish) combined with AI hazards; negative phrases cover common harmless/fixed wording, but false positives are still possible and should be downgraded by staff with a reason. `escalate_safety` depends on an external scheduler and, like other cache-backed limits, multi-process deployments need a shared cache. SMS is console/no-op by default, only opted-in staff with a profile phone receive it, and no paid provider is bundled.
- Auto-translation relies on script/keyword language detection (Devanagari maps to Hindi and Hinglish maps to `hi`), model output is cached by source hash and may miss nuance, and preserving names/numbers/emojis is an instruction rather than a hard guarantee. Notification translation is best-effort with a short timeout, falls back to the original, and does not cover third-party machine translation or full interface localisation; stored `TextTranslation` rows are not pruned automatically.
- Root-cause clustering is heuristic (token similarity plus distance) and only proposes groups; staff must accept each suggestion, "Apply to group" skips transitions the lifecycle does not allow and does not reorder work orders, and optional AI naming can be generic or wrong. Cluster suggestions are not pruned automatically and `rebuild_clusters` only considers existing open reports.
- The equity audit is descriptive, not causal: it compares fix times for the same kind of problem using the last 12 months of resolved/confirmed public reports, but reporting habits and report volume differ by area, areas with fewer than 30 resolved reports stay hidden, expected times rely on the prediction feature's grouped medians (falling back to category/priority), and grid cells are coarse 0.05-degree squares rather than official wards or districts. The bootstrap interval uses a fixed seed so results are reproducible, and `compute_equity` depends on an external nightly scheduler.
- Search is `icontains`-based; there is no full-text index yet.
- The Telegram channel needs a public HTTPS webhook (no long-polling mode), photo checks require Gemini, old chat sessions are cleaned lazily, and it relies on Telegram as a third party for message delivery. Typed-address matching can still miss obscure places when the assistant falls back to deterministic parsing or geocoders are cooling down after rate limits, so residents can always share a pin, Maps link or coordinates.
- Tests run on SQLite by default; the PostgreSQL-only concurrency tests skip there and run in Docker/CI.

## Repository map

```
civicconnect/          settings, root URLs (controlled media + sitemap), WSGI
reports/
  views.py             HTML workflows + public endpoints + rate limits + health checks
  api.py               DRF viewset (paginated, scoped) and stats
  lifecycle.py         transition matrix + atomic audit events
  permissions.py       role scope and eligibility
  work_queue.py        shared staff queue filters and attention rules
  analytics.py         service metrics and report breakdowns
  public.py            public-safe data, metrics, trends, caching, shared filter validation
  prediction.py        plain-statistics SLA estimates, breach risk, ETA and hotspots
  clustering.py        duplicate group detection, optional naming, staff accept/reject/apply actions
  equity.py            fix-time ratios by state/0.05-degree grid cell, bootstrap intervals, neutral summary
  services.py          shared triage, apply/persist and AI provenance helpers
  notifications.py     citizen/staff notifications and best-effort email
  safety.py            safety detection, SLA/priority enforcement, escalation hooks
  safety_keywords.json extendable English/Hindi/Hinglish hazard keywords + negatives
  sms.py               console/generic-HTTP SMS interface (never raises)
  ratelimit.py         cache-backed rate limits and proxy-aware client IP
  middleware.py        CSP, Permissions-Policy and opener/referrer headers
  tasks.py             optional bounded background email dispatcher
  uploads.py           image validation, sanitisation, media access policy
  ai/                  Gemini client, rules, duplicates, service layer
  ai/translate.py      allowlisted text translation, cache/table/gateway lookup, notice fallback
  channels/            Telegram webhook, conversation state machine, adapter (HTTP only in telegram.py)
  management/commands/ seed_demo_data, escalate_stale_reports, notify_sla_risk, compute_hotspots, escalate_safety, rebuild_clusters, compute_equity, generate_weekly_briefing, rebuild_public_images, set_telegram_webhook, delete_telegram_webhook, set_telegram_commands
templates/             one template set, no duplicated nav, no inline scripts
static/                tokens.css, css/app.css, app.js, js-init.js, images
docs/screenshots/      README screenshots
scripts/               optional headless-Chrome QA probe and icon sprite generator (not needed at runtime)
Dockerfile             python:3.12-slim, non-root app user, Gunicorn
docker-entrypoint.sh   DB wait, migrate, opt-in seed, exec
docker-compose.yml     Postgres + Redis + web + worker + media volume + health checks
render.yaml             hosted web service blueprint and required environment settings
.github/workflows/     lint, checks, migration drift, tests on SQLite + PostgreSQL
```
