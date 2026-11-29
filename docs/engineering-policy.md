# JamSync engineering policy

Policy version: 2.0 (SaaS Engineering Rulebook)

- **Stack:** FastAPI + Uvicorn, vanilla HTML/CSS/JS, in-memory rooms, IndexedDB client library
- **Risk:** Moderate — real-time rooms, invite tokens, provider metadata proxies
- **Tenant isolation:** N/A (no multi-tenant accounts); room membership is the isolation boundary
- **Identity:** Display-name guests + invite tokens; no password accounts yet
- **Checks:** `.engineering/quality-gates.json` via `python3 ~/.saas-engineering/project_guard.py run --project . --stage change`
- **ASVS:** Informal Level 1-oriented controls for public jam rooms
- **Accessibility:** WCAG 2.2 AA target; automated smoke in `scripts/a11y_smoke.py`
