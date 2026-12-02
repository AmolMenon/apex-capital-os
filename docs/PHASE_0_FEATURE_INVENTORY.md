# Phase 0: Feature and Functionality Inventory (Before → After)

Roadmap exit artefact for **P0: Stabilise & make honest** (`IMPLEMENTATION_ROADMAP.md`, acceptance criterion 7: *no functioning feature removed*).

- **Before:** `4fe8686` (the audit/roadmap docs commit on top of `main` @ `f9df260`; intended target of the `pre-phase-0` safety tag).
- **After:** head of branch `claude/vigilant-franklin-dgczar` (PR #1).
- **Method:** frontend pages compared by `app/**/page.tsx`. Backend routes compared by the routers mounted in `main.py` (static) and confirmed against the running app's OpenAPI schema. Behaviour comes from the §2.6 walkthrough and the regression suite (`SYSTEM_AUDIT.md` Appendix B).

## 1. Summary

| | Before | After |
|---|---|---|
| Frontend pages | 10 | 10 (same routes) |
| Mounted API endpoints | 34 | 35 (none removed; `POST /auth/refresh` added) |
| Working features removed | — | **none** |
| Features that "worked" only by fabricating output | many (§3) | now return real data, an empty state, or an explicit error |
| Unreachable code | ~50k lines | deleted (§5) |

## 2. Frontend pages

| Page | Before | After |
|---|---|---|
| `/` landing | Static marketing page | Unchanged |
| `/login`, `/register` | Called `/api/auth/*` (missing `/v1`) and stored the token under a key the API client never read. With auth on, sign-in could not work. A "Demo User" was invented client-side | **Works.** Identity comes from `/api/v1/auth/me`; single token pair; refresh on 401 |
| `/onboarding` | Advertised PPTX (rejected by the API); re-uploaded after later-stage failures; reported success regardless | Reports each stage (upload, extraction, review) truthfully; accepted formats match the API |
| `/dashboard` (briefing) | Fake agent status chips, "Acme Corp"/"Nova AI" insights; an API error looked like an empty pipeline | Real deals; explicit error and empty states; requires sign-in |
| `/dashboard/deals` | Fell back to a 2,300-line fabricated deal dataset (`extended_deals`) and a default deal `"1000"` | Real deals only |
| `/dashboard/deals/[id]` | Every deal rendered the same hard-coded "Nova AI Investment Case" with permanent "agents compiling" spinners | This deal's documents, extracted claims (with span-check status), work items and IC decision (record and revise) |
| `/dashboard/portfolio` | Fabricated portfolio companies | "Portfolio monitoring is not available yet" notice |
| `/dashboard/memory` | Fabricated transcript and memory | "Institutional memory search is not available yet" notice |
| `/dashboard/settings` | Hard-coded `founder@acmecorp.com` account; buttons did nothing | Signed-in account (name, email); "not available yet" for fund/team/connector/model settings |
| Sidebar | Hard-coded "Sequoia Capital" / "Partner" | Real user and a working sign-out |

## 3. API behaviour changes (all endpoints retained)

| Area | Before | After |
|---|---|---|
| `POST /auth/register` | Client could set `role: Admin` | Role ignored; self-registered users are Analysts |
| Bad/expired token | 500 | 401 |
| `POST /auth/refresh` | 404 (frontend already called it) | 200; rotates tokens; deactivated users refused |
| `GET /users` | Any user listed all tenants' users | Platform Admin only |
| `POST /decisions` | Replaced the submitted title; seeded a fake deck, a "$10B TAM" contradiction, canned action items and readiness 42 into every deal | Keeps the title; seeds nothing |
| `POST /decisions/{id}/upload` | Client filename used as a path (traversal); no size/type limits | Private temp file; 413 over `MAX_UPLOAD_BYTES`; 415 unsupported type; 422 parse error; no orphan rows |
| `POST /decisions/{id}/evidence` | `decision_id` in the body honoured (IDOR) | Path decision only |
| `POST .../extract-claims` | Failed on every call (wrong argument); silent 3-chunk cap | Works; all chunks, optional paging |
| `POST /decisions/{id}/investor_review` | Canned "AcmeCorp" memo for every deal by default, incl. staging | Real LLM, or `503 LLM_NOT_CONFIGURED` |
| `POST /decisions/{id}/evaluate_adaptive` | 500 (NoneType); failed runs stuck "Running", blocking re-evaluation | 503 without LLM; 409 if reasoning not configured; failed runs marked Failed |
| `POST /decisions/{id}/human_decision` | Second POST was a 500 (unique constraint) | Revisable; prior values kept as a `HumanDecisionRevised` event (no schema change) |
| `GET /decisions/{id}/compare` | Formula-generated "confidence" | **501 Not Implemented** (deliberate: the output was fabricated) |
| `POST /decisions/{id}/action-plans` | Stored fixed "MOCK AI" milestones | Stores the user's milestones |
| `POST /decisions/{id}/archive` | Wrote a hard-coded prediction and lesson | Archives without invented content |
| `GET /decisions/{id}/founder-home` | Readiness always fell back to 40; hard-coded "+12" | Computed readiness; no invented deltas |
| `GET /decisions/{id}/slide-review` | Grouped by chunk primary keys; depended on the fabricated deck | Grouped by real page numbers |
| `GET /events/stream` | Unauthenticated; Python `repr` payloads; all tenants | Auth required; JSON; caller's deals only |
| Similar-deal lookup | Pulled other tenants' deals into prompts; invented 0.85 score | Caller's workspace only; no invented score |
| LLM errors | Raw exception text (incl. API key in URL) returned | Sanitised `502 LLM_PROVIDER_ERROR`; key sent in a header |

## 4. Runtime and operations

| Area | Before | After |
|---|---|---|
| Dev server (default settings) | Never answered; ~99% CPU (connector busy loop); ~900k log lines / 8 s | Liveness in ms; < 1% CPU idle over 60 s (enforced in CI) |
| Demo connectors (mock news, LinkedIn, …) | Always on | Opt-in `ENABLE_DEMO_CONNECTORS`, development only |
| LLM mode | `APP_MODE`, `APEX_LLM_MODE`, `ENABLE_REAL_LLM` and `MOCK_LLM_PROVIDER` overlapped | `APEX_LLM_MODE` (`live` \| `test`) is the only switch; other values rejected at start-up; `test` honoured only when `APP_ENV=test` |
| Container | Ran in dev mode (auth off, `create_all`, busy loop) | `APP_ENV=production` by default; refuses to start without valid config; non-root; Python 3.13 |
| `render.yaml` | Python 3.9.6 (EOL); `APEX_LLM_MODE` unset (canned memos on staging) | Python 3.13.18; `APEX_LLM_MODE=live` |
| Dependencies | 28 unpinned Python packages; 21 npm advisories (2 critical, 11 high) | 48 pinned; `pip-audit` and `npm audit` clean |
| CI | None | Boundary guard, backend tests + startup smoke + audit, frontend type check/lint/build/audit, Playwright e2e |

## 5. Removed code (unreachable only)

Deleted in `23d2bd6` after import-graph analysis from every mounted route, page, test, migration and evaluation entry point (`SYSTEM_AUDIT.md` §4.4):

- **Backend:** `archive/`, `scripts/prototyping/`, `agents/`, `ai_providers/` (incl. a canned dossier and "mock Reddit findings" prompts), `services/ai/`, unmounted `storage/`, 13 repositories importing non-existent models, unmounted routers (documents, tasks, an auth fragment), broken/unused services, placeholder connectors returning `[]`, a duplicate `auth/jwt.py`.
- **Frontend:** `lib/api.ts` (~225 dead endpoints plus the silent fabricated-deal fallback), `data/extended_deals.*`, ~60 orphaned components/providers, one-off patch scripts, an e2e spec for deleted routes.
- **Root:** `archive/`, duplicate tests, committed logs. Stale reports moved to `docs/history/` with a "superseded" notice.
- **Kept for Phase 1 re-use:** investment-case components, `DecisionWorkspace`, `services/decisions.ts`, `services/investment-case.ts`, shadcn UI primitives.

## 6. Baseline preservation and safety tags

The roadmap calls for a `pre-cleanup-archive` tag before deletion, and Phase 0 used a `pre-phase-0` tag (→ `4fe8686`) for the same purpose. **Neither tag exists on GitHub.** The automated session that did Phase 0 may push only its working branch. Its tag push was refused (HTTP 403) and was deliberately not worked around. `pre-cleanup-archive` was never created; `pre-phase-0` served as the single pre-deletion baseline.

The baseline does not depend on either tag:

- `4fe8686` is a commit on the PR branch and the parent of every Phase 0 change. Everything deleted can be restored with `git checkout 4fe8686 -- <path>` or compared with `git diff 4fe8686 HEAD`.
- Its parent, `f9df260`, is the current `main`, so the pre-Phase-0 application is also on `main` until PR #1 merges.
- **Merge note:** a squash merge would drop `4fe8686` from `main`'s history. The commit stays reachable only while the branch or PR ref exists. Either use a merge commit (or rebase-merge), or have a maintainer create the tag before merging.

To create the tag (needs a maintainer with push rights):

```bash
git fetch origin claude/vigilant-franklin-dgczar
git tag pre-phase-0 4fe86867119e3c8ce674a5c35e8506d7e9d6c317
git push origin pre-phase-0
```

## 7. Not changed in Phase 0

- No database schema or Alembic migration change (head `b4b2d545a4e0`).
- No new product capability. Tenancy via RLS, cookie sessions, the LLM gateway and the async job runtime are Phase 1–2 (roadmap P1–P2).
