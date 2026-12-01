# Apex Capital OS: Implementation Roadmap

| | |
|---|---|
| **Approach** | Approach B: incremental architectural replacement using the strangler pattern. Approved in principle on 2026-12-01. |
| **Inputs** | `SYSTEM_AUDIT.md` (verified current state) · `TARGET_ARCHITECTURE.md` (target design) |
| **Governance** | Each phase starts only after explicit approval from the product owner. Each phase ends with a demo, an acceptance review against the criteria below, and an updated audit appendix. |

**Sizing assumption:** a core team of 2–3 senior engineers (backend-leaning), plus part-time design and part-time VC domain expert. Durations are *calendar estimates for planning*, not commitments; they will be re-estimated at the start of each phase.

---

## 1. Phase overview and dependencies

```mermaid
flowchart LR
  P0[P0 Stabilise & make honest] --> P1[P1 Platform foundation: domain, tenancy, auth, CI]
  P1 --> P2[P2 LLM gateway + durable workflow runtime]
  P1 --> P3[P3 Document intelligence + retrieval]
  P2 --> P4[P4 Evidence framework + core agents: vertical slice to draft memo]
  P3 --> P4
  P4 --> P5[P5 Fund mandates, fund fit, sector playbooks]
  P4 --> P6[P6 Deep diligence agents + deterministic engines]
  P5 --> P7[P7 Red team, integrity gate, IC workflow & memo export]
  P6 --> P7
  P2 --> P8[P8 External data connectors]
  P4 --> P8
  P7 --> P9[P9 Enterprise hardening & GA readiness]
  P8 --> P9
```

| Phase | Name | Depends on | Indicative duration | Size | Key outcome |
|---|---|---|---|---|---|
| **P0** | Stabilise & make honest | — | 1–2 weeks | S | Current app runs, tells the truth, and passes its own gates in CI |
| **P1** | Platform foundation | P0 | 4–5 weeks | L | VC domain model, multi-tenant RLS, secure auth/RBAC, typed frontend data layer |
| **P2** | LLM gateway + workflow runtime | P1 | 3–4 weeks | L | Durable, observable, budgeted agent execution with streamed progress |
| **P3** | Document intelligence + retrieval | P1 (parallel with P2) | 3–4 weeks | L | Multi-format parsing, OCR, tables, XLSX models, hybrid retrieval with anchors |
| **P4** | Evidence framework + core agents (vertical slice) | P2, P3 | 5–6 weeks | XL | Deck → extraction → founder/market/competitor/financial → **cited draft memo** |
| **P5** | Fund mandates, fund fit, sector playbooks | P4 | 3–4 weeks | L | Configurable mandates, playbook engine, 6 initial sector overlays |
| **P6** | Deep diligence + deterministic engines | P4 (parallel with P5) | 6–8 weeks | XL | Commercial, product/tech, legal/regulatory, data room, valuation & returns |
| **P7** | Red team, integrity gate, IC workflow | P5, P6 | 3–4 weeks | L | Challenge loop, blocking integrity gate, IC meetings and votes, DOCX/PDF export |
| **P8** | External data connectors | P2, P4 (incremental from P4 onward) | 6–8 weeks, staged | L | Web, CRM, registries, company DBs (BYO licence), compliant social signals |
| **P9** | Enterprise hardening & GA | P7, P8 | 4–6 weeks | L | SSO, audit export, retention, SOC 2 readiness, load/DR tests, calibration loop |

**Critical path:** P0 → P1 → P2/P3 → P4 → P6 → P7 → P9. That is about 7–9 months to general availability. A first end-to-end *cited draft memo* is available at the end of P4, about 3.5–4.5 months from start.

### 1.1 Definition of done (applies to every phase)
- Code reviewed, merged to the default branch through a PR, and CI green.
- Unit and integration tests for new behaviour. Coverage for new code ≥ 80% lines, with 100% of permission and tenancy branches covered.
- No new `except Exception: pass`, no `print()` logging, no `any` in new TypeScript, no unpinned dependency.
- No mock, demo or fabricated data reachable on any non-test code path. CI checks this via a static grep plus a runtime guard.
- Database changes via Alembic only, with upgrade **and** downgrade tested.
- Security review checklist completed for auth, data, upload and LLM-touching changes.
- Docs updated: the API reference (OpenAPI), the relevant section of `TARGET_ARCHITECTURE.md`, and a phase report appended to `SYSTEM_AUDIT.md` (verified commands and results).
- A **feature inventory diff** (before/after) shows that no functioning feature was removed without a documented replacement.

---

## 2. Phase details

### P0: Stabilise & make honest
**Objective.** Make the existing application boot, behave truthfully, and fail loudly. Fix verified critical defects. Establish CI. This phase does not build new capability.

**Scope**

| Area | Work | Audit ref |
|---|---|---|
| Runtime | Fix connector busy loop (`backend/main.py:92-126`). Mock connectors opt-in behind `ENABLE_DEMO_CONNECTORS=false` default, dev-only. | §2.5 |
| Integrity | Remove fabricated seeding from `POST /decisions` (`routes/decisions.py:74-145`). Typed request schema; accept `title`. | §2.6 #5-7 |
| Integrity | Remove canned-memo default. With no LLM configured, `/investor_review` returns `503 LLM_NOT_CONFIGURED`. `DeterministicTestProvider` only constructible under `APP_ENV=test`. Remove `"+12"`, `0.85`, "MOCK AI" and similar placeholders, or return explicit "not available". | §4.3 |
| Integrity | Frontend: remove `extendedDeals` fallbacks and the default deal `"1000"` (`lib/api.ts:88-175`). Render error and empty states truthfully. Label static pages (deal workspace, portfolio, memory, settings) "Preview – not connected" or hide them behind a flag. Delete nothing that functions. | §3.4, §4.3 |
| Correctness | Fix extraction call signature and unbound method (`routes/evidence.py:76`, `services/extraction_service.py:75`). Remove the 3-chunk cap (paginate instead). | §2.6 #9 |
| Correctness | `evaluate_adaptive` NoneType crash. Stuck "Running" runs marked failed on exception. `HumanDecisionRecord` revisions (allow versions). Escalation `RESOLVED` case mismatch. Founder-home key mismatch. | §4.2 |
| Security | Upload: safe temp files (`tempfile`), size limit, MIME sniff, typed rejection before any DB write. | S1 |
| Security | `/register`: ignore client-supplied role. | S2 |
| Security | LLM key in header, sanitised errors (no `str(e)` to clients). | S3 |
| Security | JWT secret from `settings`. Fail start-up on default secrets outside dev/test. | S4 |
| Security | Invalid token → 401. Mount refresh endpoint. Authenticate SSE and JSON-encode payloads. | S10, §3.2 |
| Security | Tests: isolate to test DB; refuse to run if `DATABASE_URL` is not a test URL. Seed scripts refuse non-dev DBs. | S8 |
| Frontend auth | Fix `/api/v1` paths and the single token key, so login works with `ENABLE_AUTH=true`. | §3.4 |
| Tooling | Remove `ignoreBuildErrors` and fix the 2 TypeScript errors. Real ESLint config (`next/core-web-vitals`, `jsx-a11y`). Pin Python deps (lockfile via `uv` or `pip-tools`). Upgrade to resolve critical/high npm and pip advisories (`python-jose` → `PyJWT`). | §2.3-2.4 |
| CI | GitHub Actions: backend tests, `tsc --noEmit`, ESLint, `next build`, `pip-audit`, `npm audit --audit-level=high`. | §3.6 |
| Config | Set `APP_ENV` in the Dockerfile and `APEX_LLM_MODE` explicitly in `render.yaml`; collapse overlapping mode flags into a single `LLM_MODE`. | §3.6 |
| Hygiene | Tag `pre-cleanup-archive`, then delete **verified-dead** code: `archive/`, `backend/archive/`, prototyping and patch scripts, broken repositories, unmounted broken routers, orphaned frontend modules, committed logs. Move stale root reports to `docs/history/` with a "superseded" banner. | §4.4 |

**Dependencies:** none.

**Acceptance criteria**
1. `uvicorn main:app` with default settings answers `/api/v1/health/liveness` in < 2 s, with CPU < 10% idle over 60 s.
2. The §2.6 production-mode walkthrough re-runs with these results:
   - register cannot set Admin
   - bad token → 401
   - refresh → 200
   - new deal has **zero** pre-seeded evidence, conflicts or work items, and keeps its submitted title
   - upload rejects `../` filenames and > limit sizes
   - extract-claims succeeds against a stubbed gateway in tests
   - `/investor_review` without a key → 503
   - SSE requires auth and emits valid JSON
3. `grep` CI guard: no `Mock`, `Deterministic`, `extended_deals`, `Mocked`, `placeholder delta` imports reachable from production entrypoints. A runtime guard raises if a test provider is constructed outside `APP_ENV=test`.
4. `tsc --noEmit` exit 0. `next build` with type checking enabled exit 0. ESLint with rules exit 0 (or a documented baseline).
5. 0 critical / 0 high findings in `npm audit` and `pip-audit`, or documented, accepted exceptions with expiry.
6. Login → create deal → upload → extract claims works in the browser with `ENABLE_AUTH=true`.
7. Feature inventory diff shows no functioning feature removed.

**Testing requirements**
- Regression test per fixed defect: path traversal, role escalation, 401 mapping, refresh, extraction signature, adaptive crash, human-decision revision, SSE JSON and auth.
- Startup smoke test in CI (boot server, hit liveness, assert latency).
- Playwright smoke test: login → create deal → upload → see claims, against real backend and stubbed LLM.
- Test-DB guard test.

**Risks**

| Risk | Mitigation |
|---|---|
| Deleting code later discovered to be needed | Git tag before deletion; delete only items proven unreachable (import graph + route map); inventory diff |
| Removing simulated content makes demos look emptier | Agreed product stance (P2): truthful empty states with clear "not connected" labels |
| Dependency upgrades break the build | Upgrade in isolated commits; CI catches regressions |

**Exit artefacts:** green CI badge, updated `SYSTEM_AUDIT.md` appendix with re-run results, feature inventory diff.

---

### P1: Platform foundation (domain, tenancy, auth, typed frontend data layer)
**Objective.** Introduce the VC domain model and enforce tenant isolation in the database. Replace authentication. Establish the frontend data layer the rest of the roadmap builds on.

**Scope**
- **Postgres mandatory** for all non-unit tests (testcontainers or service container in CI). Enable `pgvector`.
- **Schema (Alembic):**
  - `organizations`, `memberships`, `teams`, `funds`, `mandate_versions` (schema only; UI in P5)
  - `companies`, `people`, `company_people`, `deals`, `deal_access`, `rounds`
  - `data_room_folders`, `document_versions`, `audit_events`
- **Data migration:** back-fill from `workspaces` → `organizations`, `decisions` → `deals`, `decision_subjects` → `companies`. Compatibility views so v1 endpoints keep working.
- **RLS** on all tenant tables. App DB role without `BYPASSRLS`. Per-request `SET LOCAL app.org_id`. Deal-level ACL predicate.
- **Auth replacement:**
  - org provisioning and invitations
  - fixed RBAC roles (`TARGET_ARCHITECTURE.md` §4.4) in a single policy module
  - httpOnly cookie sessions with rotating refresh tokens and CSRF protection
  - PyJWT; logout and revocation; login rate limiting
  - audit events for auth and admin actions
- **API v2 skeleton:** `/api/v2/orgs/me`, `/funds`, `/companies`, `/deals` (CRUD + pipeline status), `/deals/{id}/documents` (upload to object storage, originals retained). OpenAPI published.
- **Object storage abstraction:** S3-compatible, with a local MinIO in dev. Presigned upload and download. Malware scanning hook (ClamAV container).
- **Frontend foundation:**
  - generated OpenAPI client; TanStack Query; Next.js middleware route guards
  - remove legacy `lib/api.ts`, deal providers and mock data
  - new **Pipeline** page (table + kanban) and **Deal shell** (overview, data room) against v2
  - org/team/user settings

**Dependencies:** P0.

**Acceptance criteria**
1. Automated **cross-tenant test suite**: for every tenant-scoped table and every v2 endpoint, a user in org A cannot read, list, update or delete org B data. This holds both through the API and through raw SQL under the app role (RLS). Tests are generated from table metadata, so new tables are covered automatically.
2. Restricted-deal ACL: users without a grant receive 404 on API and see zero rows under RLS. Break-glass access produces an audit event.
3. The RBAC permission matrix test covers every role × action pair in §4.4.
4. Migration upgrade and downgrade succeed on a snapshot of P0 data. v1 endpoints return identical results via compatibility views (contract tests).
5. Sessions: no tokens in `localStorage`; refresh rotation works; revoked sessions are rejected within 60 s; CSRF enforced on state-changing requests.
6. Uploads stored in object storage under an org prefix; originals downloadable by authorised users only; malware-positive files quarantined.
7. Pipeline and deal shell render only real data; e2e test passes for invite → login → create deal → upload.

**Testing requirements:** Postgres-backed integration tests; RLS tests via raw SQL; permission matrix tests; migration tests; API contract tests (schemathesis against OpenAPI); Playwright e2e; accessibility checks (axe) on new pages.

**Risks**

| Risk | Mitigation |
|---|---|
| RLS misconfiguration leaks data | Default-deny policies; metadata-driven tests; app role cannot bypass; security review |
| Migration from `Decision` breaks v1 consumers | Compatibility views + contract tests; v1 frozen |
| RLS adds query overhead | Index `org_id` first in composite indexes; benchmark the top 20 queries |

---

### P2: LLM gateway + durable workflow runtime
**Objective.** One secure, validated, budgeted way to call models, and a durable runtime to execute multi-step agent workflows with progress streaming and human gates.

**Scope**
- **`platform/llm` gateway** (`TARGET_ARCHITECTURE.md` §9):
  - Anthropic adapter (default), plus Google and OpenAI adapters
  - per-org model policy; tiered routing
  - native structured outputs with Pydantic validation and one repair round
  - tool-call framework with allowlists
  - prompt registry (files, hashing, versions)
  - price table and budget enforcement; `LlmCall` ledger; sanitised errors
  - `FakeGateway` test-only guard
- **Workflow runtime:**
  - `WorkflowRun` / `StepRun` / `RunEvent` tables
  - Postgres-backed job queue; worker process; idempotent steps; retries; timeouts; cancellation; resume after crash
  - per-org concurrency quotas
  - **human gate** step type with assignment and notification
  - authenticated SSE `/runs/{id}/events`
- **Port the existing reasoning flow** onto the runtime as a reference workflow, replacing synchronous in-request execution of `/evaluate`. v1 `/evaluate` becomes "enqueue + return run id".
- **Observability:** OpenTelemetry traces API → job → step → LLM call; Sentry; cost dashboard.
- **Frontend run monitor:** live step timeline, cost, errors, gate approvals.

**Dependencies:** P1 (tenancy context in jobs, org model policy).

**Acceptance criteria**
1. Killing a worker mid-run, then restarting, resumes the run from the last completed step with no duplicated side effects (test: chaos kill in CI).
2. A run that exceeds its budget pauses with `BUDGET_EXHAUSTED` **before** the call that would exceed it. Ledger totals reconcile with provider usage within 1%.
3. Invalid model output produces exactly one repair attempt, then a typed step failure visible in the UI. No unvalidated output is persisted.
4. API keys never appear in logs, errors, traces or responses (automated secret-scan of captured logs during tests).
5. HTTP requests never block on LLM calls: p95 API latency is unchanged with 20 concurrent runs.
6. SSE delivers ordered events per run across ≥ 2 API instances. Unauthorised users cannot subscribe.
7. Switching an org's default provider via policy requires no code change. A contract test suite passes for every adapter.

**Testing requirements:** gateway contract tests per provider (recorded fixtures plus a small live smoke behind a CI secret, on schedule); schema-repair tests; budget tests; runtime durability tests (kill and resume, duplicate delivery, timeout); SSE multi-instance test; load test of 50 concurrent synthetic runs.

**Risks**

| Risk | Mitigation |
|---|---|
| Provider API changes or outages | Adapter contract tests; circuit breakers; policy-permitted fallback |
| Postgres queue throughput limits | Benchmark at 10× target; ADR-3 upgrade path to Temporal |
| LLM cost overrun during development | Per-environment budgets; fast-tier defaults in dev |

---

### P3: Document intelligence and retrieval (parallel with P2)
**Objective.** Turn any data-room artefact into anchored segments and retrievable evidence candidates.

**Scope**
- **Parsers:**
  - PDF: retain PyMuPDF text; add layout and tables; OCR for image-only pages with confidence scores
  - PPTX: slides, notes, tables
  - DOCX: section tree, tables
  - XLSX/CSV: cells with values and formulas, named ranges; **financial model linter v1**
  - Images: OCR
- **Segments with stable anchors:** page/slide/sheet!range, plus bbox.
- **Document classification** (deck, model, contract, cap table, board pack, …) and request-list mapping.
- **Versioning and dedupe** by content hash. Re-processing pipeline.
- **Embeddings** (per org model policy) into pgvector; Postgres full-text; hybrid retrieval API with filters; source viewer endpoint (rendered page image + highlight coordinates).
- **Frontend:** data-room tree, document viewer with highlight, processing status.

**Dependencies:** P1 (storage, tenancy). Independent of P2 except the embedding calls, which go through the gateway (a stub until P2 lands).

**Acceptance criteria**
1. Corpus test set (≥ 50 real-world-style documents across all formats, including scanned PDFs, multi-sheet models and decks with charts): ≥ 98% of pages/slides/sheets produce segments; OCR used where no text layer exists; no silent drops (each failure produces an error record).
2. Table extraction: ≥ 90% cell accuracy on the labelled table set.
3. XLSX parser recovers formulas and values. The model linter flags planted hard-codes and broken references with ≥ 90% recall on the fixture set.
4. Every segment anchor round-trips: the viewer highlights the exact span or cell for 100% of sampled citations.
5. Hybrid retrieval: recall@10 ≥ 0.85 on the labelled query set. All results respect RLS (cross-tenant retrieval test).
6. A 200-document data room ingests in < 30 min with 4 ingest workers.

**Testing requirements:** parser unit tests with fixtures; golden-file tests for anchors; retrieval evaluation set; RLS tests on segments and embeddings; malicious-file tests (zip bombs, polyglots, macro documents); performance test.

**Risks**

| Risk | Mitigation |
|---|---|
| OCR/table quality on poor scans | Confidence scores feed evidence quality (§6.3); optional cloud OCR behind interface |
| Parser library licences (AGPL etc.) | Licence review before adoption; prefer permissive libraries |
| Large files and memory | Streaming parsers; per-file limits; isolated worker containers |

---

### P4: Evidence framework + core agents (vertical slice to cited draft memo)
**Objective.** Deliver the first genuine end-to-end diligence flow: **pitch deck (+ optional model) → evidence → founder, market, competitor and financial findings → cited draft IC memo**. This is held to institutional evidence standards.

**Scope**
- **Evidence & Confidence framework** (`TARGET_ARCHITECTURE.md` §6):
  - `Evidence`, `ClaimEvidence` tables; source tiers and independence groups
  - span and cell verification (ported from `services/extraction_service.py:120-131`)
  - entailment checker
  - deterministic confidence computation and bands; "Explain confidence" API
  - materiality rules (base playbook)
- **Agents** on the P2 runtime with P3 retrieval tools:
  - A0 Intake & Triage (without external lookups; manual company identity confirmation)
  - A1 Evidence Extraction
  - A2 Company & Founder (document-based; external sources added in P8)
  - A3 Market Sizing (with deterministic bottom-up calculator)
  - A4 Competitor Benchmarking (document + analyst-provided competitors)
  - A6 Financial Analysis (metric engine v1; deck vs model reconciliation)
  - A13 Consistency Checker v1
  - A15 Question Generator
  - A14 Memo Writer v1 with **blocking memo linter** (§6.9)
- **Workflows:** *Screening* and *Core diligence* using a **base playbook**.
- **Analyst review UX:**
  - workstream tabs: findings ⟷ evidence panel
  - accept/reject/edit with rationale
  - human gate before the memo
  - memo editor with citation hovers and linter panel
- **Evaluation harness v1:**
  - replaces the synthetic datasets with ≥ 10 real anonymised deals from design partners (or, if not yet available, carefully constructed realistic data rooms clearly labelled as synthetic) plus adversarial fixtures
  - CI eval gate for prompt and agent changes

**Dependencies:** P2, P3.

**Acceptance criteria**
1. **Citation validity = 100%:** every citation in every generated memo resolves to evidence in the same deal and highlights the correct span or cell. The linter blocks otherwise.
2. **No unsupported factual sentences:** the linter reports 0 untagged factual sentences in finalised memos. Human review of a 20-memo sample finds ≤ 2% sentences with incorrect support.
3. **Extraction quality:** on the labelled set, critical-field precision ≥ 0.95 and recall ≥ 0.85 (revenue, ARR, growth, burn, runway, raise amount, valuation ask, customer counts).
4. **Numbers come from engines:** every metric in the memo traces to a `MetricObservation`/`ModelRun`. The test suite checks that the memo numbers equal the engine outputs.
5. **Consistency checker** detects ≥ 90% of planted contradictions (deck vs model vs bank export) in adversarial fixtures, with ≤ 10% false-positive rate on clean fixtures.
6. **Confidence is deterministic and explainable:** identical inputs give an identical score. The explain panel lists all factors. LLM self-confidence is not used.
7. **Performance:** screening run on a 20-page deck < 10 min, < $X cost (budget set at phase start).
8. **Analyst review:** overrides persist with actor and rationale; originals are retained; the audit trail shows the full history.

**Testing requirements:** agent unit tests with fake gateway; agent eval suites (per agent); end-to-end workflow tests; memo linter tests (positive/negative); engine unit and property tests; usability test with ≥ 3 VC analysts (task completion, time-to-first-finding).

**Risks**

| Risk | Mitigation |
|---|---|
| Hallucinated or weakly supported findings | Evidence-required schemas, span verification, entailment check, linter, human gate |
| Lack of real labelled deals | Design-partner data agreements started in P1; anonymisation tooling; clearly labelled synthetic fallback |
| Analyst distrust or adoption | Transparency (explain confidence, source viewer), review UX research |
| Cost per run too high | Tiered models, retrieval rather than full-context prompting, prompt caching, budgets |

---

### P5: Fund mandates, fund fit and sector playbooks (parallel with P6)
**Objective.** Make the platform configurable per fund and specialised per sector without code changes.

**Scope**
- **Mandate editor** (versioned, effective-dated) with schema validation, hard constraints and scoring rubric. Import/export YAML.
- **A11 Fund Fit agent:** hard-constraint results, rubric scoring with cited rationale, portfolio impact (manual portfolio entry until a CRM connector exists), fund-returner threshold via the returns engine (basic version here, full in P6).
- **Playbook engine:** base + overlays + fund overrides + deal additions. Deterministic merge. Validation. Per-org copy-on-write editing. Playbook-driven required evidence, metrics, red-flag rules, prompt addenda, memo sections and DAG modifications.
- **Initial overlays:** B2B SaaS, Fintech, Healthcare/Healthtech, AI/AI-native, Climate, Consumer/D2C (`TARGET_ARCHITECTURE.md` §8.3). Benchmarks stored as dated, sourced data.
- **Request-list generation** per playbook; coverage scoring per workstream.

**Dependencies:** P4.

**Acceptance criteria**
1. Two different mandates applied to the same deal produce different, correctly reasoned fund-fit outcomes. Hard constraints are 100% deterministic and unit-tested.
2. Changing a mandate creates a new version. Past deals keep their original mandate version unless re-scored explicitly.
3. Multi-overlay deals (e.g. AI + Healthcare) merge correctly: union of workstreams, maximum materiality. Golden tests for merge outcomes.
4. Each overlay has: ≥ 10 required-evidence items, ≥ 6 metric definitions with unit tests, ≥ 5 red-flag rules, and a sector-specific regulatory checklist reviewed by a domain expert.
5. A new sector overlay can be added by configuration only, demonstrated by adding a "Marketplace" overlay with no code change.
6. Coverage score and readiness reflect playbook requirements. Missing critical evidence produces RequestItems automatically.

**Testing requirements:** schema validation tests; merge golden tests; metric-definition unit tests; fund-fit eval cases; domain-expert review sign-off per overlay.

**Risks**

| Risk | Mitigation |
|---|---|
| Playbooks encode wrong or stale domain knowledge | Expert review; versioning; benchmark provenance and dates; per-org overrides |
| Configuration complexity overwhelms users | Sensible defaults; guided editor; templates |

---

### P6: Deep diligence agents and deterministic engines (parallel with P5)
**Objective.** Complete the diligence surface with commercial, product/tech, legal/regulatory and data-room depth, plus valuation and returns maths that a CFO or LP would accept.

**Scope**
- **Agents:**
  - A5 Commercial (cohorts, concentration, pipeline, reference-call transcript synthesis)
  - A7 Product & Technology (architecture/security questionnaire analysis, AI dependence, IP/data rights)
  - A8 Legal & Regulatory (corporate structure, cap-table anomalies, material contract clause extraction, licence checklists per overlay; **frontier tier + mandatory human review**)
  - A9 Data Room Analyst (completeness, staleness, version conflicts)
  - A10 Valuation & Returns (narrative over engines)
- **Engines:**
  - cohort / retention engine
  - cap table and dilution (SAFE/note conversion, option-pool shuffle)
  - valuation (VC method, comps ranges, scenario-weighted)
  - **returns waterfall** (liquidation preferences, participation, caps; MOIC/IRR by scenario; fund-returner)
- **Model workspace UI:** editable assumptions with citations and judgement tags, scenario comparison, sensitivity tables.
- **Reference-call support:** upload transcript or notes, structured synthesis, as T3 evidence.

**Dependencies:** P4 (P5 for playbook-driven checklists; can start with base playbook).

**Acceptance criteria**
1. Engines match **independently prepared worked examples** (≥ 30 cases, including multi-class preferences, participating preferred with caps, SAFEs with caps/discounts, pool shuffles) to the cent. Property tests: proceeds sum to exit value; ownership sums to 100%.
2. A10 cannot output any number not produced by an engine (schema + test). Assumptions without citations must carry a Judgement tag.
3. A8 Legal flags ≥ 90% of planted clauses (change-of-control, exclusivity, IP assignment gaps, unusual preferences) in fixture contracts. Every legal finding is marked "requires counsel review" until a human accepts it.
4. A9 Data Room detects 100% of missing *critical* request-list items and ≥ 90% of stale or superseded versions in fixtures.
5. A5 Commercial reproduces cohort and concentration metrics exactly from fixture exports.
6. A full-diligence run on a 200-document fixture data room completes in < 2 h within the configured budget.

**Testing requirements:** engine unit, property and worked-example tests (reviewed by a finance professional); agent eval suites; legal fixtures reviewed by counsel; end-to-end full-diligence workflow test; performance and budget test.

**Risks**

| Risk | Mitigation |
|---|---|
| Legal/regulatory output mistaken for legal advice | Mandatory "requires counsel review" state; disclaimers; human acceptance |
| Valuation disputes over method | Multiple methods shown with assumptions; human-editable; versioned ModelRuns |
| Scope creep across many agents | Ship agents behind flags in priority order: A10 → A5 → A9 → A8 → A7 |

---

### P7: Red team, integrity gate and IC workflow
**Objective.** Close the loop from findings to a defensible IC decision.

**Scope**
- **A12 Red Team:** bear case, falsification tests per thesis pillar, pre-mortem, targeted challenges of weak or single-source critical claims (evolving today's `TargetedChallengeEngine`); deal-team responses tracked.
- **Integrity Gate** (deterministic, generalised from `reasoning_engine/integrity_policy.py`): BLOCKED / REQUIRES_REVIEW / INCOMPLETE / CONDITIONAL / CLEAR, with partner override, rationale and audit.
- **IC workflow:** meeting scheduling and agenda; memo versions locked for IC; votes (approve / decline / approve-with-conditions); quorum and voting rules from the mandate; conditions tracking; final `ICDecision` record.
- **Memo export:** DOCX and PDF with citation footnotes / appendix of sources; firm templates; version diff; watermarking for restricted deals.
- **Notifications:** gates, votes, assignments (email; Slack optional later).

**Dependencies:** P5, P6.

**Acceptance criteria**
1. Red team surfaces ≥ 80% of the planted "thesis-breaking" weaknesses in adversarial fixtures. Every red-team point cites evidence or is explicitly tagged as a hypothesis.
2. A deal with an unresolved critical contradiction **cannot** be scheduled for IC without a partner override. The override requires a rationale and is visible in the memo and audit log.
3. Vote rules from the mandate are enforced (quorum, veto). Decisions are immutable after close; amendments create new records.
4. Exported DOCX/PDF renders all citations with resolvable source references. Export events are audited. Restricted deals are watermarked.
5. Memo version diff shows changes between IC drafts at section and sentence level.

**Testing requirements:** red-team eval suite; gate rule tests (truth table); IC workflow e2e tests; export rendering tests (golden documents); permission tests for votes and overrides.

**Risks**

| Risk | Mitigation |
|---|---|
| Red-team noise reduces trust | Materiality filtering; ranking; reviewer feedback loop |
| Firm-specific IC processes vary | Configurable rules within mandate; template system |

---

### P8: External data connectors (staged; can begin after P4)
**Objective.** Enrich diligence with external evidence under the connector framework, respecting licences, costs and personal-data law. Order follows the product owner's priorities.

**Stages and scope**

| Stage | Connectors | Notes |
|---|---|---|
| 8a | **Web search & fetch** (LLM-provider search tool and/or Brave/Tavily/Exa), robots-aware fetch | Results become T4 evidence with URL and snapshot; outbound fetch only via connector service |
| 8b | **CRM**: Affinity, HubSpot (then Salesforce, Attio, DealCloud) | Pull deals, notes, relationships; optional write-back of status and memo links; per-org config |
| 8c | **Public registries**: SEC EDGAR, UK Companies House, GLEIF, sanctions lists; India MCA via licensed aggregator (BYO) | Statutory filings as T1; officer/PSC data feeds founder verification (A2) |
| 8d | **Company databases** (BYO licence): Crunchbase, PitchBook, Dealroom, Tracxn, CB Insights; signals (Harmonic/Specter) | Credentials per org; licence-class tagging; no cross-org sharing |
| 8e | **Social & developer signals** (compliant only): GitHub, X API, Reddit (commercial agreement), YouTube, app-store data; LinkedIn **only** via consented OAuth or licensed vendors; **no scraping** | Personal-data minimisation and retention; legitimate-interest assessment template |

**Dependencies:** P2 (workers, gateway tools), P4 (evidence framework, A0/A2/A4 consumers).

**Acceptance criteria (per connector)**
1. Contract tests against recorded fixtures, plus a scheduled live smoke test (where a test account exists). Rate limits honoured under load (no 429 storms; backoff verified).
2. Every external record is stored with provider, licence class, retrieval time and URL, and is visible in the evidence panel. Licence-restricted data never appears in another org (cross-tenant test).
3. Budgets and quotas per org enforced; cost visible per deal.
4. Connector absent or misconfigured → explicit "not connected" state. **No simulated data** (CI guard from P0 extended).
5. Legal review completed and recorded for each provider's terms (storage, display, derived works, AI use). The personal-data impact assessment template is completed for people-data sources.
6. Measurable value: on the eval set, founder verification (A2) and competitor recall (A4) improve against document-only baselines (target set at stage start).

**Testing requirements:** connector contract tests; rate-limit and backoff tests; licence-isolation tests; DPIA checklist; eval comparison with and without connectors.

**Risks**

| Risk | Mitigation |
|---|---|
| Licence violation (storage, redistribution, AI use) | BYO licence model; legal review gate per connector; retention per licence class |
| Provider pricing or API changes, or terminations (e.g. search API retirements) | Adapter abstraction; multiple providers per category; contract monitoring |
| Personal-data compliance (GDPR/DPDP) for founder data | Minimisation, purpose limitation, retention schedules, DSR tooling, no scraping |
| Cost escalation | Per-org budgets; caching of public records; on-demand rather than bulk sync |

---

### P9: Enterprise hardening and GA readiness
**Objective.** Meet institutional security, compliance and reliability expectations.

**Scope**
- SSO (OIDC + SAML), SCIM provisioning, MFA enforcement policies.
- Audit log export and SIEM integration; hash-chain verification tool.
- Data retention and deletion workflows (per org, per deal status); legal hold.
- Per-org KMS keys (enterprise); optional dedicated database tier; region pinning.
- SOC 2 Type II readiness: policies, evidence collection, access reviews, vendor management (including LLM and data providers).
- Penetration test by a third party; remediation.
- Load, soak and DR tests (backup restore, region failover runbook).
- **Calibration loop:** outcome tracking post-investment; reliability diagrams; per-org recalibration of tier priors and thresholds (`TARGET_ARCHITECTURE.md` §6.8).
- Admin analytics: usage, cost, reviewer acceptance rates, eval trend dashboards.

**Dependencies:** P7, P8.

**Acceptance criteria**
1. Third-party penetration test: 0 open critical/high findings at GA.
2. Restore from backup into a clean environment within RTO 4 h with data loss within RPO 1 h (exercised, documented).
3. Load test at 2× target scale (§1.2 of the architecture document) meets latency SLOs with no cross-tenant errors.
4. SSO, SCIM and MFA policies verified with at least two identity providers (e.g. Okta, Entra ID).
5. Deletion workflow removes deal data across database, object storage, embeddings and caches, verified by automated audit. Legal hold prevents deletion.
6. SOC 2 readiness assessment completed with no unremediated control gaps.

**Testing requirements:** pen-test; DR exercise; load/soak tests; SSO integration tests; deletion verification tests; control evidence review.

**Risks**

| Risk | Mitigation |
|---|---|
| Compliance timeline longer than engineering timeline | Start policy work in P1; continuous evidence collection |
| Enterprise customers require single-tenant deployment | Dedicated-DB tier designed from P1 (ADR-2) |

---

## 3. Programme-level risk register

Likelihood (L) and impact (I) are rated High / Medium / Low.

| ID | Risk | L | I | Phase(s) | Mitigation | Owner |
|---|---|---|---|---|---|---|
| R1 | **Fabricated or hallucinated content reaches an IC memo** | M | **H** | P4–P7 | Evidence-required schemas, span verification, entailment, memo linter (blocking), human gates, eval gates, P0 no-mock guard | Eng lead + product |
| R2 | **Cross-tenant data leak** | L | **H** | P1+ | RLS default-deny, metadata-driven cross-tenant tests in CI, no cross-org retrieval/caching, pen-test | Eng lead / security |
| R3 | Confidential deal data exposed via LLM provider | L | H | P2+ | Zero-retention terms, region policy, redaction option, provider DPAs, vendor reviews | Security / legal |
| R4 | Prompt injection via documents or web content leads to wrong conclusions or exfiltration | M | H | P2–P8 | Untrusted-content wrapping, tool allowlists, no free-form outbound fetch, injection fixtures in evals | Eng lead |
| R5 | Data-provider licence breach (storage, redistribution, AI use) | M | H | P8 | BYO licence, licence-class tagging, legal review per connector, retention per licence | Legal |
| R6 | Personal-data non-compliance (GDPR/UK GDPR/DPDP) for founder data | M | H | P1, P8, P9 | Minimisation, purpose limitation, retention, DSR tooling, LIA/DPIA templates, no scraping | Legal / product |
| R7 | LLM cost per run uneconomic | M | M | P2–P6 | Tiered routing, retrieval not stuffing, prompt caching, budgets, cost dashboards | Eng lead |
| R8 | Lack of real labelled deal data for evaluation | H | M | P4+ | Design-partner agreements from P1, anonymisation pipeline, adversarial synthetic sets clearly labelled | Product |
| R9 | Analyst/partner trust and adoption | M | H | P4–P7 | Explainable confidence, source viewer, review UX research, override as first-class | Product / design |
| R10 | Domain errors in playbooks or engines (finance, legal, regulatory) | M | H | P5–P6 | Expert review sign-offs, worked-example tests, versioning, per-org overrides | Domain expert |
| R11 | Scope creep across 15 agents and 6+ sectors | H | M | P4–P8 | Strict phase gates; vertical slices; agents behind flags; priority order fixed per phase | Product |
| R12 | Model and provider churn (deprecations, pricing, API changes) | H | M | P2+ | Gateway abstraction, IDs in config, adapter contract tests, multi-provider readiness | Eng lead |
| R13 | Postgres-backed queue insufficient at scale | L | M | P2, P9 | Benchmark at 10×; ADR-3 Temporal migration path | Eng lead |
| R14 | Strangler migration leaves two systems indefinitely | M | M | P1–P7 | v1 usage telemetry; explicit retirement criteria per endpoint; deadline at P7 | Eng lead |
| R15 | Small team: key-person and capacity risk | M | H | All | Documentation-first (ADRs), pairing, CI-enforced standards, realistic sequencing | Founders |
| R16 | Legal/regulatory output construed as advice | M | M | P6–P7 | "Requires counsel review" states, disclaimers, human acceptance required | Legal / product |
| R17 | Regressions from removing simulated/dead code | L | M | P0 | Tag before delete, import-graph proof, feature inventory diff | Eng lead |

---

## 4. Milestones

| Milestone | End of | Demonstrable outcome |
|---|---|---|
| **M0: Honest baseline** | P0 | The app boots, logs in with auth enabled, uploads and extracts real claims; CI green; no fabricated content |
| **M1: Secure multi-tenant platform** | P1 | Two funds on one deployment, provably isolated; pipeline and data room on real data |
| **M2: Agent runtime live** | P2 + P3 | Durable, budgeted, observable runs over parsed, retrievable data rooms |
| **M3: First cited IC draft** | P4 | Deck (+ model) → cited draft memo with explainable confidence, reviewed by analysts |
| **M4: Configurable, specialised diligence** | P5 + P6 | Fund mandates, six sector playbooks, full diligence surface with valuation and returns |
| **M5: IC-ready** | P7 | Red team, integrity gate, IC voting and exported memos |
| **M6: Connected** | P8 | Web, CRM, registries, licensed databases and compliant social signals |
| **M7: General availability** | P9 | Enterprise security, compliance readiness, calibration loop |

---

## 5. Recommended first phase

**P0: Stabilise & make honest** (≈ 1–2 weeks).
- It is the precondition for everything else: today the development server cannot serve requests, staging returns canned analysis, and several critical security defects exist (`SYSTEM_AUDIT.md` §2, §8).
- It removes no functioning features. It removes *fabricated* behaviour, which the product principles (P2) prohibit.
- It establishes CI, so every later phase is measured against acceptance criteria automatically.

**P0 will not begin until the product owner explicitly approves it.**
