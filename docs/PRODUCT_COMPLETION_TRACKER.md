# Apex Capital OS: product completion tracker

This is the persistent tracker for the product-completion mandate (started 2026-12-07 on branch
`claude/loving-albattani-irozvd`, base `353d04a`). It records the verified state of every capability, what each
stage changed, and the exact test results. Statuses are verified against code and tests, not against earlier docs.

| Status | Meaning |
|---|---|
| **VERIFIED** | Implemented, reachable through the API (and UI where stated), exercised by a named test |
| **NOT_INTEGRATED** | Code exists and is tested, but no route or UI reaches it |
| **PARTIAL** | Real implementation that is incomplete |
| **MOCK** | Only works with mock or synthetic services (labelled as such) |
| **MISSING** | No implementation |
| **BLOCKED** | Needs an external account, licence, binary, paid service or explicit authorisation |

## Stage 0: audit baseline (2026-12-07, commit `353d04a`)

**Tests at baseline:**
- Backend full PostgreSQL suite: **1,296 passed**.
- Unit tier: **819 passed**.
- Frontend `tsc --noEmit`: exit 0. `eslint .`: exit 0.

**Architecture as found.** There are two stacks:
- **Legacy v1** (`/api/v1/decisions/*`): deals, `documents/chunks/claims`, an LLM reasoning engine.
- **v2** (`/api/v2/*`): `doc_*`, `ev_*`, `fin_*`, `diligence_*`, `ci_*`, `ic_*`. This stack is append-only, hash-checked, tenant-scoped and role-gated.

The v2 stack is the foundation to build on. v1 is kept for compatibility (the frontend still uses it for deals and the decision record).

### Capability matrix at baseline

| Area | Capability | Status | Evidence |
|---|---|---|---|
| Deals | Create deal | PARTIAL | `routes/decisions.py:40`. Title, description and status only |
| Deals | Edit, unarchive, structured profile (sector, business model, round, cheque, valuation, ownership) | MISSING | `DecisionUpdate` unused; `DecisionSubject.metadata_json` never written |
| Deals | Stage/status | PARTIAL | Free-text, no allowed list, no role check |
| Deals | Founders/team, analyst assignment, notes, tasks | MISSING | Team only from LLM extraction; `decision_assignments` unused |
| Deals | Activity timeline, decision history | PARTIAL | `domain_events`, sparsely written |
| Deals | Workspace isolation | PARTIAL, **defect** | `subject_id` from another workspace accepted (`decisions.py:76`) |
| Security | v1 role checks | MISSING | Viewers and Founders can mutate v1 deals |
| Documents | PDF/DOCX/PPTX/XLSX upload, page/sheet/cell provenance, hashes, failure status | VERIFIED | `docintel/`, `test_docintel_*` |
| Documents | CSV | PARTIAL | Rejected by `detect.py` |
| Documents | Images/OCR | BLOCKED | No OCR engine in the environment (no tesseract); text-free pages are reported, not guessed |
| Documents | Document-type classification | MISSING | Filename heuristic only |
| Documents | Duplicate detection across filenames | PARTIAL | Same-filename SHA only |
| Documents | Merged cells, formula error codes | MISSING | |
| Documents | Hidden sheets, formulas and cached values | VERIFIED | `xlsx_parser.py`, `test_finance_ingest_units.py` |
| Evidence | 7-class statements, anchors, verification, links, comments, append-only history, contradiction, coverage, information requests | VERIFIED (API) / NOT_INTEGRATED (UI) | `evidence/`, `test_evidence_store.py` |
| Evidence | Staleness | PARTIAL | Coverage period-age rule only |
| Finance | Spreadsheet fact ingestion (scale, currency, period, tax, scope) | VERIFIED (API) / PARTIAL (UI) | `finance/`; only an ingest button in the UI |
| Finance | Basic metrics (GM, CM, CAC, AOV, repeat, runway) | VERIFIED | `diligence/financials.py`, on LLM-extracted figures, not on `fin_facts` |
| Finance | Statement reconstruction, revenue quality, CM1/2/3, cohorts, LTV, payback (months), cash bridge, scenarios, sensitivity, break-even | MISSING | |
| Finance | Cap table, dilution, option pool, convertibles, liquidation preferences, waterfall, MOIC, IRR, XIRR, FX | MISSING | Post-money and round ownership only, inside IC text |
| Market | Competitor database, bottom-up TAM/SAM/SOM | MISSING | Only quotes from the data room |
| Consumer | Source discovery and availability statuses | VERIFIED (mock transport) | `consumer_intel/discovery`, `test_consumer_discovery.py` |
| Consumer | Policy-gated live collection | VERIFIED (guards) / BLOCKED (live) | Needs token, approval and terms verification |
| Consumer | Rule-based classification, sample-size warnings, 25-section consumer report | VERIFIED | `analysis.py`, `discovery/report.py` |
| Consumer | First-hand vs promotional categories, near-duplicate and repeated-wording analysis | NOT_INTEGRATED | File registry only (`evidence_categories.py`, `promo_signals.py`) |
| Consumer | Source-quality score | MISSING | |
| AI | LLM gateway: providers, structured output, repair, retries, timeouts, cost ledger | VERIFIED | `llm_gateway/`, `test_llm_gateway.py` |
| AI | Durable jobs: idempotency, cancellation, leases, recovery, audit | VERIFIED | `agent_runtime/`, `test_agent_runtime.py` |
| AI | Job progress | PARTIAL | No progress field on jobs |
| AI | Confidential-data guard before external providers | MISSING | No check anywhere |
| AI | Diligence specialists (financial, market, competition, founders, red team, memo), citation and number validation | VERIFIED (fake gateway) | `diligence/`, `test_diligence_workflow.py` |
| Reports | IC report, 15 sections, evidence-only mode, citations, versions, edit, regenerate, PDF/DOCX/MD export | VERIFIED | `reports/ic`, `test_ic_reports.py` |
| Reports | IC report LLM mode | **DEFECT** | Purpose `ic_report_section` is not in `llm_gateway.config.PURPOSES`; every live call raises |
| Reports | IC generation durability | PARTIAL | In-process thread pool, lost on restart |
| Reports | Approval/sign-off, structured risk register, top-5 questions, returns sections | MISSING | |
| Frontend | Login, register, deals list, onboarding, deal page (diligence runs, consumer panel, IC report panel, decision record) | VERIFIED (Playwright smoke) | `frontend/e2e/smoke.spec.ts` |
| Frontend | Per-deal workspace tabs; Evidence Explorer; Financial Analysis; Tasks; Research; Reports index; Model settings | MISSING | Single scroll page; Portfolio and Memory are placeholders |
| Frontend | Dead code | Present | `components/investment-case/*`, `workspace/DecisionWorkspace.tsx`, `services/investment-case.ts` call routes that do not exist |
| Legacy | Canned outputs still reachable | PARTIAL | Founder-home readiness formula; executive-summary placeholder; mock connectors (dev opt-in only) |

## Stage 1: plan (critical path)

Order is dependency-driven. Shared DB schema changes are made one migration at a time.

1. **Defect fixes.** IC LLM purpose, subject IDOR, v1 role checks.
2. **Deal workspace (v2).** Deal profile, team, notes, tasks/diligence requests, assignment, archive/unarchive, activity timeline. One additive migration.
3. **Deterministic financial engine.**
   - Returns engine: cap table, rounds, option pool, SAFEs and notes, liquidation preferences, waterfall, MOIC, IRR, XIRR with multiple-root detection, FX.
   - Unit economics: CM1/2/3, observed and projected LTV, payback months, cohorts.
   - Cash bridge, runway, scenarios, sensitivity and break-even.
   - Persisted calculations with full provenance.
4. **Document intelligence gaps.** CSV, merged cells, formula errors, document-type classification, cross-name duplicates.
5. **Market and competitive intelligence.** Competitor database, bottom-up market-sizing calculator with sourced/estimate labels.
6. **Consumer.** Integrate categories and near-duplicate analysis into the DB pipeline; source-quality score; insight questions with sample size and source mix.
7. **Thesis, red team, risk register, top-5 questions, IC report expansion, approval, confidential-data guard, durable IC generation.**
8. **Frontend.** Deal workspace with tabs and top-level navigation for every module.
9. **Synthetic company packs, end-to-end validation, demo, documentation.**

## Stage log

(Each stage appends: what was completed, files changed, tests and exact results, remaining gaps.)

Commits are local on `claude/loving-albattani-irozvd`. None is pushed.

### Stage 2: defects, deal workspace, financial engine, document intelligence

- **`708cb67`: audit defects fixed.**
  - The IC LLM purpose is registered.
  - A `subject_id` from another workspace is refused.
  - v1 deal mutations need a writer role.
  - Test: `test_stage2_fixes.py`.
- **`bf5e28d`: v2 deal workspace.**
  - Profile with history, team, people, notes, tasks and information requests, assignment, archive, activity.
  - Migration `n0a1b2c3d4e5`.
  - Tests: `test_deals_workspace.py`.
- **`35e2295`: deterministic financial engine.**
  - Unit economics, cohorts, cash, revenue quality, scenarios, cap table, waterfall, returns, exits, FX.
  - Stored provenance. Migration `o1b2c3d4e5f6`.
  - Tests: `test_fin_engine_reference.py`, `test_fin_engine_api.py`.
  - Full PostgreSQL suite on this commit: **1,346 passed**.
- **`417b2fc`: document intelligence.**
  - CSV, formula errors, merged cells and merged period headers, type classification, duplicates.
  - Migration `p2c3d4e5f6a7`.
  - Tests: `test_docintel_gaps.py`, `test_docintel_gaps_api.py`.

### Stage 3: market, competitive and consumer intelligence

- **`e9265fb`: market intelligence.**
  - Competitor register and bottom-up TAM/SAM/SOM.
  - Management claim tested against the bottom-up figure.
  - Migration `q3d4e5f6a7b8`. Tests: `test_market_intel.py`.
- **`0361c9a`: consumer intelligence.**
  - Evidence-quality score, near-identical clusters, diligence questions (ci-rules-3).
  - Tests: `test_ci_evidence_quality.py`.
- Combined run after stages 2–3: **1,386 passed**.

### Stage 4: risk register, red team, IC report, review, guards

- **`b1683f4`: risk register, red team, IC review, guards.**
  - Risk register with 11 adoptable rule suggestions.
  - Red-team challenges and top-five questions.
  - New IC subsections and risk gates on the recommendation.
  - Review and decision workflow (four eyes, override rationale).
  - Durable IC generation on the job queue.
  - Deal-data guard on live external models.
  - Migration `r4e5f6a7b8c9`. Tests: `test_risk_register_ic_review.py`.
  - Area run: **123 passed**.
- **`7ed3825`: top-questions fixes.**
  - Top questions now rank the red-team challenges.
  - Warnings are grouped per metric.
  - Risk-register IC tests: **10 passed**. IC, risk and market area: **28 passed**.

### Stage 5: frontend

- **`fe0da0f`: deal workspace UI.**
  - Tabbed deal workspace: Overview, Data room, Financials, Market, Risks, Diligence & IC report with review panel.
  - Tasks page.
  - RFC 7807 errors shown.
  - Dead investment-case code removed.
  - `tsc --noEmit` exit 0; `eslint` exit 0; `next build` exit 0.
- **Playwright (API as `apex_app`, auth on, test LLM mode):** **3 passed (5.1s)**.
  - `smoke.spec.ts` ×2.
  - `workspace.spec.ts`.

### Stage 6–7: synthetic validation, security, documentation

- **`d6c42bb`: synthetic demo.**
  - Seven synthetic sector packs and the offline platform demo.
  - Example reports in `docs/examples/ic_reports/`.
  - Tests: `test_sector_packs.py`, **7 passed**.
  - Demo: 8/8 IC reports complete, exported to MD, DOCX and PDF, review workflow decided.
- **Security audit and limitations:** `docs/PLATFORM_COMPLETION.md` §7–8. All 146 v2 operations require
  authentication.
- **Final full regression on `988ad41`:**
  - PostgreSQL tier, as the restricted `apex_app` role: **1,403 passed** (16m52s).
  - Unit tier, no database: **835 passed, 568 skipped** (the skipped tests need PostgreSQL).
  - Previous full run on `b1683f4`: 1,394 passed.
  - Baseline: 1,296 passed (PostgreSQL) and 819 passed (unit).

### Capability changes since baseline (summary)

The final matrix is in `docs/PLATFORM_COMPLETION.md` §2. Status changes:

| Capability | Was | Now |
|---|---|---|
| CSV, merged cells and formula errors | PARTIAL / MISSING | VERIFIED |
| Document-type classification and duplicates | PARTIAL / MISSING | VERIFIED |
| Deal profile, team, notes, tasks, activity | MISSING | VERIFIED (API) |
| Statement checks, CM1/2/3, cohorts, LTV, payback, cash bridge, scenarios, sensitivity, break-even, cap table, waterfall, MOIC/IRR/XIRR | MISSING | VERIFIED |
| Competitor database, bottom-up market sizing | MISSING | VERIFIED |
| Evidence-quality score, near-duplicate analysis | MISSING / NOT_INTEGRATED | VERIFIED |
| Risk register, top-five questions, returns sections, approval | MISSING | VERIFIED |
| IC LLM mode defect, workspace IDOR, v1 roles | DEFECT | Fixed |
| IC generation durability | PARTIAL | VERIFIED |
| Confidential-data guard | MISSING | VERIFIED |
| Workspace tabs, Tasks page | MISSING | VERIFIED |
| Dead frontend code | Present | Removed |
| Evidence Explorer, model editors, profile editor UI | MISSING | Still MISSING |
| OCR, live Apify, live LLM | BLOCKED | Still BLOCKED (authorisation) |
