# Apex Capital OS: master execution plan

**Owner:** engineering (Claude Code), under the master mandate of 2026-12-08.

**Living document:** updated at every stage gate. The companion audit is `docs/STAGE7_AUDIT.md`.

## 0. Baseline (verified 2026-12-08)

**Git:**
- **Branch:** `claude/loving-albattani-irozvd`.
- **Remote HEAD:** `4e6a2ad`.
- **Local commits ahead of the remote:** 3, all unpushed:
  - `9a221a2` Stage 5;
  - `52bf0cc` Stage 6;
  - `b9337b5`, a test-fixture fix (see below).

**Backend suite on `52bf0cc`:** 1,437 tests, **1,436 passed, 1 failed**, 0 errors, 0 skipped (19 min 25 s).
- The failure was `test_docintel_gaps_api.py::test_duplicates_across_filenames`.
- **Root cause:** a non-deterministic fixture, not an application regression. openpyxl stamps the save time into
  the workbook, so two calls to `FP.p1_mis()` produce different bytes whenever they straddle a second boundary.
- **Fixed in `b9337b5`:** the workbook is built once and the same bytes are uploaded twice. No assertion changed.
- The test passes 3/3 in isolation, and all 200 tests in the `test_d*` files pass.
- A clean full run on `b9337b5`, in a separate worktree, is in progress.

**Schema:** 31 Alembic revisions at the baseline; head `s5f6a7b8c9d0`. M2 added `t6a7b8c9d0e1` and M3 `u7b8c9d0e1f2` (33).

**Capability state:** see `docs/STAGE7_AUDIT.md` §1–§3. In summary:
- the document-centred diligence workbench is proven on synthetic data with scripted model output;
- no live model has run;
- one live external collection ran, outside the governed pipeline;
- there is no independent-research capability.

**Security observations from the baseline scan:**
- Only synthetic credentials appear in tracked files.
- There is an Apify secret-check CI workflow.
- Upload size is limited to 25 MB.
- **There is no API rate limiting**, including on login.
- The dependency audit has not been run: it needs a package-advisory lookup, scheduled in stage M9.

## 1. Reconciling the mandate with the implementation

| Mandate workstream | What already exists (verified in code) | Main gaps |
|---|---|---|
| **A. Core platform** | Auth with roles; deal-scoped access (404 for outsiders); append-only evidence and audit; durable Postgres job queue with leases and retries; additive migrations with lint; local launcher with preflight | No API rate limiting. Backup and restore are not scripted or tested. **Two financial calculation paths** (finance engine vs `diligence/financials.py`). The diligence stages do not read analyst corrections, the market model or engine calculations. The legacy v1 reasoning engine is still mounted. |
| **B. Financial engine** | Spreadsheet facts with cell provenance; CM1–3; cohorts and LTV (analyst input); cash bridge and runway; scenarios; cap table; waterfall; exits; IRR/XIRR/MOIC; every number is a `Calc` with formula and inputs | **GST treatment cannot be stated (B1).** PDF financial statements are not extracted. Cohort and cap-table sheets are deferred. There is no EBITDA or operating-leverage view. The engine is not used by diligence. Valuation lacks comparables. |
| **C. External research** | Apify discovery and collection with a strong policy; official-API, RSS and crawl connectors (all mock-only); CSV and email import | Nothing has run live through the pipeline. There are no registry, news or market-data sources. The demo stubs (`core/connectors/mock_*`) fabricate data and must be fenced. There is no third-party-report intake flow. |
| **D. Consumer intelligence** | Pipeline, de-duplication, pseudonymisation, coverage, report; diligence bridge | Sentiment is lexicon-only (the mandate requires a validated model-assisted approach). No purchase-trigger, rejection, repurchase or value-perception extraction. No promotional or irrelevant-content filter beyond term matching. No change over time. |
| **E. Five specialists** | Ten-stage `StageEngine` with strong validation; specialist agent identities; tool allowlists; budgets; ledger | One call per stage. **No bounded tool loop.** No research tools. The diligence layer has no `third_party` basis. |
| **F. Evidence and decision** | Seven classes plus verification states; corrections with history; contradictions; decision gates (4 categories) | No separate "assumption" class: assumptions live in model inputs. Contradiction detection is limited to figure conflicts and drafted contradictions. Analyst corrections do not flow back into diligence or metrics. |
| **G. IC report** | 16 sections; evidence-only and LLM generators; review, override and versions; PDF/DOCX | Missing as separate sections: distribution/GTM, projections, bull/base/bear, counter-thesis, conditions precedent and calculations appendix. Section editing is regeneration plus versions, not free editing. |
| **UX** | Nine deal tabs; three analyst screens; review flow | Deal status does not follow the workflow (F3). Unavailable metrics are not explained (F4). The memo is shown as raw Markdown (F5). The live-mode default is misleading (F6). There are no progress or monitoring views for long jobs. |
| **Live validation** | Gated live-evaluation workflow; IC evaluation harness (31/32 on mock) | Never run (approval boundary). |
| **Security and deployment** | Preflight; secret guard; SSRF-pinned fetcher; deal-data gate | No rate limiting, no backup/restore drill, no dependency audit, no production deployment docs beyond local. |

## 2. Stages, in dependency order

Each stage ends with:
- targeted tests;
- a full backend run at a gate when shared code changed;
- updated documentation;
- a progress report.

The gates marked ⛔ need your approval; all other work proceeds without it.

| Stage | Scope | Depends on | Acceptance criteria | Effort |
|---|---|---|---|---|
| **M0** | Baseline, this plan, the test-fixture fix | — | A clean full suite on the committed HEAD | S (in progress) |
| **M1** ✅ | **Financial correctness, part 1:** analyst attestation of revenue tax treatment (B1); facts re-normalised with the attested treatment; the Financials tab explains unavailable metrics (F4) | M0 | On the Brightleaf case, growth (1.40), CM1 (1,620,000) and gross margin are computed after attestation. Before attestation they show "unavailable: GST treatment not stated" with a call to action. The attestation is versioned, reasoned and in the audit trail, and changes no evidence. | M |
| **M2** ✅ | **One calculation path:** the diligence commercial and financial stages consume `fin_facts` and engine calculations when the workbook has been ingested, keeping LLM figures only for non-tabular sources; one metric registry | M1 | The memo and the Financials tab report identical values for shared metrics, checked by a test. Analyst corrections to a fact change both. | L |
| **M3** ✅ | **Evidence as source of truth:** `third_party` basis in diligence; an `assumption` class; diligence market stage reads the analyst market model (F9); corrected evidence used on re-run | M2 | The acceptance case's false "no independent market source" gap disappears when a sourced model exists. A third-party upload is classified as a third-party claim end to end. | M |
| **M4** ✅ | **IC report v2:** the 22-section structure from the mandate (adding GTM, projections, bull/base/bear, counter-thesis, conditions precedent and calculations appendix); unavailable sections stated, never padded; workflow status (F3); memo rendering (F5) | M3 | Every section is present or explicitly unavailable with a reason. Each number in the calculations appendix links to its formula and inputs. Browser test passes. | L |
| **M5** | **Research-tool layer:** governed tool interface (allowlist, budget, cache, provenance, licence tag); first tool: third-party-report intake; second: an allowlisted web fetch using the existing crawler, off by default; demo stubs fenced out of any non-development build | M3 | Tools are recorded in the ledger. Web fetch is refused without domain approval. Provenance reaches the evidence store. 0 stub data reachable outside development. | M |
| **M6** | **Bounded agent loop and five specialists:** step cap, retry limit, durable state per step, tool calls logged; Deal, Financial, Market, Consumer and Investment roles over the existing stages, each with its own schema, tools and validation | M2, M5 | Each specialist runs on its own and in the workflow. Exceeding a cap ends the run cleanly with partial results kept. Mock evaluation per specialist. | XL |
| **M7** | **Consumer intelligence v2:** purchase triggers, rejection reasons, repurchase signals, value perception, promotional-content filter, change over time; an optional model-assisted classification with deterministic checks and a human-review queue | M6 (model path) | Synthetic labelled set: rules and the model path each scored. The model path is used only if it beats the rules on held-out data. | L |
| **M8** ⛔ | **Live model validation:** provider, model, prices, monthly cap; full evaluation on synthetic data (accuracy, citations, numbers, injection, reproducibility, cost, latency) | M4, M6 | Scorecard recorded. Pass thresholds agreed **before** the run. | S code; **approval** |
| **M9** | **Security hardening:** rate limiting (login and API); upload validation review; dependency audit; backup and restore script plus drill; retention and deletion; log-leak review; production configuration | M0 | Each item tested or documented as a residual risk. | M |
| **M10** ⛔ | **Live external collection:** the prepared Reddit test through the governed path into evidence and the report; then pricing reviews for further Actors | M3 | The whole chain from collection to the report shown on real records, within the approved spend. | S; **approval** |
| **M11** | **Analyst UX pass:** progress and monitoring for long jobs, error and empty states, navigation, professional styling | M4 | Browser workflow tests for every tab. | M |
| **M12** | **Deployment readiness:** deployment architecture, runbooks, rollback, monitoring, admin and analyst guides; clean-environment install drill | M9, M11 | A clean environment is configured, migrated, started, used, backed up, restored and rolled back by following the docs. The acceptance suite passes. | M |
| **M13** ⛔ | **Real-company pilot** (`docs/STAGE7_AUDIT.md` §4) | M8, M10, M12 | The pilot criteria, signed off by a Partner. | approval |

**Push gates (⛔):** a push is requested at the end of M0 and then after each pair of completed stages, always
with a clean full suite.

## 3. Programme risks

| Risk | Mitigation |
|---|---|
| Unifying the calculation paths (M2) breaks existing diligence tests that encode the old path | Change the source of figures behind the existing interface; keep the LLM figure path for non-tabular data; add equivalence tests first |
| A tool loop raises cost and makes output less reproducible | Hard step and budget caps; cached tools; deterministic validation unchanged; mock-evaluated before any live run |
| Model-assisted consumer analysis is worse than rules | It ships only if it beats the rules on held-out labelled data; the rules stay as the fallback |
| Scope growth in the IC report | Sections are data-driven; an unavailable section says why instead of being filled with prose |
| The test suite takes 20 minutes per full run | Targeted tests per change; full runs at gates, never overlapping |

## 4. Progress log

### M1: done (2026-12-08)

- **Implemented:**
  - analyst attestation of revenue tax treatment per document, as a normalisation-policy field with a reason and a
    version. It does not confirm the deal settings, and it changes no evidence;
  - normalisation uses the attestation only where the source is silent, and flags the facts `TAX_ATTESTED`;
  - API: `POST /finance/policy` with `tax_attestation`;
  - Financials tab: a GST panel to attest or withdraw, and the reason shown under every unavailable metric (F4).
- **Tests:**
  - `test_finance_tax_attestation.py`: 6 passed;
  - finance suites: 171 passed;
  - acceptance API: 9/9 steps, 58/58 checks;
  - UI: `gst_attestation.spec.ts` and `acceptance.spec.ts` both passed on a fresh local instance.
- **Not done here:**
  - revenue stated *including* GST is still not converted to net (M2);
  - the diligence memo keeps its own metric path (M2).

### M2: done (2026-12-08)

- **Implemented:**
  - `diligence/ledger.py` builds a **ledger snapshot** when a diligence run starts:
    - the deal's normalised finance facts, resolved by the engine's own `build_periods` (scope, conflicts,
      forward-looking and channel rows);
    - mapped to diligence metrics;
    - each cited to its spreadsheet row in the hash-checked segment;
    - stored with the run in `diligence_ledger_snapshots` (additive migration `t6a7b8c9d0e1`).
  - The first figure-recording stage adds the ledger figures. They are validated verbatim like every citation.
  - Diligence metric selection prefers ledger figures, and two ledger facts that disagree stay a conflict.
  - A model-extracted figure for a cell the ledger covers is dropped. **Facts the ledger withholds** (for example
    revenue whose GST treatment is not stated) are withheld from diligence too, with a deterministic gap
    (`GAP-ledger-<metric>`) that says why and what to do.
  - Analyst corrections (label mappings, policy, attestations) reach diligence at the next run, through
    re-ingestion.
  - **Net revenue stated including GST** is now `incomplete` (`NET_REVENUE_INCLUDES_GST`, material). Previously it
    was used as net revenue. Gross sales and GMV including GST are unchanged.
- **Tests:**
  - `test_diligence_ledger.py`: 5 passed. Growth and repeat rate are equal to the engine's; gross margin ×
    revenue = engine CM1; an "Orders" mapping makes the memo's AOV equal the engine's; withheld revenue is not
    used.
  - `test_finance_tax_attestation.py`: 8 passed. The including-GST test fails on the old code.
  - Diligence, evidence, IC report, finance and migration tests: 346 passed before the module move; the one
    failure, an architecture rule (no database in `finance/`), led to moving the module into `diligence/`.
  - Acceptance: 9/9 steps, 59/59 checks.
- **Not done here:**
  - The engine has no gross-margin ratio or diligence-style CAC payback; shared metrics are matched where both
    exist.
  - Contribution margin is defined differently in the two paths: diligence's single ratio versus the engine's
    CM1–CM3. Diligence's version is not replaced.
  - Model-extracted figures from PDFs are unchanged: the ledger covers spreadsheets only.

### M3: done (2026-12-08)

- **Implemented:**
  - **Third-party source class in diligence.** A document tagged `third_party` at upload was classified
    `data_room`, so its figures could outrank company records and satisfy "records only" requirements. It is now
    its own class: its market sizes are `third_party`, and the evidence store classes them as third-party claims.
  - **Analyst market models reach diligence (F9).** The latest version of each market-sizing model is frozen with
    the run, with its TAM/SAM/SOM and the basis of every driver.
    - A model counts as *independent* only if it computed a TAM, no driver rests on a management claim, and at
      least one driver is third-party or a public record.
    - An independent model satisfies "market size from a source other than management" in both diligence and the
      completeness engine.
    - The memo lists the model as an analyst calculation whose driver sources were stated by the analyst and are
      not verified against documents.
    - The red team compares each management TAM/SAM with the bottom-up figure (for example 161.2x), with severity
      "high" beyond 3x.
  - **Eighth evidence class, `assumption`** (migration `u7b8c9d0e1f2` widens the check; downgrade refused while
    assumptions exist).
    - Market-model drivers are projected as statements: analyst assumptions as `assumption`, third-party inputs as
      unverified third-party claims.
    - The bottom-up TAM/SAM/SOM are unverified analyst calculations linked to every driver.
  - **Analyst rejections hold.** A figure the analyst rejected in the evidence store is frozen with the next run
    and not used by it; the store already kept the rejection across re-extraction.
- **Tests:**
  - `test_diligence_m3_evidence.py`: 7 passed. The rejection test fails without the engine change.
  - Migration tests, including `u7`.
  - Diligence, evidence, IC, market, risk and memo suites: 243 passed.
  - Consumer-intelligence and evaluation suites: 120 passed.
  - Evidence, IC and coverage, re-run after the coverage change: 107 passed.
  - Acceptance: 9/9 steps, 61/61 checks; UI review passed.
- **Not done here:**
  - Driver sources in market models are free text, not linked to document segments, so they stay unverified.
  - Classification and verification corrections other than *rejected* do not change diligence inputs.
  - Model assumptions outside market sizing (scenarios, exits) are not yet projected as `assumption` statements.

### M4: done (2026-12-08)

- **Implemented:**
  - **22-section IC report** in the mandate's order (`reports/ic/sections.py`). New sections: Founders and Team,
    Product and Business Model, Distribution and Go-to-Market, Financial Projections, Bull/Base/Bear Cases,
    Counter-Thesis, Diligence Findings, Open Questions, Conditions Precedent and Next Steps, Evidence Appendix and
    Financial Calculations Appendix. A section without evidence states what is missing and why it matters.
  - **Projections and scenarios come only from a recorded analyst scenario model** (the finance engine's
    `scenarios` kind). Each projection is summarised from the engine's rows (end-of-horizon revenue, EBITDA and cash,
    cash trough); break-even and funding requirement per scenario. Without a model the sections say so; nothing is
    extrapolated. Management projections stay management claims.
  - **Conditions precedent** come from the decision rules. When the recommendation is not to invest, the section
    says conditions do not apply and lists those the workflow recorded for any later proposal.
  - **Calculations appendix.** Every calculated value with its formula and inputs: diligence metrics cite their
    input figures by id (from the evidence store's `derived_from` links, now carried in the IC pack); engine
    calculations list each input's value and cell or assumption; market-model TAM/SAM/SOM cite their drivers,
    whose values are now recorded on the driver statements.
  - **Earlier reports keep their 16-section layout**: they read, edit and export as generated; their legacy-only
    sections are not regenerated (409), and a new report version uses the 22-section layout.
  - **F3:** the deal stage moves forward on diligence start (Diligence) and IC submission (IC review), and the IC's
    recorded decision sets its stage (term sheet, diligence or passed). Never backwards otherwise; deals on hold or
    passed are not moved; each change is in the activity log as automatic, with its cause.
  - **F5:** one renderer (`components/ui/MarkdownText.tsx`) for the memo and IC sections: headings, lists, tables,
    emphasis, code and clickable citations, built as React elements (no HTML injection).
  - Fixes found on the way: engine input locations printed the sheet twice (`P&L!P&L!B2`); the IC "priority
    requests" filter compared the coverage engine's numeric priority with words.
- **Tests:**
  - `test_ic_report_v2.py`: 6 passed (structure and order; conditions; formula and inputs for every computed
    metric, inputs equal to the metric's `derived_from` links; projections and scenarios from a model, base month-24
    revenue equal to 300,000 x 1.04^23; legacy layout; determinism).
  - `test_deal_stage_follows_workflow.py`: 2 passed; the main test fails with the stage hook disabled.
  - IC, review, diligence, deals, agent-runtime, contract, evidence, market and finance-engine suites: 130 and 149
    passed in targeted runs.
  - Acceptance: 9/9 steps, 64/64 checks (new: 22 sections in order, formula and inputs in the appendix, deal stage);
    UI review passed, with new checks that the memo is rendered (no raw `**`, bold text present).
- **Not done here:**
  - The acceptance case has no scenario or exit model, so its sections 11 and 15 are (correctly) unavailable; they
    are tested with a synthetic model in `test_ic_report_v2.py` only.
  - ~~Market-model TAM, SAM and SOM each cite all the model's drivers~~: fixed in the follow-up commit (TAM cites
    the segment drivers, SAM cites TAM and the filters, SOM cites SAM and the obtainable share).
  - Model-written (LLM) drafting of the new sections has been tested with the fake gateway only, not a live model.
  - Section-level free editing exists (versioned); there is no rich-text editor.


### M5: done (2026-12-08), offline and synthetic only

- **Implemented** (details in `docs/RESEARCH.md`):
  - research connectors with an honest catalogue: offline fixture (development and test only), web page (gated
    `PoliteFetcher`, never run live), consumer intelligence (delegated) and four providers listed as not
    implemented;
  - a source register with provenance, quality and the reason for it, retrieval time, content hash, staleness,
    data status and licence;
  - deduplication by content and canonical URL, pagination, a run log, budget and deal-cap refusal before
    collection;
  - data-room ingestion with a provenance header;
  - claims recorded in the evidence store with verified quotes (management claim, third-party claim or
    hypothesis; never a verified fact). Claims wait for asynchronous ingestion and are recorded by the ingestion
    job;
  - conflict detection against current figures (contradicts or corroborates; the less reliable side is disputed);
  - analyst review (accept, reject, reopen) and document exclusion. A rejection removes the document from search,
    finance and later diligence runs and rejects its claims;
  - API, a Research tab, and Exclude/Restore in the data room.
- **Tests:**
  - `test_research_governed.py`: 15 passed;
  - `test_v8_governed_research_migration.py`: 2 passed (schema round trip; append-only; downgrade refused with
    data);
  - expected grants: updated and passing;
  - regression runs (documents, finance ingestion, diligence workflow, M3, IC v2, agent runtime): 213 and 61
    passed;
  - `alembic check`: clean. CI boundary, runtime-DDL and migration-classification checks: OK;
  - acceptance re-run on the local instance: 9/9 steps, 64/64 checks. `e2e/research.spec.ts` passed.
- **Found and fixed on the way:** with stored originals (the deployed mode), all claims stayed pending until an
  analyst acted. The ingestion job now records them.
- **Not done here:**
  - no live provider for news, reports, registries or founders;
  - the web connector has been tested on loopback only;
  - claim extraction from fetched pages needs a model (M6).

### M6: done (2026-12-08), scripted model and synthetic data only

- **Implemented** (details in `docs/SPECIALISTS.md`):
  - five specialists (Deal, Financial, Market Intelligence, Consumer Intelligence, Investment Analyst) with a
    versioned report schema, citations, confidence grades with reasons, build logs and rule-based review points;
  - the Investment Analyst synthesises the other four and inherits their open critical points, which are resolved
    where they were raised;
  - review actions (resolve, accept, reopen) with a reason, stored append-only (migration `w9d0e1f2a3b4`);
  - each specialist as a standalone agent job;
  - a tool-call cap on every agent (`STEP_LIMIT`, not retried, checkpoints kept) and a `tool_called` event per call
    with argument names only;
  - API and a *Specialist reports* panel on the Diligence tab.
- **Tests:**
  - `test_specialists.py`: 9 passed (schema and citation validity, each specialist, synthesis, review points through
    the API, standalone agents, bounded loop);
  - `test_w9_specialist_review_actions_migration.py`: passed;
  - acceptance on the local instance: 9/9 steps, 64/64 checks; `e2e/specialists.spec.ts`, `acceptance.spec.ts` and
    `workspace.spec.ts` passed.
- **Found and fixed on the way:**
  - `test_docintel_durable::test_api_async_upload_status_and_reprocess` failed about 1 run in 3. The DOCX fixture
    was not byte-stable: python-docx stamps the save time into `docProps/core.xml` and into every zip entry (2-second
    resolution), so two uploads of "the same file" a second apart could be two versions. The fixture now pins both.
    The test expectation is unchanged. Afterwards: 0 failures in 10 repeated runs;
  - a consumer report with evidence but no risk signal graded itself "none". The analysed sample is now an item
    graded low.
- **Not done here:** no live model; semantic claim-to-evidence validation is M7.

### Milestones M7–M13 under the final execution mandate (2026-12-08)

The final execution mandate redefines the remaining milestones. Where it differs from the table in §2, the mandate
governs. No investment policy or threshold changes with this.

| Milestone | Mandate | Table in §2 (superseded where different) |
|---|---|---|
| M7 | evidence and decision engine, including semantic claim-to-evidence validation | consumer intelligence v2 (deferred; listed as remaining work) |
| M8 | live-model readiness plus a synthetic evaluation suite and validation plan; **no live calls** | live model validation (the live run stays gated) |
| M9 | security and privacy review, fixes, regression tests, assessment | security hardening (same scope) |
| M10 | mock end-to-end research pipeline plus an approval request for real collection | live external collection (the live run stays gated) |
| M11 | a realistic fictional Indian consumer startup case with 20-step acceptance, broken scenarios included | analyst UX pass (moved into the UX review) |
| M12 | deployment-readiness docs, scripts and runbooks; no deploy | deployment readiness |
| M13 | pilot protocol | real-company pilot (the pilot itself stays gated) |

### M7: done (2026-12-08), deterministic and synthetic only

- **Implemented** (details in `docs/SEMANTIC_VALIDATION.md`):
  - `diligence/support.py`: does a quote *support* a claim? Verdicts are supports, qualified, misleading,
    contradicts and unrelated, plus conflicting citations;
  - scoped negation, directions and antonyms, comparison vs trend, subject and period shifts, forward-looking and
    scope qualifiers;
  - paraphrase groups and hyphen splitting added to the relevance screen;
  - applied in stage validation (company and competitor names passed in), IC composition (closes C4), research
    claim recording (an unsupported quote gives a hypothesis) and specialist review points (`citation_problem`,
    `qualified_claim`).
- **Tests and evaluation:**
  - `test_semantic_support.py`: 5 passed. Thresholds were declared before the first run;
  - first run: DEV 0.944, HELDOUT 0.839;
  - BLIND first run 0.875, the honest estimate for unseen text;
  - final: 1.000 on all sets with names, 0 false contradictions;
  - IC AI evaluation: 33/33, with C4 now required and C5 added;
  - regression and acceptance: see the commit report.
- **Found and fixed on the way:**
  - the workflow tests exposed a false contradiction ("sizes the market lower" vs "growing 9% a year"); fixed with
    a separate comparison axis, and the case was added to the labelled set;
  - one heuristic (a capitalised first word taken as another company) was removed after the blind set showed it
    would discard good evidence;
  - the local instance had been running three files from an uncommitted intermediate state of M4
    (`reports/ic/service.py`, `reports/ic/sections.py`, `finance/normalise.py`), because files were copied one at a
    time. It is now synchronised file by file with the working tree and checked to have 0 differences. The M4–M6
    full-suite results ran on the commits themselves and are unaffected. The M4–M6 *local acceptance* runs used
    that mixed build; acceptance was re-run on the exact build for M7.
- **Not done here:** no model-based entailment; real-text precision is unmeasured (M8, gated).

### M8: done (2026-12-08), offline only; no live model call made

- **Implemented:**
  - `llm_gateway/readiness.py`: an offline readiness check (`python -m llm_gateway.readiness`). It covers every
    purpose route (key present, model priced), the price table, the monthly cost budget, timeout, retries and output
    cap. It prints READY or NOT READY with the blocking items, never prints a key, and makes no call;
  - `docs/LIVE_MODEL_VALIDATION.md`: the controls already in place, the synthetic suite, a live evaluation design
    with pass thresholds and a usefulness rubric declared before any run, measured call and token volumes per case,
    a cost formula, and the approval request.
- **Result today:** NOT READY (no price table, no provider key, no default monthly cost budget). That is the
  expected state while live calls are unapproved.
- **Tests:** `tests/test_llm_readiness.py` (default config not ready and says why; a priced, keyed, budgeted config
  is ready and the dummy key never appears in output; unpriced routes and unsafe limits block; cost estimate).
- **Waiting on approval:** provider and model, a USD 30 evaluation budget, a key via the secret store, the
  deal-data flag for synthetic cases only, and about 2 hours of blind analyst scoring (§6 of the plan).

### Live evaluation preparation: done (2026-12-09), offline only; no live model call made

- Plan, rubric with predetermined thresholds, cost estimate, preflight, failure modes and approval request: `docs/LIVE_MODEL_EVALUATION_PLAN.md`.
- Runner and scorer: `backend/scripts/live_model_eval.py` (preflight / run / score); local API-contract mock: `backend/tests/support/mock_anthropic.py`.
- Fixed offline: IC sections now budgeted and ledgered (fail closed), possible-charge accounting for timeouts, refusal/truncation handling, Opus 5.5 JSON-outputs request shape, global cost cap, broader recommendation guard, smoke output cap, timeout ceiling.
- Live execution (USD 30 cap) awaits explicit approval.

### M9: done (2026-12-08), security and privacy review; no deployment

- **Review:** an independent read-only review of the backend, frontend, blueprints and dependencies. Every finding
  was verified in code before it was fixed. Details and the remaining work are in `docs/SECURITY_ASSESSMENT.md`.
- **Fixed:**
  - v1 model calls are now budgeted and ledgered per workspace (they were not);
  - self-registration is restricted (domain or closed) in staging/production;
  - the v1 deal-decision record is Partner/Admin only, with server-side approvers; the legacy status label is
    validated and audited;
  - failed logins are throttled, and timing is the same for known and unknown accounts;
  - fail-closed checks on `APP_ENV`, `ENABLE_AUTH` and the JWT algorithm;
  - a password policy;
  - API docs hidden in staging/production;
  - security headers on the API and the web app.
- **Open, with a plan:** HttpOnly-cookie refresh tokens and revocation, a nonce-based CSP, workspace-scoped roles
  (Stage 1.6), a shared throttle store, and retiring the v1 upload and model endpoints.
- **Deployment impact:** both blueprints need `REGISTRATION_ALLOWED_DOMAINS` and `BUDGET_DEFAULT_MONTHLY_COST_USD` set
  by the owner. Staging refuses to start until they are, by design.
- **Tests:** `tests/test_security_m9.py`. Two existing production-config fixtures gained the two new required settings;
  the decision-revision test now runs as a Partner and first checks that an analyst is refused.

### M10: done (2026-12-08), research pipeline end to end with mock collection; no live collection

- **Tested:** data room, then offline and web research (loopback mock web), analyst rejection, a diligence run and
  an IC report, all on one deal (`backend/tests/test_research_pipeline_e2e.py`). Details are in
  `docs/RESEARCH_PIPELINE.md`.
- **Found and fixed:**
  - R1 (high): the IC report cited figures from analyst-excluded documents;
  - R2: one page's `robots.txt` refusal stopped a whole web run;
  - R3: a run with unfetched pages said `succeeded`;
  - R4: no total request deadline (closes L6 of M9).

  Each fix has a test. The R1 test fails against the old code.
- **Waiting on approval:** (A) a first live web research run of at most 5 public pages on a synthetic test deal, no
  fees; (B) the prepared 10-record, 0.05 USD Reddit collection. Both are in §4 of `docs/RESEARCH_PIPELINE.md`.

### M11: done (2026-12-08), a fictional Indian consumer case; synthetic only

- **Case:** Tarangi Millet Foods Pvt. Ltd., entirely fictional. It has a ₹-lakh workbook net of GST, an April–March
  fiscal year, monthly cash, a related party, an FSSAI renewal and quick-commerce concentration. It also has a planted
  prompt injection, three broken files and a stand-in model script with deliberate faults. Details are in
  `docs/ACCEPTANCE_INDIA.md`.
- **Acceptance:** `backend/scripts/acceptance_india.py`, 20 steps including 5 failure scenarios. On the local
  instance (M9 build) it gave **20/20 steps and 60/60 checks**. Results are in `docs/acceptance/india/`.
- **CI:** `backend/tests/test_india_case.py`, 5 tests: ingestion, broken files, and a full run with the injection
  capped.
- **Found on the way:** no product defect. Three bugs in the new acceptance script itself were fixed (the currency
  field shape, the specialist key name, and a wrong model-label check).
- **Not shown:** messy real Indian data rooms, live-model quality, and real consumer evidence.

### M12: done (2026-12-08), deployment readiness; nothing deployed

- **Delivered:**
  - `docs/DEPLOYMENT.md`: verdict and blockers, architecture, configuration reference, preflight, deploy order,
    rollback and restore, monitoring, and the local rehearsal;
  - `docs/ADMIN_GUIDE.md` and `docs/ANALYST_GUIDE.md`;
  - `backend/scripts/preflight_deploy.py`: offline; lists every problem at once; prints no values;
  - `backend/scripts/add_workspace_member.py`.
- **Rehearsed locally:**
  - empty database to head;
  - API start and a 7/7 smoke test;
  - `pg_dump`/`pg_restore` with identical counts and hashes, and the API working on the restored copy;
  - migration rollback on empty and populated databases;
  - preflight against a complete synthetic staging file.
- **Found:**
  - **B1:** the active blueprint has no agent worker, so diligence, specialists and IC reports would stay queued in
    a deployment of it. The cutover blueprint has one. Documented as a blocker.
  - **Teams:** there was no way to put two users in one workspace, so a team could not share deals and IC
    four-eyes approval was impossible. Fixed with the operator tool and tests.
  - **`closed` registration:** it has no supported account-creation path yet. Documented; `domain` is
    recommended.
- **Not deployable as a complete product** until B1–B4 (`DEPLOYMENT.md` §1) are resolved by the owner.
- **Tests:** `test_preflight_deploy.py` (4) and `test_add_workspace_member.py` (3).

### M13: done (2026-12-08), pilot protocol; no pilot started

- `docs/PILOT_PROTOCOL.md` defines three phases. Each starts only after the previous one passes and its approvals are
  given:
  1. an internal synthetic pilot;
  2. a retrospective validation on 3 sanitised closed deals;
  3. a shadow pilot on live deals, only after the §4B real-data prerequisites are built.
- **Measures:** thresholds fixed in advance. Zero unsupported facts, zero M-correct financial differences, all high
  memo risks raised, at least 30% time saved, blind usefulness of at least 3.5, zero unapproved spend, zero access
  incidents.
- **Process:** defect severities with stop rules, approvals A0–A6, and the end-of-phase decision.
- `docs/DEPLOYMENT.md` now states the local-first decision (2026-12-06) at the top: the hosted blockers B1 and B2
  apply to a future hosted deployment, not to the local pilot.

### UX review: done (2026-12-08), every visible action works or says it is unavailable

- `docs/UX_REVIEW.md`: a browser sweep of 16 screens as an Analyst and as a Partner. It listed about 800 controls and
  clicked about 127 buttons, with 0 errors and 0 server errors. Every control with no visible effect, and every
  disabled control, was checked by hand.
- **Fixes:**
  - F1: the empty competitor **Add** now shows a validation message;
  - F2: live consumer collection is marked unavailable when no token is configured, and the form defaults to Mock;
  - F3: the LLM report button says why it is unavailable.
- **Targeted checks:** the Partner records and revises the deal decision from Overview; the analyst is refused.
- **Browser tests:** 7 of 8 e2e specs pass; the 8th (GST) was not run. Details in §5 of the review.
- **v1 contract goldens:** re-recorded for the M9 security changes (`9b66fb0`). The walkthrough still covers the
  successful decision path, now as a Partner, plus the analyst's 403.

### Final acceptance re-run (2026-12-08): three semantic-check corrections

- Both fictional cases were re-run on the final build. Brightleaf: 9/9 steps, 64/64 checks. Tarangi: 20/20 steps,
  60/60 checks.
- **The comparison:** the IC report's evidence appendix was compared with the committed one, statement by statement.
- **What it found:** two Brightleaf price-competition risks were missing, and the CEO's background had dropped to an
  uncited hypothesis. All three were wrong refusals by the M7 check, not acceptance failures. The causes were a
  generic "a competitor" claim, the clause-by-clause reading of the claim, and a hyphenated word.
- **Fixed:** `5d354ee`, `ad6783a` and `180fd2f`, with DEV cases and assertions, including cases that must still be
  refused. Details are in `docs/SEMANTIC_VALIDATION.md`.
- **Result:** both reports now have the same statements and classes as before M7. DEV has 42 cases and scores 1.000.
- **Lesson:** an acceptance run can pass every check and still lose analysis. The committed outputs are compared
  after every re-run.

### IC review rules (2026-12-08): found while rehearsing the demo

- **Found:** generating a report version while another was submitted, or approved but undecided, hid the pending
  review from the review panel. A fast "Generate, then Submit" did the same with the older version.
- **Fixed:**
  - `db7c81d`: only the latest version can be submitted;
  - `24f58d1`: no new version while the latest is under IC review.
- **Checked:**
  - tests: 45 passed, and the new test fails without the rules;
  - browser: refusal with the reason shown, Partner decision, submit and approve;
  - browser specs: CI configuration 4 passed, local 3 passed;
  - both acceptance cases unchanged.
- **Final readiness report:** `docs/FINAL_READINESS_REPORT.md`.
