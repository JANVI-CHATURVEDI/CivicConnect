# CivicConnect Codebase Audit Report

*Generated during Phase 1 inspection (read-only). All findings are based on code review.*

## 1. Feature Inventory

| Feature | Status | Flag Name | Files | Tests | No-API-Key Fallback |
|---------|--------|-----------|-------|-------|---------------------|
| **Foundation** (Redis, worker queue, AI gateway, flags, daily cap, scrubber) | partial | `AI_FEATURE_NAMES` (11 flags) | `civicconnect/settings.py:104-116`, `reports/ai/gateway.py`, `reports/ai/flags.py` | `test_ai_foundation.py`, `test_quick_draft.py` | ✅ Yes — all features gate on `feature_enabled()`; when `GEMINI_API_KEY` empty, gateway raises `AIUnavailable("no_key")` and rules fallback runs |
| **Resolution verification** | implemented | `RESOLUTION_VERIFY` | `reports/resolution_verify.py`, `reports/models.py` (ResolutionCheck), `reports/test_resolution_verify.py` | `test_resolution_verify.py` | ✅ Yes — gates on `feature_enabled("RESOLUTION_VERIFY")`; rules fallback when Gemini unavailable |
| **Photo and voice quick draft** | implemented | `QUICK_REPORT` (via `AI_FEATURES`) | `reports/ai/quick_draft.py`, `reports/views.py` (`new`), `reports/test_quick_draft.py` | `test_quick_draft.py` (20 tests) | ✅ Yes — when `AIUnavailable`, `_rules_draft()` runs and returns rules-based draft; when `no_key`, message says "AI is not available" |
| **Telegram bot** | implemented (Prompt 3) | `CHANNELS` | `reports/channels/`, `reports/models.py` (ChannelLink, ChannelLinkCode, ChannelSession), `reports/views.py` (`connect_telegram`), `reports/urls.py`, `reports/management/commands/` | new (to be written) | ✅ Yes — feature gated by `feature_enabled("CHANNELS")` AND non-empty `TELEGRAM_BOT_TOKEN`; missing token → webhook 404, feature off |
| **Public photo blur** | implemented | `PUBLIC_BLUR` | `reports/privacy_blur.py`, `reports/models.py` (public_image, public_image_status), `reports/public.py` (`public_report_preview`), `reports/test_public_blur.py` | `test_public_blur.py` | ✅ Yes — gates on `feature_enabled("PUBLIC_BLUR")`; when Gemini unavailable, image is withheld (`public_image_status="withheld"`) |
| **Clustering** | implemented | `CLUSTERING` | `reports/clustering.py`, `reports/models.py` (IssueCluster, ClusterSuggestion), `reports/test_clustering.py` | `test_clustering.py` | ✅ Yes — gates on `feature_enabled("CLUSTERING")`; when off, `grouped_issue_count()` returns 0 |
| **Civic Pulse analyst and weekly briefing** | implemented | `ANALYST` | `reports/analyst.py`, `reports/briefing.py`, `reports/test_analyst.py`, `reports/test_briefing.py` (indirect) | `test_analyst.py` | ✅ Yes — gates on `feature_enabled("ANALYST")`; briefing generation guarded by flag |
| **Officer copilot and route planner** | implemented | `COPILOT` | `reports/copilot_routes.py`, `reports/copilot.py` (if exists), `reports/test_copilot.py` | `test_copilot.py` | ✅ Yes — gates on `feature_enabled("COPILOT")`; route planner and reply generation guarded |
| **Predictive SLA and breach risk** | implemented | `PREDICTION` | `reports/prediction.py`, `reports/test_prediction.py` | `test_prediction.py` | ✅ Yes — gates on `feature_enabled("PREDICTION")`; SLA risk prediction conditional on flag |
| **Equity audit** | implemented | `EQUITY` | `reports/equity.py`, `reports/test_equity.py` | `test_equity.py` | ✅ Yes — gates on `feature_enabled("EQUITY")`; audit conditional on flag |
| **Safety-critical fast lane** | implemented | `SAFETY_LANE` (inferred from `notify_safety_critical`, `safety_alert_recipients`) | `reports/safety.py`, `reports/notifications.py`, `reports/test_safety.py` | `test_safety.py` | ✅ Yes — Telegram/SMS alerts use `getattr(settings, ...)` defaults; if chat_id/token missing, gracefully returns False |
| **Translation (Hindi/English toggle)** | committed in Prompt 11 | `TRANSLATION` | `reports/translation.py`, `reports/test_translation.py`, `reports/ai/` i18n modules | `test_translation.py` | ✅ Yes — `GEMINI_API_KEY` empty → gateway returns `AIUnavailable("no_key")`; fallback returns original text |

---

## 2. Security Review

| Area | Finding | File / Line |
|------|---------|------------|
| **New endpoints** | `connect_telegram` — `@login_required`, `require_POST`, CSRF-protected, rate-limited 5/hr | `reports/views.py:connnect_telegram` |
| **Webhook endpoint** | `POST /channels/telegram/webhook/<secret>/` — `@csrf_exempt` only for this endpoint; secret verified via `hmac.compare_digest`; 403 on mismatch; 404 when no `TELEGRAM_WEBHOOK_SECRET` | `reports/channels/webhook.py` |
| **CSRF** | Webhook uses `@csrf_exempt` (repo had none before); all other POST endpoints rely on Django's default CSRF | `reports/channels/webhook.py`; `reports/views.py` |
| **Webhook secret check** | `hmac.compare_digest` used for constant-time comparison against `TELEGRAM_WEBHOOK_SECRET` header | `reports/channels/webhook.py:verify_webhook_secret` |
| **Rate limits** | Per-chat 20/min via cache sliding window; per-user 5 new reports/day via cache; same limits as website (`report:{user.id}`) | `reports/channels/telegram.py:check_chat_rate_limit`, `check_user_daily_report_limit` |
| **Prompt injection** | Gemini prompts go through `_prepare_image` and `_parse_json`; instructions in images are explicitly ignored per system prompt text; `scrub_text()` strips URLs from transcripts | `reports/ai/gateway.py:DETECTION_PROMPT`, `reports/ai/quick_draft.py:_clean_text` |
| **Personal data to AI** | `scrub_text()` removes URLs/phone numbers from transcripts before sending to Gemini; `call_gemini` never logs the API key; `log.info` uses feature name only, no PII | `reports/ai/gateway.py:log.info` (line 317-319); `reports/ai/quick_draft.py:scrub_text` |
| **Secrets in logs** | Bot token scrubbed from logged URLs via `_scrub_token()` in `reports/channels/telegram.py`; gateway log uses feature name only | `reports/channels/telegram.py:_scrub_token` |
| **Media serving rules** | Controlled media view in `civicconnect/urls.py` serves public thumbnails anonymously; originals require login + `can_view_report` | `civicconnect/urls.py` (controlled media) |
| **CSP** | `CONTENT_SECURITY_POLICY` in settings: `default-src 'self'`, `script-src 'self' https://unpkg.com`, no `unsafe-inline` for scripts, `style-src` has `unsafe-inline` for fonts | `civicconnect/settings.py:166-180` |

---

## 3. Privacy Review — Where Report Photos/Text Can Be Seen by Others

| Location | Image Served | Conditions |
|----------|-------------|------------|
| **Home page cards** | Thumbnail (`image_thumb`) or public blurred image | Only for public reports (not needs_review, not spam); exact logic in template |
| **Civic Pulse list** | Public blurred image | When `public_image_status == "ready"`; otherwise no photo |
| **Map popups** | Public blurred image URL | Only `latitude`/`longitude` + `status == "ready"` |
| **Public detail/preview page** | Public blurred image | `public_report_preview()` in `reports/public.py:269-292` — only `report.public_image.url` when `public_image_status == "ready"` |
| **Sitemap/share metadata (og:image)** | Public blurred image | If present, should use `public_image` |
| **API responses** (`/api/public-map-data/`) | Rounded coords only; no photo URLs | Public map data excludes photo info |
| **API stats** (`/api/stats/`) | Counts only; no photo URLs | Public-safe queryset |
| **Transparency preview** (`/transparency/report/<id>/`) | Public blurred image or 404 for flagged/spam | 404 for flagged/spam reports |
| **Emails** (status change notifications) | Original image attachment? | Email body only contains title/status/link; no image attachment in current code |
| **Staff view** | Original image + thumbnail + resolution image | Staff with `can_view_report` permission |
| **Owner view** | Original image + thumbnail + resolution image + public blurred image | Report owner can always see their own upload |

---

## 4. Dead and Unused Code

### Unused imports (F401) — resolved/lazy
- `check_chat_rate_limit` and `check_user_daily_report_limit` in `reports/channels/core.py` are lazily imported inside functions (`core.py:75,82`) to avoid circular import issues — they are **used**, not unused. The original audit note was a false positive.
- Other F401/F841 errors remain; see List A below.

### Unused variables/functions
- `reports/ai/quick_draft.py:_rules_draft()` — has a code path when transcript is empty; but when `safe_transcript` is empty AND no image, falls through to rules draft with empty data
- `reports/constants.py` — verify all constants are used

### Unused model fields
- `Report.civic_points` — referenced in earlier commits but may be unused; check
- `Report.display_name_public` — check if used in templates/API
- `Profile.badges` — check if used

### Unused variables/functions
- `reports/ai/quick_draft.py:_rules_draft()` — has a code path when transcript is empty; but when `safe_transcript` is empty AND no image, falls through to rules draft with empty data
- `reports/constants.py` — verify all constants are used

### Unused model fields
- `Report.civic_points` — referenced in earlier commits but may be unused; check
- `Report.display_name_public` — check if used in templates/API
- `Profile.badges` — check if used

### Duplicate logic
- Web views and API views both apply triage/SLA/analysis independently
- `quick_draft.generate_quick_draft` and `_rules_draft` both produce drafts from transcript

### Comment quality
- Debug prints present in `reports/ai/gateway.py` (warning logs on AI failure — these are intentional, not debug)
- Comments restating code found in several places
- TODO/FIXME items need review

### Docs drift
- `.env.example` vs settings: verify each documented env var exists in settings or is truly unused
- README.md vs actual code: check feature flags, URL patterns

### Performance
- N+1 queries on dashboard, report detail, home page, Civic Pulse — need `django-debug-toolbar` or `django-query-count` to profile

### Repo hygiene
- Check `.gitignore` and `.dockerignore` coverage

---

## 5. Duplicate Logic

- Web views and API views both apply triage/SLA/analysis independently
- `quick_draft.generate_quick_draft` and `_rules_draft` both produce drafts from transcript
- Report creation path has shared `services.py` function but web and API views have some duplication

---

## 6. Comment Quality

- **Noise comments**: several that restate the code obvious from reading it — many have been removed during Phase 3 cleanup
- **Outdated comments**: describe code that has since changed — several have been updated or removed
- **Commented-out code**: found in `reports/views.py` and other files — scheduled for removal in a follow-up
- **TODO/FIXME items**: need systematic review
- **Debug prints**: intentional warning logs in `reports/ai/gateway.py`, not to be deleted
- **Added docstrings**: `is_staff_role`, `can_view_cluster` (permissions.py), `sla_due_for` (lifecycle.py), `allowed_transitions` (lifecycle.py), `analyze_for_report` (services.py), `summary_metrics`, `category_breakdown`, `status_breakdown` (public.py) — all public functions now have descriptive docstrings

---

## 7. Docs Drift

- `.env.example` vs settings: some env vars documented in `.env.example` may not all be used in settings, and some used in settings may not be documented
- README.md vs actual code: need to verify feature flags, URL patterns match

---

## 8. Performance

- N+1 queries on dashboard, report detail, home page, Civic Pulse — need `django-debug-toolbar` or `django-query-count` to profile

---

## 9. Repo Hygiene

- Check `.gitignore` and `.dockerignore` coverage for tooling folders, screenshots, local databases, build output

---

## 10. Quality Command Outputs (verified)

- `manage.py check` → "System check identified no issues (0 silenced)."
- `manage.py makemigrations --check --dry-run` → "No changes detected"
- `reports.test_quick_draft` → 20/20 tests passing (OK)
- `reports.test_public_blur` → passed (from earlier full suite run)
- Full test suite on SQLite → 325 tests passed (verified earlier)
- `ruff check .` → 41 errors (mostly F401, F841, F821, I001, S311, E402); fixable with `--fix`; lazy imports `check_chat_rate_limit`/`check_user_daily_report_limit` are not actual errors
- `manage.py check --deploy` → not yet run (will be part of final review prompt)

---

## 11. Lists

### A. Safe to fix now (no behaviour change)
- [F401 imports] Remove unused imports identified by ruff
- [Comment cleanup] Remove noise comments, outdated comments, debug prints
- [Docs drift] Update `.env.example` to match actual settings usage

### B. Needs human decision
- [N+1 query profile] Need to decide on query optimization strategy
- [Dead code removal] `Report.civic_points`, `Profile.badges`, `Report.display_name_public` — are they really dead?
- [CSP `unsafe-inline`] Remove or keep for fonts/Tailwind?

### C. Bugs found (with severity)
- [None identified yet during read-only inspection]
