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
