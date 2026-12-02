# Apex Capital OS: System Audit

| | |
|---|---|
| **Audit date** | 2026-12-01 |
| **Commit audited** | `f9df260` ("feat: Add mock connectors and integrate streaming in deal workspace"), branch `claude/vigilant-franklin-dgczar` |
| **Scope** | Entire repository: `backend/`, `frontend/`, root configuration, archives, scripts, tests, deployment |
| **Mode** | Read-only. No application code was modified. All runtime checks ran on an isolated `git archive HEAD` export. |
| **Audience** | Founders, engineering leads, and any VC fund evaluating Apex as an institutional diligence platform |

> **How to read this document.** Every finding is tagged with one of five statuses and backed by a file:line reference or a command whose output is reproduced in [§2](#2-independent-verification-commands-and-results). The repository's own status reports were treated as claims to verify, not as facts. These include `PRODUCTION_READINESS.md`, `LIVE_AGENT_EXECUTION_REPORT.md`, `backend/PHASE_6_REALITY_AUDIT.md`, `ARCHITECTURE.md` and `ALPHA_LAUNCH_REPORT.md`. [§12](#12-repository-claims-vs-verified-reality) lists where those claims do not match the code.

| Tag | Meaning |
|---|---|
| ✅ **VERIFIED** | Implemented and confirmed to work by test or runtime execution |
| 🟡 **PARTIAL** | Real implementation that is incomplete, buggy, or only reachable in narrow conditions |
| 🎭 **SIMULATED** | Returns hard-coded, canned, templated or formula-generated output presented as analysis |
| 💀 **DEAD** | Not reachable from any mounted route or page; broken imports; obsolete |
| ⬜ **MISSING** | Required for the target product; no implementation exists |

---

## 1. Executive summary

Apex Capital OS is a **prototype with a sound core idea and a misleading surface**. Its core idea is *evidence-traceable investment reasoning*: claims linked to verbatim spans and page numbers, a typed provenance graph, and a deterministic integrity gate. That idea is worth keeping.

The surface does not match it:

1. **No diligence agents run in the deployed configuration.** The only live LLM path calls Gemini over REST using one-line personas (`"You are a VC financial analyst..."`). With the default `APEX_LLM_MODE=test`, which `render.yaml` never overrides, `/investor_review` returns a **canned memo about an unrelated B2B compliance SaaS company** for every deal.
2. **Claim extraction, the foundation of evidence grounding, fails at runtime.** It fails on every call (`routes/evidence.py:76`, `services/extraction_service.py:75`).
3. **Fabricated diligence is injected into real user flows.** Every new deal gets a fake pitch-deck evidence row, a "$10B TAM vs 83M users" contradiction and a readiness score of 42 (`routes/decisions.py:74-145`). When the API fails, the frontend silently shows 30 invented companies with first-person analyst opinions (`frontend/lib/api.ts:151-175`).
4. **The development server never serves a request.** A broken background loop spins at 99% CPU (`backend/main.py:109`).
5. **The security posture is not acceptable for confidential deal data.** It has upload path traversal, self-assigned Admin at registration, the LLM API key in URLs that leak into error responses, a JWT secret that bypasses config validation, unauthenticated event streaming and cross-tenant data in LLM prompts.
6. **Roughly 70–80% of the code is dead, simulated or archived.** About 98% of the frontend API client targets endpoints that do not exist.
7. **Missing VC domain model and integrations.** There is no Fund, Company, Deal, Founder, Round or Cap Table model. There is no fund-mandate configuration. There are no real external data integrations, only mocks.

**Verdict:** retain the stack and the provenance/integrity core, and **replace six architectural components** using a strangler pattern (see [§13](#13-retain--improve--replace-matrix) and `TARGET_ARCHITECTURE.md`). A ground-up rewrite is unnecessary. A purely in-place refactor would keep structural blockers in place: the generic `Decision` model, synchronous in-request LLM calls, and no tenant isolation.

---

## 2. Independent verification: commands and results

All commands were executed on 2026-12-01 against an export of `HEAD` in an isolated scratch directory, so the working tree was not touched. The committed log files (`pytest_output*.txt`, `tsc_output*.txt`, `npm_build_output*.txt`) were **not** relied on. They were produced on Python 3.9.6 on a developer's Mac and predate the current `HEAD`.

### 2.1 Environment
```
Python 3.13.18 · Node v22.23.5 · npm 10.9.9 · Linux
```

### 2.2 Backend test suite
```bash
git archive HEAD | tar -x -C $SCRATCH/repo
python3 -m venv $SCRATCH/venv
$SCRATCH/venv/bin/pip install -r backend/requirements.txt      # exit 0
cd backend && $SCRATCH/venv/bin/python -m pytest -q -p no:cacheprovider
```
**Result:** `41 passed, 256 warnings in 11.30s` (exit 0). The suite contains 43 test definitions, of which 41 are collected.

| Observation | Evidence |
|---|---|
| The committed logs claim 51 tests; the current tree collects 41 | `pytest_output4.txt` vs `pytest --collect-only` → `41 tests collected` |
| Not covered: upload, extract-claims via route, `/evaluate`, `/evaluate_adaptive`, `/investor_review` via route, SSE, founder-home | `backend/tests/*` |
| The extraction test monkeypatches `LLMProvider.generate_structured` at class level, which hides the unbound-method bug | `backend/tests/test_intelligence_engine.py` |
| `test_core.py` and `test_auth.py` run `create_all`/`drop_all` on the **application engine** (`db.database.engine`, i.e. whatever `DATABASE_URL` points to). Running pytest with a staging URL exported would drop that database. | `backend/tests/test_core.py:4,9,12`, `backend/tests/test_auth.py:20,23` |
| 256 deprecation warnings: `datetime.utcnow`, Pydantic v1 `class Config`, deprecated `google.generativeai` | pytest output |

### 2.3 Frontend type check, lint, build
```bash
cd frontend && npm ci                                   # exit 0
npx tsc --noEmit                                        # exit 2
npx eslint .                                            # exit 0
NEXT_TELEMETRY_DISABLED=1 npm run build                 # exit 0
npm audit
```
| Check | Result |
|---|---|
| `tsc --noEmit` | ❌ **2 errors**: `app/dashboard/deals/page.tsx(61,63)` and `app/dashboard/page.tsx(93,53)`: `Property 'title' does not exist on type 'Deal'` |
| `eslint .` | ✅ exit 0, but meaningless: `eslint.config.mjs` contains only an `ignores` array and loads no rules |
| `next build` | ✅ exit 0, **only because** `next.config.ts:5` sets `ignoreBuildErrors: true` (log: "Skipping validation of types"). 11 routes built. |
| `npm audit` | ❌ **21 vulnerabilities (2 critical, 11 high, 8 moderate)**, including `next` (range up to 16.4.4), `sharp`/libvips CVEs, `postcss`, `nanoid`, `zod` |

### 2.4 Backend dependency audit
```bash
$SCRATCH/venv/bin/pip-audit -r backend/requirements.txt
```
Advisories: `python-jose 3.5.0` (PYSEC-2026-4298) and transitive `ecdsa 0.19.2` (PYSEC-2026-1325). `requirements.txt` has **28 entirely unpinned packages** and no lockfile. Test tooling (`pytest`, `httpx`, `pytest-asyncio`) is shipped in production requirements. `google-generativeai` is end-of-life.

### 2.5 Runtime: development mode (default settings)
```bash
cd backend && timeout 25 uvicorn main:app --port 8765 &
sleep 6; curl -m 4 localhost:8765/api/v1/health/liveness
```
**Result:** ❌ connection never served (curl exit 7). The `uvicorn` process ran at **99% CPU** and wrote **about 900,000 log lines in about 8 seconds**:
```
ERROR:main:Connector loop error: 'MockNewsConnector' object has no attribute 'publish'
```
Cause: `backend/main.py:109` calls `await connector.publish(event_bus)`. `BaseConnector` has no `publish` method (`core/connectors/base.py`), and `event_bus` is not imported into `main.py`. The exception is raised before the first `await`, so the `while True` loop never yields to the event loop. The loop starts whenever `APP_ENV ∈ {development, test}` (`main.py:123-126`), and `development` is the default (`core/config.py:6`).

### 2.6 Runtime: production-mode end-to-end walkthrough
```bash
export APP_ENV=production ENABLE_AUTH=True ENABLE_WORKSPACES=True \
       CORS_ORIGINS=http://x JWT_SECRET_KEY=smoke-secret-xyz \
       DATABASE_URL=sqlite:///$SCRATCH/smoke.db
alembic upgrade head                                    # ✅ full chain → b4b2d545a4e0
uvicorn main:app --port 8767 &
# then the curl calls below
```
| # | Call | Result | Status |
|---|---|---|---|
| 1 | `POST /api/v1/auth/register` with `"role":"Admin"` | `{"id":1,…,"role":"Admin"}`. **Any anonymous user can self-assign Admin.** | ❌ security |
| 2 | `POST /api/v1/auth/login` (form) | 160-char JWT | ✅ |
| 3 | `GET /api/v1/auth/me` with `Bearer garbage` | **HTTP 500** (should be 401): `jose.exceptions.JWTError: Not enough segments` | ❌ |
| 4 | `POST /api/v1/auth/refresh` | **HTTP 404**: router not mounted | ❌ |
| 5 | `POST /api/v1/decisions/` `{"title":"TestCo Seed"}` | Created, but stored as **"Investment in Unknown Startup"**. The untyped `dict` body expects an undocumented `startup_name` key (`routes/decisions.py:54`). | 🟡 |
| 6 | `GET /decisions/1/evidence` (immediately after creation) | Returns a **fabricated** `"Unknown Startup Deck v1"` pitch-deck evidence row that the user never uploaded | 🎭 |
| 7 | `GET /decisions/1/work-queue` | Returns a **fabricated** High-priority item: "You claim a $10B TAM, but your bottom-up pricing model requires 83M users…" | 🎭 |
| 8 | `POST /decisions/1/upload` (.txt) | `{"document_id":1,"message":"Ingestion successful"}` | ✅ |
| 9 | `POST /decisions/1/documents/1/extract-claims` | `{"detail":"'int' object has no attribute 'content'"}` | ❌ |
| 10 | `POST /decisions/1/investor_review` (**no LLM key configured**) | Returns a full memo: "B2B SaaS platform for enterprise compliance… $1M ARR… Incumbents like AcmeCorp…". **Canned content presented as analysis.** | 🎭 |
| 11 | `POST /decisions/1/evaluate_adaptive` | HTTP 500: `AttributeError: 'NoneType' object has no attribute 'id'` | ❌ |
| 12 | `POST /decisions/1/evaluate` | `"Domain pack venture_capital not found."` Requires a seed script that runs `drop_all`. | ❌ |
| 13 | `GET /api/v1/users/` | `[{"id":1,"created_at":…}]`: empty response schema; lists all users across tenants | 🟡 |
| 14 | `GET /api/v1/events/stream` without a token | HTTP 200: **unauthenticated** | ❌ security |

---

## 3. System map

### 3.1 Topology

```mermaid
flowchart LR
  subgraph FE[Next.js 16 frontend]
    P1[/onboarding/] --> SVC[services/deals.ts]
    P2[/dashboard, /deals/] --> SVC
    P3[/deals/id: hard-coded/]
    P4[/portfolio, memory, settings: static/]
    API[lib/api.ts ~230 methods, ~225 dead] -.fallback.-> MOCK[(data/extended_deals.ts: 30 fake deals)]
    SSE[hooks/useEventStream] 
  end
  subgraph BE[FastAPI backend]
    R[8 mounted routers] --> RE[reasoning_engine/*]
    R --> SV[services/*]
    RE --> LLM[services/llm_provider.py: Gemini REST]
    SV --> LLM
    LOOP[main.py connector loop: busy-spins] -.-> MC[core/connectors/mock_*]
    EV[routes/events.py SSE]
  end
  DB[(SQLite default / Postgres on Render)]
  SVC --> R
  SSE --> EV
  BE --> DB
  LLM --> G[(Gemini API)]
```

### 3.2 Backend: mounted routes (`backend/main.py:55-62`, prefix `/api/v1`)

| Router | Endpoints | Status |
|---|---|---|
| `/health/liveness`, `/health/readiness`, `/` | static / `SELECT 1` | ✅ (prod mode); ❌ dev mode (busy loop) |
| `auth` (`auth/routes.py`) | `POST /login`, `POST /register`, `GET /me` | ✅ login/me; ❌ register allows role self-assignment (`auth/routes.py:28,78`) |
| `users` (`routes/users.py`) | CRUD | 🟡 schemas are empty `pass` classes (`schemas/user.py`); global, not tenant-scoped |
| `decisions` (`routes/decisions.py`, 539 lines) | list, create, get, status, human_decision, timeline, compare, executive-summary, slide-review, work-queue, founder-home | List/get/status ✅. Create 🎭 (seeding at `:74-145`). `compare` 🎭 (`:264-312`, ignores v1/v2). `executive-summary` 🟡 (in-process cache). `slide-review` 🟡 (chunk PK used as slide number, `:358`). `founder-home` 🎭 (hard-coded `"+12"` at `:537`; reads `readiness_score` but the service returns `readiness_index`, so the score is always 40, `:497`). `human_decision` 🟡 (unique constraint → second POST = 500, `db/models.py:480`) |
| `evidence` (`routes/evidence.py`) | upload, evidence, extract-claims, claims | Upload 🟡 (path traversal `:26`, original deleted). `POST /evidence` 🟡 (IDOR, `:51`). Extract ❌ (`:76`) |
| `reasoning` (`routes/reasoning.py`) | evaluate, evaluate_adaptive, status, adaptive-trace | 🟡 / ❌ (see §5) |
| `execution` (`routes/execution.py`) | action-plans, archive | 🎭 "MOCK AI" (`:20`); hard-coded outcome |
| `investor_review` (`routes/investor_review.py`) | review | 🎭 by default (`:18`); `str(e)` returned to client (`:25,27`) |
| `events` (`routes/events.py`) | SSE stream | ❌ unauthenticated; dict payload not JSON-encoded (`:29`), so the client `JSON.parse` fails; nothing publishes to it |

**Present but not mounted (💀):** `routes/documents.py`, `routes/tasks.py` (imports a missing `Task` model), `routes/auth.py` (a 15-line fragment with no router), `storage/routes.py` (references a missing `UploadedFile` model).

### 3.3 Database (`backend/db/models.py`, 648 lines)

- **42 tables.** The central entity is a generic `Decision` (`:72`) with nullable `workspace_id` (`:75`). `DecisionSubject` (`:61`) stands in for the company. Most structured data is stored as JSON-in-`Text` (`*_json` columns).
- **Provenance tables of value:** `documents` (`:303`), `chunks` (`:315`, with page number), `claims` (`:327`, with `source_chunk_id` + `quoted_evidence_span`), `graph_nodes`/`graph_edges` (`:209-226`), `reasoning_runs` (`:342`, with stage checkpoints), `evidence_conflicts`, `challenge_tasks`/`challenge_findings`, `recommendations` (versioned), `decision_integrity_envelopes`, `human_decision_records`, `domain_events`.
- **No VC domain entities.** There is no Fund, LP, Company, Person/Founder, Deal, Round, Security, CapTable, Valuation, ICMeeting or Vote. `database/conversation_models.py` declares FKs to a `deals` table that does not exist (💀).
- **Engine:** SQLite default (`core/config.py:33`); Postgres on Render (`render.yaml`). Plain `sessionmaker` (`db/database.py`), no pool tuning, synchronous sessions.
- **Migrations:** a linear Alembic chain of 9 revisions that upgrades cleanly (verified §2.6). **Drift:** `investor_meetings` and `investor_questions` exist in models but have no migration. Several services reference columns that do not exist (`EvidenceConflict.created_at`, `ReviewRun.created_at`, `ChallengeTask(evidence_id=…)`).
- **Git history** contains previously committed SQLite DB files (`backend/apex_capital.db`, `backend/deals.db`, `backend/apex.db`). Their contents are recoverable from history and should be reviewed for sensitive data.

### 3.4 Frontend (`frontend/`, Next 16.2.7 / React 19.2.4 / Tailwind 4 / shadcn)

| Route | Data source | Status |
|---|---|---|
| `/` | static, founder-facing marketing ("Raise your next round") | 🟡 wrong audience for the VC target |
| `/login`, `/register` | `fetch('/api/auth/...')`, **missing `/v1`** (`app/login/page.tsx:27`, `app/register/page.tsx:30,45`) | ❌ cannot log in against the real backend |
| `/onboarding` | real `DealsService` calls (create → upload → extract → review) | 🟡 real calls, but the downstream steps fail or return canned output; the progress "log" is written client-side |
| `/dashboard` | real deal list + hard-coded insights ("Acme Corp", "Nova AI") + broken SSE | 🟡/🎭 |
| `/dashboard/deals` | real `DealsService.getDeals`; "Last Updated" hard-coded "Today" | 🟡 |
| `/dashboard/deals/[id]` (222 lines) | **entirely hard-coded "Nova AI Investment Case"** for every id (`:38`, `:123-129`); 5 tabs show permanent "Autonomous agents are actively compiling data" spinners (`:199,212`) | 🎭 |
| `/dashboard/portfolio`, `/memory`, `/settings` | static mock content ("Acme Corp, Globex, Initech", `founder@acmecorp.com`) | 🎭 |
| Dashboard shell | workspace hard-coded "Sequoia Capital" (`app/dashboard/layout.tsx:40`) | 🎭 |

**Network layer:** five separate HTTP clients (`lib/api.ts`, `services/deals.ts`, `services/decisions.ts`, `services/investment-case.ts` (axios, no auth), and raw `fetch` with hard-coded hosts). `lib/api.ts` (652 lines, 237 `any` generics) declares about 230 methods. **About 225 target endpoints that do not exist** (`/intelligence`, `/data-room`, `/fund-os`, `/sourcing`, `/knowledge-graph`, …). They are leftovers from code now in `archive/`.

**Auth token mismatch:** `AuthContext` writes `localStorage['token']` (`context/AuthContext.tsx:88`). The API clients read `localStorage['apex_access_token']` (`lib/api.ts:40,64`), which is only written by the refresh path (`lib/api.ts:31`), and that path calls an unmounted endpoint. With `ENABLE_AUTH=true` (mandatory in staging/prod, `core/config.py:75`), **every authenticated call fails**. The app only appears to work because development mode substitutes a fake Admin user (`auth/dependencies.py:12-13`).

### 3.5 Integrations

| Integration | Reality |
|---|---|
| Gemini (REST) | ✅ live path (`services/llm_provider.py`) |
| Anthropic / OpenAI | 💀 `ai_providers/claude_provider.py`, `openai_provider.py` are never imported by live code; model IDs are stale (`claude-3-5-sonnet-latest`, `gpt-4o-mini`) |
| News, GitHub, LinkedIn, Regulatory, RSS | 🎭 `core/connectors/mock_*.py` return hard-coded items (e.g. "Stripe raises new round at $65B", `mock_news.py:18-33`); the "real" versions return `[]` (`github.py`, `linkedin.py`, `regulatory.py`, `rss.py`, `internal_docs.py`) |
| CRM (Affinity/HubSpot), company databases, registries, web search | ⬜ none. Archived fixtures only. |
| S3 storage | 💀 `storage/s3_storage.py` is not mounted |
| E-mail, calendar, Slack | ⬜ (archived fixtures only) |

### 3.6 Deployment

| Artifact | Finding |
|---|---|
| `backend/Dockerfile` | `python:3.11-slim`, runs as root, **no `APP_ENV`**, so containers run in dev mode: auth off, `create_all`, busy loop |
| `render.yaml` | `PYTHON_VERSION 3.9.6` (EOL; mismatches Docker 3.11). Sets `APP_MODE=live`, which **no runtime code reads**. Never sets `APEX_LLM_MODE`, so staging serves canned memos. Free-plan Postgres. Upload disk mounted at a path that does not match `LOCAL_UPLOAD_DIR`. |
| `vercel.json` | frontend only |
| CI | ⬜ **none**. No `.github/`, no pipeline runs tests, types or lint. |

---

## 4. Five-way capability classification

### 4.1 ✅ VERIFIED: works today
| Capability | Evidence |
|---|---|
| FastAPI app, router modularisation, health endpoints (production mode) | §2.6; `backend/main.py:55-89` |
| Alembic migration chain applies cleanly to an empty DB | §2.6 `alembic upgrade head` |
| Password hashing (bcrypt), JWT issue/verify, `/auth/me` | §2.6 #2; `auth/password.py`, `auth/jwt_handler.py` |
| Workspace-scoped decision listing and per-decision access check | `routes/decisions.py:19-22`; `auth/dependencies.py:54-70`; `tests/test_staging_authorization.py` (passing) |
| Decision CRUD and status transitions | §2.6 #5; `routes/decisions.py:151-176` |
| Text/Markdown/PDF ingestion: PyMuPDF, page-level chunks, SHA-256 hash, NFKC normalisation | §2.6 #8; `services/ingestion_service.py:33-67` |
| Gemini REST client: 30s timeout, 3 attempts, exponential backoff with jitter, `RetryInfo` honoured, fail-fast on auth/quota, real token counts | `services/llm_provider.py:72-151`; `tests/test_llm_provider_retry.py` |
| Staged reasoning-run checkpointing (`stage_status`, `intermediate_state_json`) | `reasoning_engine/engine.py:97-162` |
| Typed provenance graph with edge-contract validation and BFS trace | `services/graph_service.py`; `tests/test_graph_integrity.py` |
| Deterministic integrity policy and envelope (severity rollup → BLOCKED / CRITICAL_REVIEW_REQUIRED) | `reasoning_engine/integrity_policy.py:55-62`; `services/integrity_service.py`; `tests/test_decision_integrity.py` |
| Frontend production build (with type checking disabled) and shadcn/Radix primitives | §2.3; `frontend/components/ui/*` |

### 4.2 🟡 PARTIAL: exists but incomplete or buggy
| Capability | Defect | Evidence |
|---|---|---|
| Claim extraction with verbatim-span verification | Good prompt and span check, but **fails at runtime**: wrong arguments from the route; class method called without an instance; only the first 3 chunks (pages) processed; token counts hard-coded to 1200/300 | `routes/evidence.py:72,76`; `services/extraction_service.py:10,75,94-95`; §2.6 #9 |
| Adaptive reasoning (escalation → targeted challenge → synthesis) | Uses only `agents[0]` (`adaptive_controller.py:115`). Memory context is mocked as empty (`:118`). Domain-specific escalation rules never fire because `domain_pack_name` is not passed. `HUMAN_REVIEW_REQUIRED` signals are dropped (`:141`). A duplicate `ChallengeFinding` insert violates a unique constraint and is swallowed. Run fingerprint is counts-only and unique, so a failed run can block re-evaluation permanently. 500 in practice (§2.6 #11). | `reasoning_engine/adaptive_controller.py` |
| Multi-agent "deliberative" engine | The "challenger" is simply the next agent in the list (`engine.py:121`). "Parallel" topology is sequential. Agents are DB-seeded one-liners. Requires a seed script that drops all tables. | `reasoning_engine/engine.py`; `db/seed_demo_data.py:16,29-31` |
| Escalation policy | Keyword and threshold rules; status compare `!= "Resolved"` vs writer `"RESOLVED"`, so resolved conflicts keep escalating | `services/escalation_policy_service.py:47`; `services/orchestrator_service.py:75` |
| Human IC decision record | Persists, but one record per decision (unique), so a revision returns 500; no workflow gate enforced downstream | `routes/decisions.py:178-237`; `db/models.py:480` |
| Workspace tenancy | Access check skipped when `workspace_id` is NULL (`auth/dependencies.py:63`). `/users` global. `ENABLE_WORKSPACES` read nowhere except config validation. `WorkspaceMembership.role` never enforced. Similarity service pulls decisions from **all** tenants into prompts. | as cited |
| Upload | Works for pdf/txt/md, but: path traversal (`routes/evidence.py:26`); no size limit; original file deleted after parse; unsupported types → 500 after an orphan `Document` row is committed | `routes/evidence.py:16-42`; `services/ingestion_service.py:99-100` |
| Telemetry / cost accounting | Real token counts, but flat $0.005/$0.015 per 1k rates (old gemini-1.5-pro pricing) applied to every model; budget checked once before the run | `reasoning_engine/engine.py:75-84` (budget check at `:84`); `services/telemetry_service.py:23-26` |
| Meeting service | LLM brief/notes parsing; no route; tables have no migration | `services/meeting_service.py` |
| Readiness score | Transparent additive formula, honestly labelled; but a founder-readiness index, not diligence confidence | `services/confidence_service.py` |
| Frontend investment-case components | `investment-case/*`, `workspace/DecisionWorkspace.tsx`, `workspace/EvidenceExplorer.tsx` are reasonable UIs, but **unmounted** and their backend endpoints (`/investment-case`, `/assumptions`, `/claim-links`, `/conflicts`) do not exist | `frontend/services/investment-case.ts` |
| Onboarding flow | Real API sequence, but downstream steps fail or are canned | `frontend/app/onboarding/page.tsx:25-69` |

### 4.3 🎭 SIMULATED: canned, templated or fabricated output
| Capability | What it actually returns | Evidence |
|---|---|---|
| Investor review / IC memo | `DeterministicTestProvider` canned memo (B2B compliance SaaS, "$1M ARR", "AcmeCorp") whenever `APEX_LLM_MODE != "live"`, which is the default and the staging setting | `routes/investor_review.py:18`; `services/llm_provider.py:155-306` (e.g. `:263`); `core/config.py:8`; §2.6 #10 |
| New-deal content | Fake ReviewRun, 3 canned ActionItems, canned EvidenceConflict, fake deck Evidence, DomainEvent `score: 42` on **every** deal creation | `routes/decisions.py:74-145`; §2.6 #6-7 |
| Version comparison | Ignores requested versions; confidence = `50 - conflicts*5` | `routes/decisions.py:264-312` (formula at `:298-299`) |
| Action plans / archive / post-mortem | "MOCK AI" fixed milestones; hard-coded predicted outcome and lessons | `routes/execution.py:20`; `:36-57` |
| Founder-home progress | `"progress_since_last_upload": "+12"` | `routes/decisions.py:537` |
| Similar historical deals | Every completed decision in the pack, `similarity_score: 0.85 # Mocked` | `services/similarity_service.py:32` |
| Learning / calibration | `"learning_velocity": "+12% this month" # Mocked`; calibration never fed | `services/memory_service.py:25`; `services/calibration_service.py` |
| External intelligence | Hard-coded news, GitHub, LinkedIn, regulatory and RSS items | `core/connectors/mock_*.py` |
| Agent debate simulation | if/else strings for "Sarah (Financial)", "David (Market)", "Elena (Technical)" | `agents/orchestrator.py:29-50` (also 💀) |
| Deal workspace | Same "Nova AI" content for every deal id; fake agent spinners | `frontend/app/dashboard/deals/[id]/page.tsx:38,123-129,199,212` |
| Dashboard / portfolio / memory / settings | Static fabricated companies, transcripts, users | `frontend/app/dashboard/*` |
| API failure fallback | Silently substitutes 30 fabricated deals, including invented first-person analyst opinions ("I spoke with 3 former customers…"); defaults to deal "1000" | `frontend/lib/api.ts:88-103,151-175`; `frontend/data/extended_deals.ts` |
| Evaluation "LIVE" pilot | `LIVE_PILOT_REPORT.json` contains test-stub scores (latencies 3–14 ms); the "smoke gate" prints PASSED despite "Execution mode is not 'live'" | `backend/evaluation/LIVE_PILOT_REPORT.json`; `backend/evaluation/pilot_harness.py:252,302` |
| Golden evaluation dataset | 10 synthetic 3–5 sentence cases with answer labels embedded in the inputs ("(Contradiction)") | `backend/evaluation/datasets.py` |

### 4.4 💀 DEAD or obsolete
| Area | Evidence / size |
|---|---|
| Multi-provider LLM router, Claude/OpenAI/Gemini/Mock providers, 20+ prompt templates, including a **Supertails-specific canned dossier** and prompts instructing the model to "Return an array of mock Reddit findings" | `backend/ai_providers/*` (imported only by `archive/`) |
| Async LLM committee (8 roles), contradiction detector, scenario engine | `backend/services/ai/*` (never imported) |
| 14 of 16 repositories (import models that don't exist: `Deal`, `Company`, `Founder`, `Task`, `InvestmentMemo`, `PortfolioCompany`, `AuditLog`, …) | `backend/repositories/*` |
| Duplicate/unused modules | `auth/jwt.py`, `routes/auth.py`, `routes/documents.py`, `routes/tasks.py`, `storage/*`, `database/conversation_models.py`, `models/__init__.py` (empty), `agents/orchestrator.py` |
| Broken unused services | `audit_service.py` (missing `AuditLog`), `fundraising_memory_service.py`, `living_data_room_service.py`, `investment_case_read_service.py`, `memory_service.py`, `calibration_service.py` |
| Broken scripts | `db/reset_demo_data.py`, `seed_fund_fit.py` (POSTs to non-existent `/fund/deals/{i}/fit`), 27 `backend/scripts/prototyping/*` regex patchers and raw `ALTER TABLE` scripts |
| Archives | `backend/archive/` (~16k LOC of legacy engines and fixtures); root `archive/` (~8.7k LOC) |
| Frontend | ~225 of ~230 `lib/api.ts` methods; ~70 orphaned components/providers (`GlobalDealProvider`, `GlobalPortfolioProvider`, `DealProvider`, `SmartInsightsWidget`, `workspace/*`, `deck/*`, `research/*`, `data-room/*`, …); `patch_*.py`, `update_deals*.{py,js}`, `update_web_research_model.py` (a frontend script that regex-edits backend ORM); unused deps (`react-force-graph-2d`, `@hello-pangea/dnd`, `geist`, `sonner`, `react-markdown`); `e2e/nexus-demo.spec.ts` and `tests/e2e/*` target deleted routes and a non-existent seed script; redirects in `next.config.ts` to non-existent routes |
| Repository noise | ~25 root status reports; committed `pytest_output*.txt`, `tsc_output*.txt`, `npm_build_output*.txt`; `test_frontend_api.js` |

### 4.5 ⬜ MISSING: must be built from scratch
| Capability | Notes |
|---|---|
| VC domain model | Fund, Mandate, Company, Person/Founder, Deal, Round, Security, CapTable, Document, DataRoom, Workstream, Finding, Memo, ICMeeting, Vote |
| Fund configuration | Thesis, stage, cheque size, ownership targets, geography, sector focus, exclusions, scoring rubric, IC memo template. None exists in live code; the archived version is a hard-coded India consumer fund (`backend/archive/legacy/fund_engine/fund_model.py`). |
| Sector-specific diligence playbooks | Consumer, SaaS, fintech, healthcare, AI, climate. Not present in any form. |
| Durable orchestration runtime | No job queue, workflow engine, parallelism or human-in-the-loop gate. All LLM work runs synchronously inside HTTP requests and can hold a worker for minutes (`services/llm_provider.py:75-160` with `time.sleep`). |
| LLM gateway with schema-validated structured output, tool use, versioned prompts, per-tenant cost policy | The schema is pasted into prompt text; responses are never validated (`services/llm_provider.py:58-70,125-129`) |
| Retrieval | No embeddings, vector index, hybrid search or citation-aware retrieval. Agents receive every claim stuffed into the prompt. |
| Document intelligence | OCR, table extraction, XLSX financial models, PPTX decks, DOCX legal documents, data-room folder structure. Unsupported types are rejected (`services/ingestion_service.py:99-100`) even though `pandas`/`openpyxl`/`python-pptx` are installed. |
| Specialist diligence agents | See §5.3: 10 of 12 requested areas have no working agent |
| Deterministic financial and valuation engines | Unit economics, cohort/retention maths, burn/runway, cap-table and dilution waterfall, VC-method / comps / DCF valuation, fund-return (MOIC/IRR, ownership at exit) |
| External data connectors | Web search/fetch, CRM, company databases, public registries, social media |
| Evidence-grounded confidence model | LLM self-reported confidence is used as-is |
| IC workflow | Memo versioning, reviewer comments, voting, conditions, DOCX/PDF export, decision audit |
| Enterprise security | Audit log, row-level security, SSO/OIDC, invitation flow, encryption-at-rest policy, data retention and deletion, rate limiting (middleware exists at `core/middleware.py` but is not registered) |
| Evaluation on real cases; CI/CD; observability | No CI; no tracing; `print()` logging (28 calls) |

---

## 5. AI agents and orchestration

### 5.1 What runs
The import graph from mounted routers reaches only:
- `reasoning_engine/engine.py` (`UniversalReasoningEngine`)
- `adaptive_controller.py`, `challenge_engine.py`, `integrity_policy.py`, `prompts.py`
- `services/extraction_service.py`, `ingestion_service.py`, `investor_review_service.py`
- `services/llm_provider.py`, the only LLM client used. It is Gemini-only (`:55`), and `APEX_*_PROVIDER` settings are only written into run records.

### 5.2 Orchestration assessment
| Property | Status | Evidence |
|---|---|---|
| Framework | Hand-rolled sequential loops; no graph/workflow engine | `requirements.txt` has no orchestration framework |
| Parallelism | None. The "parallel" topology means "skip round 2". | `reasoning_engine/engine.py:117-148` |
| State passing | JSON dumped into the next prompt; claims joined with a literal `"\\n"` | `engine.py:190-191`; `prompts.py:13-14` |
| Checkpoint/resume | ✅ implemented, but the HTTP route never passes `run_record_id`, so only the eval harness can resume | `routes/reasoning.py:21` |
| Retries | HTTP-level only | `services/llm_provider.py:72-151` |
| Human-in-the-loop | Status label only; nothing is blocked | `reasoning_engine/integrity_policy.py`; `routes/decisions.py:178-237` |
| Failure handling | An exception leaves the run "Running", and the guard then blocks all future evaluations of that decision | `adaptive_controller.py:53-58` |
| Structured output | Prompt-embedded schema; no `responseSchema`; no validation; crude fence-stripping | `services/llm_provider.py:58-70,125-129` |
| Secrets | API key in URL query string (`:55`); exception text containing the URL is returned to clients | `routes/investor_review.py:25,27`; `routes/reasoning.py:24,40` |

### 5.3 Coverage of requested diligence capabilities
| Requested capability | Live | Dead / archived | Verdict |
|---|---|---|---|
| Company and founder intelligence | No | "Founder Agent" in `services/ai/committee_orchestrator.py` | ⬜ |
| Market sizing and industry research | One-line "Market Expert" persona (not run on the adaptive path) | `ai_providers/prompt_templates.py` MARKET_RESEARCH | ⬜ |
| Competitor benchmarking | No | COMPETITOR_ANALYSIS template | ⬜ |
| Commercial diligence | No | CUSTOMER_REFERENCE_SCRIPT template | ⬜ |
| Financial analysis | One-line persona + extraction categories; no calculations | | 🟡 (extraction broken) |
| Product and technology | No | "Technology Agent" | ⬜ |
| Legal and regulatory risk | No ("Cap Table" extraction tag only) | "Legal Agent" | ⬜ |
| Data room analysis | No | `living_data_room_service.py` (broken) | ⬜ |
| Valuation and returns | **Nowhere** (live or dead) | archived ownership maths only | ⬜ |
| Fund-fit assessment | No | archived India-specific exact-string matching (`thesis_fit.py`) | ⬜ |
| Red-team challenge | "Devil's Advocate" one-liner; targeted challenge engine (partial) | `red_team_agent` (archived) | 🟡 |
| IC memo generation | Founder-facing investor-review memo; canned by default | INVESTMENT_MEMO, IC_RECOMMENDATION templates | 🎭 |

### 5.4 Tools, retrieval, grounding
- **Tool use:** none (no function calling, web search, calculators or document retrieval).
- **RAG:** none. Similarity is mocked.
- **Grounding:** the **design is the strongest asset in the repository**. Claims carry `source_chunk_id` and `quoted_evidence_span`; spans are verified by normalised substring match (`extraction_service.py:120-131`); chunks carry `page_number`; `evaluation/metrics.py:32` walks recommendation → claim → chunk → document → span. It is not usable in production today because extraction fails and traceability is checked only in the eval harness.

### 5.5 Sector neutrality
The live prompts are generic to the point of being empty. Sector bias comes from hard-coded artefacts:
- the B2B-SaaS canned memo
- the TAM/users seeded conflict
- the Supertails (Indian pet care) mock dossier (`ai_providers/mock_provider.py:6-120`)
- the archived India consumer fund thesis

Every deal is hard-wired to `domain_pack_id="venture_capital"` (`routes/decisions.py:70`).

---

## 6. UI/UX assessment

| Dimension | Finding |
|---|---|
| Audience | The landing page is founder-facing ("Raise your next round with confidence"); the dashboard is partner-facing. The target product (decided 2026-12-01) is **VC funds only**. |
| Information architecture | 4-item sidebar; deal workspace is a vertical list of 9 tabs, of which 2 show static content and 7 show spinners. No document list, claims, evidence, assumptions, conflicts, run status, IC memo or decision-recording UI on any live route. |
| Data density | Content is capped at `max-w-4xl`/`5xl`; tables have at most 3 columns. Institutional users expect dense, sortable, filterable grids. |
| Consistency | Three colour systems coexist (theme tokens, raw `slate-*`, light pastels inside a forced dark theme). Two competing navigation components (`WorkspaceNav.tsx`, `TopNav.tsx`) plus the sidebar. |
| Accessibility | Clickable `div`/`tr` without role, tabIndex or keyboard handlers (`app/dashboard/page.tsx:87-91`, `deals/page.tsx:56-60`). Tabs without `role="tablist"`/`aria-selected` (`deals/[id]/page.tsx:63-71`). Labels without `htmlFor` (`onboarding/page.tsx:97,106`). Colour-only status. No skip link or live region. `ACCESSIBILITY_AUDIT.md` audits routes that no longer exist. |
| Error states | Errors are logged to console and render as empty states, so a backend outage looks like an empty pipeline. `LoadingState`/`ErrorState`/`EmptyState` components exist but are unused. |
| Export | No IC memo export. `PrintActions.tsx` (window.print) is orphaned; print CSS hides all `button` elements. |
| Theming | Dark mode forced (`app/layout.tsx:21`); no light theme. |

---

## 7. Architecture assessment

| Concern | Assessment |
|---|---|
| Domain abstraction | The "universal decision intelligence" abstraction (`Decision`, `DomainPack`, `DecisionSubject`) was designed for strategy, ops and VC decisions generically. It is a poor fit for VC objects (funds, rounds, instruments, cap tables, IC votes) and forces JSON blobs. **Replace with an explicit VC domain model**, keeping the provenance tables. |
| Layering | Routes query the ORM inline; the repository layer is broken; services import routes' concerns ad hoc; imports scattered inside functions. |
| Execution model | Synchronous LLM calls in request handlers; in-process SSE fan-out and in-process caches; nothing works across multiple workers. **Replace with a durable job runtime.** |
| LLM abstraction | Three overlapping stacks (`services/llm_provider.py`, `ai_providers/*`, `services/ai/*`), only one live. **Replace with a single gateway.** |
| Configuration | `APP_MODE`, `APEX_LLM_MODE`, `ENABLE_REAL_LLM`, `MOCK_LLM_PROVIDER` all overlap; production behaviour depends on an unset variable. |
| Frontend data layer | Five HTTP clients, three overlapping deal-state providers, polling plus SSE, no caching or deduplication. **Replace with a generated typed client + TanStack Query.** |

---

## 8. Security assessment (ranked)

| # | Severity | Finding | Evidence |
|---|---|---|---|
| S1 | **Critical** | Upload path traversal: `temp_path = f"/tmp/{file.filename}"`. A `../` filename gives arbitrary file write, then `os.remove` of the same path. | `backend/routes/evidence.py:26` |
| S2 | **Critical** | Privilege escalation: public `/auth/register` accepts a caller-supplied `role`, including Admin | `backend/auth/routes.py:28,78`; §2.6 #1 |
| S3 | **High** | LLM API key placed in the URL query string. Exception text (which includes the URL) is returned to clients via `detail=str(e)` and stored in `errors_json`. | `backend/services/llm_provider.py:55`; `routes/investor_review.py:25,27`; `routes/reasoning.py:24,40`; `routes/evidence.py:79` |
| S4 | **High** | JWT secret read from `os.environ` with a hard-coded fallback, bypassing the Pydantic validator that rejects default secrets in production. A secret supplied only via `.env` is ignored. | `backend/auth/jwt_handler.py:9`; `core/config.py:81` |
| S5 | **High** | Auth disabled by default; every request becomes a synthetic Admin. The Dockerfile does not set `APP_ENV`. | `backend/auth/dependencies.py:12-13`; `core/config.py:42`; `backend/Dockerfile` |
| S6 | **High** | Cross-tenant data exposure: similarity service injects other workspaces' decision titles and companies into LLM prompts; `/users` is global; SSE broadcasts all events to all clients without auth | `services/similarity_service.py:20-33`; `routes/users.py`; `routes/events.py:8`; §2.6 #13-14 |
| S7 | **High** | IDOR: `POST /decisions/{id}/evidence` trusts `decision_id` from the request body. Access check skipped when `workspace_id` is NULL. | `routes/evidence.py:51`; `auth/dependencies.py:63` |
| S8 | **High** | Tests can drop the configured database (`create_all`/`drop_all` on the app engine); seed scripts `drop_all` the configured DB | `tests/test_core.py:4-12`; `db/seed_demo_data.py:16`; `db/init_db.py:13` |
| S9 | **Medium** | CORS default `*` with `allow_credentials=True` (blocked only in staging/prod) | `core/config.py:36`; `main.py:42-48` |
| S10 | **Medium** | Malformed token → 500 (middleware catches `JWTError`, but the decoder raises `HTTPException`/`ValueError`); no refresh endpoint; no revocation or logout; no lockout; rate-limit middleware not registered | §2.6 #3-4; `core/logging_middleware.py:25`; `core/middleware.py` |
| S11 | **Medium** | Frontend stores JWTs in `localStorage` (XSS-exposed); no route guards (`middleware.ts` absent) | `frontend/context/AuthContext.tsx:88` |
| S12 | **Medium** | Vulnerable dependencies: 21 npm (2 critical), `python-jose`/`ecdsa`; unpinned Python dependencies | §2.3, §2.4 |
| S13 | **Medium** | No audit trail (`audit_service.py` is broken); per-request logs include user id, role and IP; 28 `print()` calls; confidential founder material sent to an LLM provider with no redaction or data-processing controls | `services/audit_service.py`; `core/logging_middleware.py` |
| S14 | **Low** | Historical SQLite DBs in git history; container runs as root | git history; `backend/Dockerfile` |

No live API keys were found in the tree or history (searched for `sk-`, `AIza`, `AKIA`, `ghp_`).

---

## 9. Scalability assessment

| Constraint | Impact |
|---|---|
| Synchronous, in-request LLM calls with `time.sleep` backoff | A single multi-stage evaluation holds a worker for minutes; concurrent diligence runs exhaust workers |
| In-process SSE queues, executive-summary cache, rate limiter | Break under multiple workers or instances; lost on restart |
| SQLite default; no pool tuning; JSON-in-Text | No concurrent writes; no indexing or querying of structured findings |
| One chunk per PDF page; full-context prompting | Token cost grows linearly with data-room size; long data rooms exceed context |
| Local disk storage; originals deleted | No horizontal scale; no re-processing; no audit of source material |
| No queue back-pressure, idempotency keys or per-tenant quotas | One fund's large data room can starve others |

---

## 10. Technical debt inventory

| Item | Quantity / evidence |
|---|---|
| Dead and archived code | ~16k LOC `backend/archive/`, ~8.7k LOC `archive/`, ~225 dead API methods, ~70 orphaned frontend modules, 14 broken repositories, ~9 unused services |
| Duplicate implementations | 3 LLM stacks; 2 JWT modules; `db/` vs `database/` vs empty `models/`; 5 frontend HTTP clients; 3 deal-state providers; 2 e2e spec copies |
| Exception hygiene | 41 `except Exception` and 9 bare `except:` in non-archive backend code |
| Deprecated APIs | ~90 uses of `datetime.utcnow` / Pydantic v1 `.dict()` / `class Config`; FastAPI `on_event`; `google.generativeai`; SQLAlchemy `Query.get` |
| Type safety | `ignoreBuildErrors: true`; 237 `any` generics in `lib/api.ts`; untyped `dict` request bodies (`routes/decisions.py:25`) |
| Tooling | No CI; empty ESLint config; no frontend unit tests; no Playwright config; e2e specs target deleted routes |
| Process smell | 27+ scripts that regex-patch source files and run raw `ALTER TABLE` outside Alembic, suggesting the codebase was assembled by generation and patching rather than reviewed changes |

---

## 11. What is worth retaining

| Asset | Why it is valuable | Location |
|---|---|---|
| Provenance data model: Document → Chunk(page) → Claim(verbatim span) → Graph edges → Recommendation | Exactly what institutional diligence needs: every statement traceable to a source page | `db/models.py:303-342`, `services/graph_service.py` |
| Extraction prompt (provenance classes, verbatim span requirement) and span verification | Best prompt in the repository; becomes the seed of the Evidence Extraction agent | `services/extraction_service.py:17-70,120-131` |
| Integrity policy (deterministic severity gate) | Correct pattern: rule-based gates over LLM output | `reasoning_engine/integrity_policy.py` |
| Run checkpointing concept | Maps directly onto durable workflow state | `reasoning_engine/engine.py` |
| LLM retry/backoff/quota classification logic | Port into the new gateway | `services/llm_provider.py:72-151` |
| Traceability metric | Becomes a CI-enforced evaluation | `evaluation/metrics.py:32` |
| Workspace membership check and its tests | Starting point for fund-scoped authorisation | `auth/dependencies.py:54-70`, `tests/test_staging_authorization.py` |
| Stack: FastAPI, SQLAlchemy 2, Alembic, Postgres, Next.js 16, Tailwind 4, shadcn/Radix | Modern, mainstream, hireable | — |
| Investment-case UI components (assumptions, claim links, conflicts, override with rationale) | Good interaction patterns for analyst review | `frontend/components/investment-case/*`, `workspace/DecisionWorkspace.tsx` |

---

## 12. Repository claims vs verified reality

| Claim (source) | Reality |
|---|---|
| "Production Ready Alpha" (commit `4624cf2`, `PRODUCTION_READINESS.md`) | Dev server cannot serve requests; staging serves canned memos; login fails against the real backend; critical security issues (§8) |
| 12-agent live workflow (`LIVE_AGENT_EXECUTION_REPORT.md`) | Exists only in `backend/archive/legacy/agentic_workflow_engine/`; unreachable |
| Every adaptive step "LIVE_FUNCTIONAL"; `SynthesisPreservationValidator` (`backend/PHASE_6_REALITY_AUDIT.md`) | The adaptive path returns 500 (§2.6 #11); the named validator does not exist (only a 3-key `SynthesisSchemaValidator`, `adaptive_controller.py:17-29`) |
| "Zero-network-call confirmed" adaptive graph (`backend/ADAPTIVE_GRAPH_COMPLETION_REPORT.md`) | Confirms it was validated with a deterministic stub, not a model |
| Model-agnostic provider router with Pydantic validation (`ARCHITECTURE.md` §6) | Router is dead code; the live path is Gemini-only with no response validation |
| `LIVE_PILOT_REPORT.json` | Test-mode stub output written under a "LIVE" filename |
| 51 passing tests (`pytest_output4.txt`) | 41 tests in current tree (§2.2) |
| Centralised typed API client; ErrorBoundary everywhere (`ACCESSIBILITY_AUDIT.md`, `FINAL_ACCESSIBILITY_AND_UPGRADE_REPORT.md`) | 5 HTTP clients; 237 `any`; one generic `app/error.tsx`; documents reference routes and components that no longer exist |

**Recommendation:** move these reports to `docs/history/` with a banner stating they are superseded by this audit (a documentation-only change, to be done with approval).

---

## 13. Retain / improve / replace matrix

| Component | Decision | Rationale |
|---|---|---|
| FastAPI app, routing, health checks | **Retain** | Sound |
| SQLAlchemy/Alembic/Postgres | **Retain**; make Postgres mandatory; add pgvector | Sound; SQLite unsuitable for multi-tenant |
| Generic `Decision` domain model | **Replace** with VC domain model; migrate `Decision` → `Deal` | Structural blocker |
| Provenance tables (Document/Chunk/Claim/Graph/Recommendation/IntegrityEnvelope) | **Retain and extend** (tenant column, evidence grading, citations) | Core differentiator |
| Auth (JWT, roles, workspaces) | **Replace** with fund-scoped RBAC, httpOnly sessions, OIDC-ready, `PyJWT`/maintained library | Multiple critical/high flaws |
| `services/llm_provider.py`, `ai_providers/*`, `services/ai/*` | **Replace** with one LLM gateway (port retry logic) | Three stacks, no validation, key leakage |
| `reasoning_engine/*` | **Improve then subsume**: integrity policy and checkpoint semantics retained; engine replaced by the agent runtime | Concepts good, implementation thin |
| Synchronous execution / in-process SSE | **Replace** with a durable job runtime + Postgres-backed event log + authenticated SSE | Scalability blocker |
| Ingestion | **Improve**: keep PDF path; add formats, OCR, tables, object storage, retention | Basic but correct |
| Extraction | **Improve**: fix, remove page cap, validate schema, move to agent runtime | Good design |
| Escalation/confidence/calibration/similarity/memory services | **Replace** with the Evidence & Confidence framework (TARGET_ARCHITECTURE §8) | Heuristic/decorative |
| Connectors (`core/connectors/*`) | **Replace** with a connector framework; delete mocks from runtime (fixtures move to tests) | Simulated |
| Evaluation harness | **Improve**: keep traceability metric; replace datasets with real anonymised cases; wire to CI | Synthetic |
| Frontend stack and `components/ui/*` | **Retain** | Sound |
| `lib/api.ts`, providers, mock data | **Replace** with an OpenAPI-generated client + TanStack Query; delete fabricated data | Integrity risk |
| Deal workspace, dashboard, portfolio, memory, settings pages | **Replace** (rebuild against real endpoints) | Static mock-ups |
| Investment-case components | **Retain and re-mount** once endpoints exist | Good patterns |
| Archives, prototyping scripts, stale reports, logs | **Delete** (after tagging `pre-cleanup-archive`) | Noise and risk |

---

## Appendix A: reproducing this audit
```bash
SCRATCH=$(mktemp -d)
git archive HEAD | tar -x -C $SCRATCH
# Backend
python3 -m venv $SCRATCH/venv && $SCRATCH/venv/bin/pip install -r $SCRATCH/backend/requirements.txt
(cd $SCRATCH/backend && $SCRATCH/venv/bin/python -m pytest -q)
# Frontend
(cd $SCRATCH/frontend && npm ci && npx tsc --noEmit; npx eslint .; npm run build; npm audit)
# Dev-mode boot (expect hang/CPU spin at HEAD f9df260)
(cd $SCRATCH/backend && timeout 25 $SCRATCH/venv/bin/uvicorn main:app --port 8765 &) ; sleep 6; curl -m 4 localhost:8765/api/v1/health/liveness
# Production-mode walkthrough: see §2.6 for env vars and calls
```

---

## Appendix B: Phase 0 report (2026-12-01)

Phase 0 ("Stabilise & make honest") was implemented in commits `23d2bd6`…`fccde96` on top of safety tag `pre-phase-0` (`4fe8686`). No database schema or migration changed (`git diff pre-phase-0 HEAD -- backend/db/models.py backend/alembic/` is empty; head remains `b4b2d545a4e0`).

### Verification (independent, on a `git archive HEAD` export)

| Check | Before Phase 0 | After Phase 0 |
|---|---|---|
| Backend `pytest` | 41 passed | **71 passed** (41 existing + 30 regression tests) on a clean venv from the pinned lock |
| `tsc --noEmit` | 2 errors | **0 errors** |
| `eslint .` | "passes" (no rules loaded) | **0 errors, 0 warnings** with `core-web-vitals` + `typescript` rule sets |
| `next build` | passes only with type checking disabled | **passes with type checking** |
| `npm audit` | 21 (2 critical, 11 high) | **0** (frontend and root) |
| `pip-audit` | `python-jose`, `ecdsa` advisories; 28 unpinned deps | **no known vulnerabilities**; 48 pinned |
| Dev server (default settings) | never answered; ~99% CPU; ~900k log lines / 8 s | liveness **200 in 47 ms**, **0 CPU ticks** idle over 5 s, 8 log lines |
| Production-mode walkthrough (§2.6 + preserved features) | 7 of 14 audit calls defective | **37/37 checks pass**, 0 tracebacks |
| Browser e2e (Playwright, real API + production build) | spec targeted deleted routes | **2/2 pass** (register → deal → upload → extract → IC decision → sign-out; auth guard) |

### §2.6 walkthrough: before → after
| # | Call | Before | After |
|---|---|---|---|
| 1 | register with `role: Admin` | Admin granted | role ignored → Analyst |
| 3 | malformed bearer token | 500 | 401 |
| 4 | `/auth/refresh` | 404 | 200 (rotates tokens) |
| 5 | create deal with title | title replaced | title kept |
| 6–7 | new deal evidence / work queue | fabricated deck + "$10B TAM" item | empty |
| 9 | extract-claims | `'int' object has no attribute 'content'` | 200 with an LLM; 503 `LLM_NOT_CONFIGURED` without |
| 10 | investor review without key | canned "AcmeCorp" memo | 503 `LLM_NOT_CONFIGURED` |
| 11 | evaluate_adaptive | 500 NoneType | 503 without LLM; 409 if reasoning not configured; failed runs marked Failed |
| 13 | `/users` | listed all tenants' users | Admin only (403) |
| 14 | `/events/stream` unauthenticated | 200 | 401; JSON payloads; scoped to caller's deals |

### Remaining known issues (carried into Phase 1+)
See the Phase 0 summary in the pull request / session notes; the principal items are listed in `IMPLEMENTATION_ROADMAP.md` P1–P2 (tenancy via RLS, cookie sessions, LLM gateway, async job runtime).

### Phase 0 closure (2026-12-02)
Closes the gaps found when PR #1 was opened:

| Roadmap P0 item | Resolution |
|---|---|
| Criterion 1: idle CPU < 10% over 60 s | CI smoke now measures 60 s against a `CLK_TCK`-derived 10% limit (was 5 s). Local: liveness 1 ms; 8 ticks / 60 s (limit 600) |
| Criterion 3: no test/mock providers reachable from production entry points | `scripts/check_production_boundaries.py`, run as its own CI job. Static import-graph walk from `backend/main.py` plus frontend production sources. Reports 0 violations at head, 2 at the previous head, 13 at `4fe8686` |
| Config: single LLM mode flag | `AdaptiveReasoningController` no longer reads `MOCK_LLM_PROVIDER`; it uses `get_llm_provider()`. `APEX_LLM_MODE` must be `live` or `test` |
| Exit artefact: feature inventory diff | `docs/PHASE_0_FEATURE_INVENTORY.md` |
| Exit artefact: CI badge | `README.md` |
| Safety tags `pre-phase-0` / `pre-cleanup-archive` | Not on GitHub (the automated session cannot push tags; HTTP 403). The baseline is preserved as commit `4fe8686` on the branch, and its parent is `main`. See the inventory §6, including the squash-merge caveat |

Backend suite after closure: 89 passed (71 + 18).
