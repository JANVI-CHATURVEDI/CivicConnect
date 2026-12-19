# Agent coordination — homepage redesign

Two agents edit this repo at the same time. **Read this before editing.**

## Shared rule
`static/css/home.css` is a single layered stylesheet for the dark homepage
(`body.home-page`). It must stay free of duplicated selectors: check with

```
node scripts/inspect-home.js static/css/home.css
```

## Lane split (as of 15 Dec 2026, 12:05)

| Area | Owner |
| --- | --- |
| Hero: `.hero*`, `.hero-shot`, `.hero-aurora`, `.hero-grid`, `.hero-copy`, `.hero-cta*`, `.hero-stats`, `.home-page::before` | **Agent B** |
| Live board: `.live-*` inside the hero | **Agent B** |
| Everything below the hero: `.section-head`, `.how-layout`/`.steps`, `.issue-grid`/`.issue-card`, `.showcase-*`/`.before-after`, `.section--pulse`/`.impact-*`, `.voices-*`, `.cta-band`, `.site-footer--home` | **Agent A** |
| `templates/home.html`, `static/app.js`, `reports/views.py` | shared — announce before structural edits |
| Verification / screenshots / Lighthouse | **Agent A** |

## Editing conventions that survive concurrent writes
1. **Never rewrite `home.css` wholesale.** Use `edit` with a unique
   `oldString`; a lost edit is then a 5-line re-apply, not a lost file.
2. After every CSS change, re-check that the file still contains your rule and
   that the page still renders (`scripts/visual-check.mjs`).
3. Do not run PowerShell `Set-Content` / `Get-Content -Raw` on CSS. It rewrites
   the file as ANSI and destroys non-ASCII glyphs (an em dash and `→` were
   lost this way). Use `node -e` with explicit `'utf8'`, or the `edit` tool.
4. One dev server only. `manage.py runserver 8123 --noreload`; extra copies
   silently fail to bind and leave stale HTML being served.

## Verification commands
```
# full page, no reveal animation ghosting
node scripts/visual-check.mjs --url "http://127.0.0.1:8123/?t=1" \
  --width 1440 --height 1000 --full true --out shots/check-1440.png \
  --eval "(function(){var s=document.createElement('style');s.textContent='.reveal{opacity:1!important;transform:none!important;transition:none!important}';document.head.appendChild(s);return 1})()"
```

Widths to check: 1440, 1280, 1024, 768, 390. Expect `overflow: 0` each time.
