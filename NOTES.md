# NOTES — engineering assumptions

Working notes for maintainers. The user-facing documentation is `README.md`.

- **AI is optional.** `GEMINI_API_KEY` is read from the local, git-ignored `.env`. When it is empty, the deterministic rule engine is used; the suite forces an empty key with `override_settings` so tests stay offline and fast.
- **Default model.** `gemini-2.5-flash`. `gemini-2.0-flash` was retired by the provider. Keep `GEMINI_MODEL` configurable rather than pinning a model in code.
- **Database.** Local development defaults to SQLite. `DATABASE_URL` selects Postgres; SSL is enabled automatically for non-local hosts. Docker Compose supplies its own Postgres service. Never commit `.env` or database credentials; rotate any credential that has ever been shared.
- **Static assets.** One design system: `static/tokens.css`, `static/css/app.css`, `static/app.js`. The old multi-file CSS/JS stack and service worker were removed. No build step and no CDN dependency for layout.
- **Roles.** `citizen`, `officer`, `admin` (state-scoped), `superadmin`. Permission checks live in `reports/permissions.py`; templates only hide controls and are not the boundary.
- **Lifecycle.** Transition tables in `reports/lifecycle.py`. Every accepted change writes a `StatusEvent` in the same transaction. Citizen confirm/reopen is separate from staff transitions.
- **Public data.** `reports/public.py` is the only path to Civic Pulse data. Coordinates are rounded to three decimals; reporter identity, contact fields, addresses, descriptions and internal notes are excluded; `needs_review` and spam reports are omitted.
- **Uploads.** Validated by decoding, not by extension: 5 MB maximum, JPEG/PNG/WEBP, 32×32 minimum, 24 MP limit; EXIF GPS is read before metadata is stripped; files are re-encoded and renamed.
- **Seed data.** `seed_demo_data` is deterministic and skips when demo reports already exist. It runs manually or when `SEED_DEMO_DATA=1` in Docker; use `--reset` to rebuild demo rows.
- **Escalation.** `escalate_stale_reports` is a management command intended for an external scheduler; there is no in-process worker.
- **Known gap.** Search uses `icontains`; a full-text index would be the next performance step.
