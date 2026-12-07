# Apex Capital OS: platform completion report

Branch `claude/loving-albattani-irozvd`. Baseline `353d04a` (audited in `docs/PRODUCT_COMPLETION_TRACKER.md`,
Stage 0). Everything below is verified against the code and the tests at the commit named in §6. Commits after
`353d04a` are **local only**: none has been pushed, merged or deployed.

## 1. Architecture

```
frontend (Next.js 16, React 19)            backend (FastAPI, SQLAlchemy 2, PostgreSQL 16)
  /dashboard  briefing                       /api/v1  legacy decisions, claims, reasoning (kept for compatibility)
  /dashboard/deals/[id]  tabbed workspace    /api/v2  RFC 7807 errors, workspace-scoped, role-gated:
    Overview · Data room · Financials ·        deals (workspace) ─ documents (docintel) ─ evidence store
    Market · Risks · Diligence & IC report     financial ingestion ─ financial engine ─ market intelligence
  /dashboard/tasks  cross-deal inbox           consumer intelligence + discovery ─ diligence workflow
                                               risk register ─ IC reports + review ─ agent jobs
                                            agent runtime: durable job queue (leases, idempotency, cancel,
                                              recovery) → agents → tools scoped to the job's deal
                                            llm_gateway: providers, structured output, repair, cost ledger,
                                              deal-data guard (live external calls refused unless authorised)
```

Design rules that hold across modules:

- **Evidence before conclusions.** Every report item carries one of seven classifications:
  - verified fact;
  - management claim;
  - third-party claim;
  - analyst calculation;
  - analyst interpretation;
  - hypothesis;
  - unavailable information.

  Each item also carries a citation that resolves to a source, cell, page or calculation.
- **Deterministic calculations.** `finance/engine` uses Decimal arithmetic. Each calculation is stored with:
  - its formula;
  - its inputs and their sources;
  - its assumptions;
  - its status (`valid`, `warning` or `unavailable`);
  - an engine version.

  The engine never fills a missing input. It reports which input is missing.
- **Append-only history.** Evidence, calculations, profile history, activity, IC reviews and document versions are
  protected by a database trigger and `REVOKE UPDATE, DELETE`. Mutable registers (risks, tasks, competitors) cannot
  be deleted by the runtime role.
- **Human control.** Risks are suggested, never auto-adopted. The IC decision is recorded by a Partner or Admin who
  is not the submitter. A decision that differs from the rules-based recommendation needs a written rationale of at
  least 50 characters.
- **Local-first.** No external call is needed for any feature verified here. Live model providers and live Apify
  collection stay off unless separately authorised (§7).

## 2. Feature inventory and capability matrix

Status key: **VERIFIED** means implemented, reachable through the API (and the UI where stated), and exercised by a
named test. The other keys are as defined in the tracker.

| Area | Capability | Status | Where / test |
|---|---|---|---|
| Deals | v2 deal workspace: structured profile with history, round terms, stage, archive and unarchive, team, people (founders), notes, tasks and information requests, assignment, activity timeline | VERIFIED (API); UI: tasks inbox, overview | `deals/`, `routes/v2_deals.py` (21 operations), `test_deals_workspace.py` |
| Deals | Audit defects fixed: IC LLM purpose, cross-workspace subject reuse, v1 role checks | VERIFIED | commit `708cb67`, `test_stage2_fixes.py` |
| Documents | PDF/DOCX/PPTX/XLSX/CSV with page, sheet and cell provenance; formula error codes; merged cells and merged period headers; document-type classification; cross-filename duplicate detection | VERIFIED (API + Data room tab) | `docintel/`, `test_docintel_gaps.py` |
| Documents | Images and OCR | BLOCKED | No OCR engine. Text-free pages are reported, not guessed |
| Evidence | Seven-class statements, anchors, verification, contradictions, coverage, information requests | VERIFIED (API) | `evidence/`, `test_evidence_store.py` |
| Finance | Fact ingestion: scale, currency, period, tax and scope normalisation | VERIFIED (API + Financials tab) | `finance/ingest*.py` |
| Finance | Engine: statement checks over ingested facts; gross-to-net bridge; concentration; seasonality; growth; CM1/CM2/CM3 by business model; CAC, AOV, repeat; cohort LTV and retention; payback; cash bridge; burn and runway; FCF; working capital; inventory ageing; scenarios; sensitivity; break-even | VERIFIED (API + Financials tab) | `finance/engine/`, `test_fin_engine_reference.py`, `test_fin_engine_api.py` |
| Finance | Returns: cap table, priced round, option pool top-up, SAFEs and notes, liquidation preferences (participating and non-participating), waterfall, dilution, MOIC, IRR, XIRR with multiple-root detection, probability-weighted exits, FX | VERIFIED (API) | `captable.py`, `waterfall.py`, `returns.py`, `exits.py` |
| Market | Competitor register (manual, bulk import, basis-labelled); bottom-up TAM/SAM/SOM from sourced segments; management claim tested against the bottom-up figure | VERIFIED (API + Market tab) | `market/`, `finance/engine/market.py`, `test_market_intel.py` |
| Consumer | Source discovery with availability statuses; policy-gated collection; rule-based classification; sample-size warnings; 25-section consumer report | VERIFIED (mock transport) / BLOCKED (live) | `consumer_intel/` |
| Consumer | Evidence-quality score, near-identical text clusters, diligence questions with sample size and source mix | VERIFIED | `consumer_intel/evidence_quality.py`, `analysis.py` (ci-rules-3), `test_ci_evidence_quality.py` |
| Risk | Risk register: analyst risks and adoptable rule suggestions. Status needs a reason to close or accept, and a mitigation to move to "mitigating". Optimistic locking | VERIFIED (API + Risks tab + E2E) | `deals/risks.py`, `test_risk_register_ic_review.py` |
| Risk | 11 suggestion rules: short runway, negative CM3, concentration, unreconciled cash, gross-to-net gap, financial conflicts, material ingestion issues, unsupported or unsized market, no competition view, consumer health complaints, consumer switching | VERIFIED | same |
| AI | Diligence workflow: 10 stages (intake → memo) with citation and number validation | VERIFIED (rule-based stand-in model) | `diligence/`, `test_diligence_workflow.py` |
| AI | Red-team challenges (8 deterministic rules, classified as hypotheses, each citing its trigger) and top-five questions (risks, challenges, information requests, warnings grouped per metric) | VERIFIED | `reports/ic/challenge.py` |
| Reports | IC report: 15 sections plus market-claims, consumer-questions, valuation/returns and top-questions subsections; evidence-only and model modes; versions, edit, regenerate; MD/DOCX/PDF export | VERIFIED (API + UI + E2E) | `reports/ic/`, `test_ic_reports.py` |
| Reports | Recommendation gates: an open critical risk without mitigation gives "Further diligence required"; an open high risk turns "Invest" into "Invest subject to conditions" | VERIFIED | `compose.py`, `test_risk_register_ic_review.py` |
| Reports | Review workflow: draft → submitted → changes requested / approved / rejected → decided. Four eyes, Partner or Admin approver, rationale and conditions rules, override rationale, append-only trail | VERIFIED (API + UI + E2E) | `reports/ic/review.py` |
| Reports | Durable IC generation on the job queue (survives restart; on failure, marks the report failed) | VERIFIED | `agent_runtime/agents/ic_report.py` |
| Security | Deal-data guard: a live external model call with deal data is refused unless `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED=true` | VERIFIED | `llm_gateway/gateway.py`, `routes/v2_ic_reports.py` |
| Frontend | Tabbed deal workspace, Tasks page, RFC 7807 error display; dead investment-case code removed | VERIFIED (tsc, eslint, build, Playwright) | `frontend/components/workspace/`, `e2e/workspace.spec.ts` |
| Frontend | Editors for the deal profile, team and notes; Evidence Explorer; cap-table and exit model editors | MISSING | API exists; no UI yet (§8) |
| Frontend | Portfolio and Memory pages | Placeholder | unchanged from baseline |

## 3. Database and migrations

Thirty Alembic revisions in total; five were added in this work. All are classified **additive**. Each downgrade
refuses to run when data exists. Each new table has its grants pinned in `tests/support/expected_grants.py`, and the
migration harness checks that the models and the migrations have not drifted apart.

| Revision | Tables | Protection |
|---|---|---|
| `n0a1b2c3d4e5` deal workspace | `deal_profiles`, `deal_team_members`, `deal_people`, `deal_notes`, `deal_tasks`, `deal_activity` | profile history and activity are append-only; the others cannot be deleted |
| `o1b2c3d4e5f6` financial engine | `fin_models`, `fin_calc_runs`, `fin_calculations` | runs and calculations are append-only; models are versioned |
| `p2c3d4e5f6a7` document classifications | `doc_classifications` | append-only |
| `q3d4e5f6a7b8` market intelligence | `market_competitors` | no delete or truncate |
| `r4e5f6a7b8c9` risk register and IC reviews | `deal_risks`, `ic_report_reviews` | risks: no delete or truncate; reviews: append-only |

## 4. Agent inventory

| Agent (job name) | What it does | Tools |
|---|---|---|
| `document_ingestion` | Parses an uploaded version and records pages, sheets, cells and issues | docintel |
| `evidence_extraction` | Turns parsed documents into classified, anchored evidence statements | evidence store |
| `diligence_workflow` | Ten stages: intake, business model, market, competition, commercial, financial, founders, risks, red team, memo. Numbers and citations are validated deterministically; a recommendation is capped by gates | gateway (purpose-scoped), evidence pack |
| `ic_report_generation` | Generates or regenerates an IC report or a single section | `generate_ic_report`, scoped to the job's deal |

Every agent runs on the durable job queue in `agent_runtime/`:

- idempotency keys;
- leases and recovery;
- cancellation;
- an audit trail.

Tools refuse any deal other than the job's own. Model calls go through `llm_gateway`. In test mode the provider is
deterministic, and live mode needs both a configured key and the deal-data authorisation.

## 5. Synthetic validation

### 5.1 Example IC reports

`backend/tests/support/platform_demo.py` runs seven fictional sector packs and the Brightleaf data room through
the whole platform, offline. The outputs and a results table are in `docs/examples/ic_reports/`; see its README.

Results:

- All eight IC reports completed.
- Each report runs to 11,600–17,400 words: 22–23 PDF pages for the sector packs and 18 for Brightleaf.
- Runway was computed where the data allows it: 5.2–38.2 months.
- Management's TAM claim was flagged as unsupported in six of the seven packs, at 2.9x–7.1x the bottom-up figure.
  The subscription pack's claim was 1.11x, within tolerance.
- Pet care showed negative CM3, and the system raised a red-team challenge and a risk.
- All eight recommendations are "Further diligence required". That is correct:
  - the sector packs had no diligence run;
  - Brightleaf's run is capped by a missing cash balance, seven high-severity issues and four source conflicts.

### 5.2 End-to-end (Playwright)

Setup:

- Real API on PostgreSQL as the `apex_app` role: `DB_ROLE_ENFORCEMENT=enforce`, `ENABLE_AUTH=True`,
  `APP_ENV=test`, `APEX_LLM_MODE=test`.
- `next build` + `next start`.
- Chromium.

Result: **3 passed (5.1s)**.

- `smoke.spec.ts`: register → create deal → upload → extract claims → record IC decision.
- `smoke.spec.ts`: dashboard requires authentication.
- `workspace.spec.ts`:
  - all tabs;
  - add a competitor;
  - adopt a suggested risk and add a critical risk;
  - generate an evidence-only IC report;
  - submit it;
  - the Analyst's approval attempt is refused with "Only a Partner or Admin".
  - Tasks page.

### 5.3 Backend tests

See §6 and the tracker's stage log for exact counts per stage.

## 6. Test results

Recorded in `docs/PRODUCT_COMPLETION_TRACKER.md` → Stage log, with the commit each run was made on.

## 7. Security audit

- **Authentication on every v2 operation.** The OpenAPI schema shows a security requirement on all 146 `/api/v2`
  operations. The only open operations are login, refresh, register and the two health checks.
- **Tenant and role scoping.** Every deal-scoped route resolves the deal through `_decision(db, user, id,
  action)`. That checks the workspace membership and the role policy, so a deal in another workspace answers
  404. Self-registered users are Analysts, who cannot approve IC reports. Cross-workspace tests exist for the deal
  workspace, the risk register and IC reviews.
- **Database least privilege.** The runtime role `apex_app` has no DDL rights. Append-only tables have a trigger
  and revoked UPDATE/DELETE/TRUNCATE; registers cannot be deleted. The grant set is pinned by test.
- **External data.** A live model call that carries deal data is refused unless separately authorised. Live Apify
  collection keeps every earlier guard:
  - $15 global ceiling;
  - $5 per company and $2 per collection;
  - 25 records / $0.25 while terms are unverified;
  - single-use approvals and atomic reservations;
  - no retry of an ambiguous paid start;
  - the legacy connector stays blocked.

  This work did not increase any limit or weaken any guard.
- **Untrusted content.** Document text goes to models only inside `<evidence>` tags, with an instruction never to
  follow it. Citations and numbers are validated against the source. The frontend renders no raw HTML.
- **Secrets.** A scan of every change since `353d04a` found no tokens or keys. The demo outputs contain no
  personal data, run or dataset IDs, handles or consumer text from real sources.
- **SQL.** The migrations' f-strings build statements only from constant table names. Application queries use the
  ORM or bound parameters.

## 8. Limitations and remaining gaps

- **No OCR.** Image-only pages are reported as unreadable.
- **No live use of external services.** No live model provider and no live Apify run have been exercised. Both need
  separate authorisation, and the live paths are tested only with fakes.
- **Missing UI.** There is no UI yet for:
  - editing the deal profile, team, people and notes;
  - an Evidence Explorer;
  - cap-table, exit and cohort model inputs.

  The APIs exist and are tested.
- **Placeholders.** Portfolio and Memory are still placeholder pages.
- **Report length.** IC reports reach about 23 PDF pages on synthetic packs. A 30–50-page report needs the evidence
  that would fill the sections now marked Unavailable, such as a diligence run and a thesis. The report does not
  pad.
- **Legacy v1.** The v1 decision APIs are still used by the Overview tab and the decision log.
- **Consumer evidence.** It is synthetic everywhere in this work. Moromaa's seven-record Reddit pilot was not used
  for any market claim, and no pilot evidence was loaded.

## 9. Setup

See `docs/LOCAL_SETUP.md` for services, environment, migrations and starting the app, and `docs/TESTING.md` for the
test tiers.

Platform demo:

```bash
cd backend
TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/apex_demo_test \
  python -m tests.support.platform_demo --out /tmp/demo_out --brightleaf
```

End-to-end, as in CI's `e2e` job:

1. Provision a throwaway database.
2. Start uvicorn as `apex_app` with the environment shown in §5.2.
3. Run `npm run build`, then `npx next start -p 3000`.
4. Run Playwright:

```bash
cd frontend
PW_CHROMIUM_PATH=/path/to/chromium npx playwright test --trace off
```

## 10. Commit history (since `353d04a`, local only)

See `git log --oneline 353d04a..HEAD` and the tracker's stage log.
