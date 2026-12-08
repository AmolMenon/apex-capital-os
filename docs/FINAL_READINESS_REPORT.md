# Apex Capital OS: final readiness report

**Date:** 2026-12-08.
**Branch:** `claude/loving-albattani-irozvd`. The remote is at `2c1d723` (M3). Everything after that is local commits:
**not pushed, merged, released or deployed** (§19).

**Readiness:** **Functionally ready, validation outstanding** (§0).

## 0. Readiness assessment

| Status | Met? | Why |
|---|---|---|
| Not ready | — | The whole workflow runs end to end on the local instance and is tested (§11–§12). |
| **Functionally ready, validation outstanding** | **Yes** | Every function in §2 works on synthetic data. No live model call, no live collection and no real-company data has been used, so quality on real deals is unmeasured. |
| Technically deployment-ready, live validation outstanding | **No** | **Hosted:** four blockers stand (B1–B4, §16). **Local-first:** it runs and was rehearsed, but the gate for real deal data (`PILOT_ACTION_PLAN.md` §4B: encrypted disk, backups and restore, access stages, error monitoring) is not built. |
| Fully validated and deployment-ready | No | Needs live-model evaluation, a retrospective validation on real deals, and the deployment items above. |

**What this means in practice:** the team can use Apex today on fictional or synthetic cases, on one machine, to
learn the workflow and to judge it (pilot Phase 1, §13). It should not hold real deal data, or produce anything for
a real IC, until the approvals in §20 are given and the §4B gate is built.

## 1. Executive summary

Apex is a diligence operating system for a venture team. A deal's data room goes in. Out come:

- normalised financials with cell-level provenance;
- an evidence register in which every statement carries its class (verified fact, management claim, third-party
  claim, analyst calculation, interpretation, assumption, hypothesis, unavailable);
- a ten-stage diligence run;
- five specialist reports with review points;
- a risk register;
- a bottom-up market model;
- governed third-party research;
- a 22-section IC report that a Partner reviews under four eyes, exported to PDF and DOCX.

**The design rule** is that nothing is upgraded on its own. A pitch-deck figure stays a management claim. Research
never becomes a company fact. A model draft cannot raise the recommendation above what the decision gates allow.
"Further diligence" is the honest default while decision-critical information is missing.

**Under the final mandate**, M5–M13 and a UX review are complete. The work found and fixed real defects:

- **M9:** two high-severity security issues: unbudgeted model spend, and the decision record bypassing IC approval;
- **M10:** the IC report citing figures from documents the analyst had excluded;
- **M12:** no way for a team to share a workspace;
- **final acceptance:** three wrong refusals by the semantic citation check, which had silently removed
  analysis from IC reports;
- **demo rehearsal:** an IC submission that no reviewer could see, after a new report version was generated.

**Final state:**

- backend suite: **1,528 passed, 0 failed, 7 skipped** at `24f58d1`, the final code (§11);
- both fictional acceptance cases pass on the final build;
- 7 of 8 browser specs pass, and 1 was not run (§11).

**Nothing has been validated live.**

## 2. Final product capabilities (verified on synthetic data)

| Area | Works today | Verified by |
|---|---|---|
| Accounts and access | Sign-in with roles (Admin, Partner, Principal, Associate, Analyst, Viewer, Founder); deal-scoped access (others get 404); teams via the operator tool; login throttle; registration restricted outside development | security, access and admin-tool tests; Tarangi step 7 |
| Data room | Upload of PDF, DOCX, PPTX, XLSX and CSV with provenance (TXT and MD through the v1 Overview upload only); broken and duplicate files refused with a reason; exclusion that removes a document from search, finance, diligence and the IC report | Tarangi steps 2–4; research E2E |
| Financials | Workbook ingestion with lakh and crore scaling, fiscal periods, a GST basis read or attested, mapping of unmapped rows; CM1–3, cohorts, cash bridge and runway, scenarios, cap table, waterfall, exits, IRR, XIRR and MOIC, every number with its formula and inputs | finance suites; Tarangi steps 5–6; GST browser spec (M1) |
| Diligence | A ten-stage run over the data room; contradictions; gaps; ledger figures for spreadsheets; semantic citation check; prompt-injection resistance | Tarangi steps 8–10, 14; Brightleaf steps 4, 7 |
| Market | A bottom-up market model, each driver sourced; comparison with management's TAM and SAM; competitor register | Brightleaf step 5; Tarangi steps 11–12 |
| Research | Offline packs and a web-page connector, governed (allowlist, `robots.txt`, rate limit, deadline, size cap); source register; analyst accept, reject or reopen; `partial` status with reasons | M5 and M10 tests; research browser spec |
| Consumer intelligence | Pipeline, deduplication, pseudonymisation, coverage and report, on **mock** collection; live collection refused without approval and a token | Brightleaf step 6; Tarangi step 13 |
| Specialists | Deal, Financial, Market Intelligence, Consumer Intelligence and Investment Analyst reports, with citations, confidence and review points that need a real reason to resolve | Tarangi steps 15–16; specialists browser spec |
| Risks | Rule-based suggestions plus the analyst's risks, with likelihood, impact, owner and mitigation | Brightleaf step 8; Tarangi step 17 |
| IC report | 22 sections; evidence-only generator; versioned section edits with citation checks; submission, then Partner or Admin approval by someone other than the submitter; no new version while one is under review; PDF and DOCX | Brightleaf step 9; Tarangi steps 18–19; workspace browser spec; browser review checks (`UX_REVIEW.md` §6) |
| Deal decision | Recorded and revised by a Partner or Admin only; refused for an analyst | v1 contract walkthrough; smoke spec; UX review §4 |

**Present but not usable without approval:**

- model-written report sections and analysis (live model);
- live web research;
- live consumer collection.

Each is marked unavailable in the app (`docs/UX_REVIEW.md`).

## 3. Completed roadmap milestones

| Milestone | Result | Commit |
|---|---|---|
| M1 | GST attestation; unavailable metrics explained | pushed |
| M2 | One calculation path (diligence reads the normalised ledger) | pushed |
| M3 | Evidence as source of truth (third-party class, market models, assumptions, rejections) | `2c1d723` (pushed) |
| M4 | 22-section IC report, calculations appendix, deal stage follows the workflow, rendered memo | `68146b9`, `ad6f506`, `2d6d9f5` |
| M5 | Governed research tools (offline and synthetic) | `8e8a683` |
| M6 | Five specialists; bounded agent loop | `8cb91d3` |
| M7 | Semantic claim-to-evidence validation | `627c0d6`; corrections `5d354ee`, `ad6783a`, `180fd2f` |
| M8 | Live-model readiness check and validation plan; no live call | `ebfad5f` |
| M9 | Security and privacy review and fixes | `6dd277f`; contract goldens `9b66fb0` |
| M10 | Research pipeline end to end with mock collection; approval request | `6827779` |
| M11 | Fictional Indian case, 20-step acceptance | `0abb24a` |
| M12 | Deployment readiness (docs, preflight, team tooling); no deploy | `8faa97b` |
| M13 | Pilot protocol; no pilot started | `9c32480` |
| UX review | Every visible action works or says why it is unavailable | `d4ef12f`; IC review rules `db7c81d`, `24f58d1` |
| Final acceptance | Re-run on the final build; outputs committed | `3facb6c` |

**Deferred:**

- consumer intelligence v2 (purchase triggers, repurchase signals, model-assisted classification) from the original
  M7;
- the live parts of M8, M10 and M13, which need approval.

## 4. Architecture overview

| Component | Technology | Role |
|---|---|---|
| API | FastAPI (Python), stateless | All business logic; v1 (legacy, frozen by a contract test) and v2 routes |
| Agent worker | `agent_runtime.worker` | Durable PostgreSQL job queue with leases, retries, cancellation and crash recovery; runs diligence, specialists, IC reports and queued ingestion |
| Web app | Next.js 16 | Dashboard and the ten-tab deal workspace; security headers |
| Database | PostgreSQL 16 | All state, including the job queue, evidence, the audit trail and the model-call ledger; 35 additive Alembic migrations; a restricted runtime role after the cutover |
| Model gateway | `llm_gateway` | One path for every model call: per-workspace budget reserved before the call, price table, ledger, timeouts, output cap; deterministic stand-in in test and development |
| Fetcher | `PoliteFetcher` | Private-address blocking with pinned DNS, `robots.txt`, rate limit, per-request deadline, size cap, no redirects, no login |

Detail: `docs/DEPLOYMENT.md` §2 and `docs/TARGET_ARCHITECTURE.md`.

## 5. Data and evidence architecture

- **Statements** carry one of eight classes, with a verification state (unverified, source verified, verified,
  disputed, rejected, superseded). The store is append-only: corrections create new versions with history, and
  rejections hold across re-extraction (`docs/EVIDENCE_STORE.md`).
- **Every citation** points at a hash-checked document segment (page, paragraph, slide or cell) and quotes it
  verbatim. Since M7, the quote must also *support* the claim. Negation, direction, another period, another
  company, and forward-looking text stated as fact are all caught (`docs/SEMANTIC_VALIDATION.md`).
- **Links:** derived values link to their inputs (`derived_from`). Contradictions link both sides.
- **Decision gates:** these turn open contradictions, missing critical information and unresolved high-severity
  findings into a capped recommendation, with plain-language reasons.
- **Provenance:** documents carry their provenance (company record, management narrative, presentation, third
  party). Research sources carry quality, licence, retrieval time and content hash.

## 6. Financial diligence capabilities

- **Ingestion:**
  - every fact keeps its sheet and cell;
  - units are scaled (lakh and crore);
  - currencies and fiscal years (April–March) are recognised;
  - forward-looking rows and conflicting duplicates are flagged;
  - unmapped labels go to the analyst, not to a guess.
- **Tax:**
  - revenue's GST treatment is read from the sheet, or attested by the analyst with a reason;
  - until then, revenue-based metrics are held back with the reason shown;
  - net revenue stated including GST is refused.
- **Engine** (deterministic; each result a `Calc` with formula and inputs):
  - growth;
  - CM1–CM3 by business model;
  - cohorts and LTV;
  - cash bridge and runway;
  - scenarios (bull, base, bear);
  - cap table;
  - waterfall;
  - exits;
  - IRR, XIRR and MOIC.
- **One path:** diligence uses the same normalised figures (M2). The IC report's calculations appendix lists every
  computed value with its inputs.
- **Shown on Tarangi:** growth 149%, repeat rate 28%, CM1 ₹73M, and a runway from monthly cash. A planted
  "15,000 Cr" figure and an inflated revenue claim were caught as contradictions, not used.

## 7. Research and consumer intelligence capabilities

- **Research:**
  - connectors: offline pack (development and test), web page (governed, off until approved), consumer
    intelligence (delegated). Four providers are listed honestly as not implemented;
  - every source in a register with provenance;
  - claims recorded as management claims, third-party claims or hypotheses, never as verified facts;
  - conflicts with current figures are detected;
  - budgets are refused before collection;
  - a page that cannot be fetched is logged with its reason, and the run says `partial` (M10).
- **Consumer intelligence:**
  - pipeline: collection, deduplication, pseudonymisation, coverage and a report;
  - the report states sample limits, and anecdotal support is labelled as such;
  - the collection policy is fixed: USD 15 global, 5 per company, 2 per collection, 25 records and USD 0.25 per run
    while terms are unverified; approvals are single use; an ambiguous paid start is never retried;
  - **only mock collection has run through the pipeline.**

## 8. Specialist agent workflows

- **Four specialists** each produce a versioned report from the diligence run and the deal's data:
  - Deal;
  - Financial;
  - Market Intelligence;
  - Consumer Intelligence.
- **Each report** has citations, a confidence grade with reasons, and a build log.
- **The Investment Analyst** synthesises the four and inherits their open critical points.
- **Review points** (for example a citation problem, a qualified claim or a missing source) must be resolved,
  accepted or reopened with a real reason. A bare "ok" is refused (Tarangi step 16).
- **Every agent** runs with a tool-call cap, a budget, durable checkpoints and a logged event per tool call (argument
  names only).
- **Today** the specialists run on the deterministic stand-in. Their live-model quality is unmeasured (§13).

## 9. IC report capabilities

- **Structure:**
  - 22 sections in the mandate's order, from the recommendation to the evidence and calculations appendices;
  - a section without evidence says what is missing and why it matters; nothing is padded;
  - projections and bull/base/bear cases come only from a recorded analyst scenario model.
- **Generators:**
  - **evidence-only** (no model): complete and accurate, but not narrative;
  - **model-written:** built and tested with a fake gateway; unavailable until live calls are approved.
- **Content checks:**
  - every citation in a section must support it;
  - figures from excluded documents are never used (M10).
- **Workflow:**
  - section edits are versioned and checked;
  - submission for IC review; approval or rejection by a Partner or Admin who did not submit it;
  - the deal stage follows the IC decision;
  - PDF and DOCX export.

## 10. Security and privacy assessment

From `docs/SECURITY_ASSESSMENT.md` (M9):

- **Findings:** 2 high (fixed), 5 medium (2 fixed, 1 hardened, 2 open with a plan), 6 low (4 fixed, 2 open).
- **Fixed:**
  - budgeted and ledgered v1 model calls;
  - restricted registration;
  - Partner-only decision record with server-set approvers;
  - login throttle with uniform timing;
  - fail-closed checks on environment, authentication and JWT algorithm;
  - password policy;
  - API docs hidden in production;
  - security headers;
  - a total request deadline in the fetcher (M10).
- **Open:**
  - refresh tokens in `localStorage` with no revocation;
  - no Content-Security-Policy yet;
  - authorisation uses the global role, not the workspace role;
  - the throttle is per process;
  - the legacy v1 upload has no page limit;
  - users can be hard-deleted;
  - requirements are not hash-pinned.
- **Privacy:**
  - consumer text is pseudonymised;
  - raw consumer data and live outputs are never committed;
  - deal data reaches a model provider only with `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` set.

None of the open items is acceptable for real deal data on a shared server. On a single encrypted machine for the
pilot, they are documented risks.

## 11. Full testing results (exact counts)

| Suite | Result | Build |
|---|---|---|
| Backend, full (PostgreSQL, separate worktree) | **1,528 passed, 0 failed, 7 skipped** in 29 min 20 s | `9b66fb0` |
| Backend, full, final code | **1,528 passed, 0 failed, 7 skipped** in 29 min 45 s | `24f58d1` |
| Earlier full run | 1,512 passed, **2 failed** (v1 contract goldens, fixed in `9b66fb0`), 7 skipped | `0abb24a` |
| Targeted, after each semantic correction | semantic, specialist, diligence, IC (including the IC AI evaluation), research and Indian-case suites: 138 passed | `5d354ee`, `ad6783a`, `180fd2f` |
| Targeted, after the IC review rules | IC, review, deal-stage, Indian case, research E2E, contract and sector-pack suites: 45 passed | `24f58d1` |
| Semantic labelled sets | DEV 42/42, HELDOUT 31/31, BLIND 24/24 with names; 0 false contradictions. **Honest estimate on unseen text: 0.875** (BLIND first run) | `3facb6c` |
| Browser (Playwright), CI configuration | smoke (2), workspace, deal-screens: 4 passed | `24f58d1` |
| Browser, on the local instance with an acceptance session | acceptance, research, specialists: 3 passed | `24f58d1` |
| Browser, IC review checks (scripts outside the repository) | generation refused while a version is under review, with the reason shown; Partner records the decision; analyst submits the new version; Partner approves it | `24f58d1` |
| Browser, not run | `gst_attestation`: needs an un-attested deal; its screen was not changed | — |
| Frontend | `tsc --noEmit` clean; `eslint` clean on changed files; production build succeeds (no frontend change since) | `3facb6c` |
| CI checks | production boundaries, runtime DDL, migration classification: OK; `alembic check`: no new operations | `3facb6c` |

The 7 skips are all in `test_ci_evidence_registry.py`. They need a local file of live consumer evidence, which is
never committed.

## 12. Synthetic acceptance results

| Case | Result | Notes |
|---|---|---|
| Brightleaf Oat Co. (fictional US snack brand) | **9/9 steps, 64/64 checks** on the final code (`24f58d1`) | `docs/acceptance/` |
| Tarangi Millet Foods (fictional Indian brand) | **20/20 steps, 60/60 checks** on the final code (`24f58d1`) | 5 broken scenarios: corrupt, executable and empty files; duplicate upload; cross-user access; prompt injection and faulty drafts; review point without a reason. `docs/acceptance/india/` |
| Research pipeline end to end | 4 tests | offline and loopback web runs; rejection; exclusion honoured in the IC report |
| UX sweep | 16 screens × 2 roles, about 800 controls, about 127 clicks, 0 errors | `docs/UX_REVIEW.md` |

**What was compared:** after the final re-run, the IC report's evidence appendix was compared statement by statement
with the committed one. That comparison, not the checks, found the three semantic-check errors. They are fixed, and
both reports now match.

## 13. Live validation status

| Item | Status |
|---|---|
| Live model calls | **None made.** The readiness check reports NOT READY (no price table, key or budget) by design. Plan and thresholds: `LIVE_MODEL_VALIDATION.md`. |
| Live web research | **None.** Tested on loopback only. Request A: `RESEARCH_PIPELINE.md` §4. |
| Live consumer collection | **None through the governed pipeline.** One earlier pilot (7 Reddit records, outside the pipeline) is not usable for market claims. Request B: `LIVE_COLLECTION_TEST_PLAN.md`. |
| Real-company data | **None used.** Retrospective validation is designed (`REAL_DEAL_VALIDATION.md`) and gated (A1–A3). |
| Semantic check on real text | Unmeasured; the synthetic sets were written by the rules' author. |

## 14. Known limitations

- Narrative analysis needs a live model. Without it, reports are evidence lists with gated conclusions.
- The semantic check is word-list based: no arithmetic paraphrase, pronoun resolution or long-range negation.
- Market-model driver sources are free text, not linked to document segments, so they stay unverified.
- Contribution margin is defined differently in diligence (one ratio) and in the engine (CM1–CM3).
- PDF figures still come from model extraction; the ledger covers spreadsheets only.
- Consumer sentiment is lexicon-based. The v2 analysis (triggers, repurchase) is not built.
- There is no budget screen. Spend is read from the ledgers by the operator.
- `closed` registration has no account-creation path; use `domain`.
- Portfolio and Memory are placeholders, and are labelled as such.
- The v1 screens (the Overview upload and decision log) coexist with v2. Each says what it is for.

## 15. Outstanding risks

| Risk | Effect | Mitigation in place / next step |
|---|---|---|
| Live-model quality is unknown | Specialist and report narrative may be weak or wrong | Deterministic validation caps every draft; live evaluation with thresholds declared in advance (A3 / M8) |
| Semantic-check errors on real text | Good analysis refused (as found here three times), or bad citations kept | Analyst review points; the Phase 2 comparison; compare outputs after every change |
| Token handling and global roles | A compromised browser or an over-broad role exposes deals | Single-machine pilot; the §3 plan of the security assessment before any shared deployment |
| No backups on a free database plan (hosted) | Data loss | Local-first; dump and restore rehearsed; paid plan before hosting (B2) |
| Spend | Unapproved cost | Budgets reserved before every call; caps; single-use approvals; live off by default |
| Scope pressure to use real data early | Confidential data on an unprepared machine | §4B gate and the stop rules in `PILOT_PROTOCOL.md` |

## 16. Deployment architecture recommendation

**Recommended: stay local-first for the pilot** (the owner's decision of 2026-12-06):

- one dedicated machine, with full-disk encryption;
- `scripts/apex_local.sh` running the API, the worker and the web app against local PostgreSQL;
- nightly `pg_dump` to an encrypted location, restored once per phase;
- accounts on `domain` registration, with the team in one workspace (`add_workspace_member.py`).

This avoids the hosted blockers while the product is validated.

**For a later hosted deployment**, use the cutover blueprint (API, worker, web app, managed PostgreSQL on a paid
plan with point-in-time recovery, the restricted runtime role, migrations through the gated workflow). First resolve:

- **B1:** a worker service in the active blueprint;
- **B2:** a paid database plan;
- **B3:** the model gateway configured;
- **B4:** owner-set registration domains, budget, CORS origin and JWT secret.

Then close at least security items 1–3 (cookie tokens, CSP, workspace roles).

## 17. Deployment and rollback instructions

- **Local:**
  - set up: `docs/LOCAL_SETUP.md`;
  - start and stop: `scripts/apex_local.sh start|stop`; check: `scripts/apex_local.sh preflight`;
  - back up with `pg_dump -Fc`; restore with `pg_restore` into a new database and point `DATABASE_URL` at it
    (rehearsed: identical counts and hashes).
- **Hosted:** `docs/DEPLOYMENT.md`:
  - §4: preflight (`python -m scripts.preflight_deploy --app-env <env> --env-file <file>`; offline; prints no
    values);
  - §5: deploy order (backup, migrate through the gated workflow, deploy the API and the worker, smoke test, form the
    team);
  - §6: rollback (redeploy the previous image; migrations downgrade one step at a time, rehearsed on empty and
    populated databases) and restore;
  - §7: monitoring.
- **Operators:** `docs/ADMIN_GUIDE.md`. **Analysts:** `docs/ANALYST_GUIDE.md`.

## 18. Cost estimates

| Item | Estimate | Basis |
|---|---|---|
| Local pilot infrastructure | No new spend: the team's own machine | local-first |
| Live model evaluation (M8 plan) | About **USD 25 worst case**, with a **USD 30** hard cap | 3 cases × 3 repeats. Worst case USD 2.78 per full case at an example price of USD 3 / 15 per million input / output tokens, from measured call and token volumes (`LIVE_MODEL_VALIDATION.md` §5). Real prices depend on the provider and model chosen. |
| Live model use per deal afterwards | About USD 3 worst case per full diligence and report cycle, at the same example prices | same measurement; capped per workspace per month |
| First live web research run (request A) | No fees | direct fetches of up to 5 pages |
| First consumer collection (request B) | at most **USD 0.05** | 10 records; inside the USD 0.25 pilot cap and the USD 15 ceiling |
| Hosted deployment | Not estimated | It depends on the plan the owner chooses (a paid database is required by B2); no prices were looked up for this report |

## 19. Exact Git commit history

**On the remote:** up to `2c1d723` (M3), pushed with earlier approvals.

**Local only, not pushed** (oldest first):

| Commit | Subject |
|---|---|
| `68146b9` | M4: 22-section IC report, calculations appendix, deal stage follows workflow, rendered memo |
| `ad6f506` | docs: M4 progress, acceptance re-run (9/9 steps, 64/64 checks), F3 and F5 resolved |
| `2d6d9f5` | M4 follow-up: TAM/SAM/SOM cite only their own inputs |
| `8e8a683` | M5: governed research tools (offline connector and synthetic data) |
| `8cb91d3` | M6: five specialists with schemas, citations, confidence, review points; bounded agent loop |
| `627c0d6` | M7: semantic claim-to-evidence validation |
| `ebfad5f` | M8: live-model readiness check and validation plan (no live calls) |
| `6dd277f` | M9: security and privacy review fixes |
| `0abb24a` | M11: fictional Indian consumer case with 20-step acceptance |
| `6827779` | M10: research pipeline end to end with mock collection |
| `8faa97b` | M12: deployment readiness docs, preflight and team tooling (no deploy) |
| `9c32480` | M13: pilot protocol |
| `9b66fb0` | Re-record the v1 contract goldens for the M9 security changes |
| `d4ef12f` | UX review: every visible action works or says why it is unavailable |
| `5d354ee` | Semantic check: a claim about "a competitor" is supported by a named competitor's figures |
| `ad6783a` | Semantic check: the competitor exception also covers multi-clause claims, never the company's own figures |
| `180fd2f` | Semantic check: hyphenated words count by their parts in the subject-shift test |
| `3facb6c` | docs: final acceptance re-run on the final build, semantic-check corrections recorded |
| `db7c81d` | IC review: only the latest report version can be submitted |
| `24f58d1` | IC report: no new version while the latest is under IC review |

Then `3f44688` adds this report and the final acceptance outputs, and the next commit records the final suite counts.

## 20. Approvals still required

Nothing below has been done. Each needs your explicit approval, and each approval is used once.

| # | Approval | Prepared in |
|---|---|---|
| 1 | **Push** the local commits in §19 to `claude/loving-albattani-irozvd` (no merge, release or deployment) | this report |
| 2 | **Live model evaluation:** provider and model, USD 30 cap, key via the secret store, deal-data flag for synthetic cases only, about 2 hours of blind scoring | `LIVE_MODEL_VALIDATION.md` §6 |
| 3 | **Live web research run** (request A): up to 5 public pages on hosts you choose, on a synthetic deal, no fees | `RESEARCH_PIPELINE.md` §4 |
| 4 | **Live consumer collection** (request B): one Reddit query, 10 records, at most USD 0.05 | `LIVE_COLLECTION_TEST_PLAN.md` |
| 5 | **Pilot Phase 1 start** (A0): who takes which role | `PILOT_PROTOCOL.md` §8 |
| 6 | **Real closed deals for retrospective validation** (A1), retention and backup location (A2), optional live model on them (A3) | `PILOT_PROTOCOL.md`, `REAL_DEAL_VALIDATION.md` |
| 7 | **Live deals** (A4–A6), after the §4B gate is built | `PILOT_PROTOCOL.md` |
| 8 | **Hosted deployment**, if ever wanted: B1–B4, a paid database plan, secrets, activation | `DEPLOYMENT.md` §1 |
| 9 | **Merges and releases:** none requested | — |

## Demonstration guide (about 30 minutes, verified functionality only)

**Before the session** (operator, 10 minutes):

1. Start the local instance: `scripts/apex_local.sh start`.
2. From `backend/`, load the fictional Indian case:
   `python -m scripts.acceptance_india --api http://127.0.0.1:8000 --out <dir> --raw <dir> --session <file>`.
   It ends with "20/20 steps, 60/60 checks" and the deal number.
3. Put a Partner account in the same workspace, using `add_workspace_member.py` then `set_user_role.py`.

Every step below was exercised by the acceptance scripts, the browser specs or the UX review. Use only the
**fictional** cases.

| # | Show | Where | Point to make |
|---|---|---|---|
| 1 | Sign in as the analyst; open the Tarangi deal | Deals | Each deal is visible only to its workspace; another user gets "not found" |
| 2 | Four documents with provenance; the three refused files and why | Data room | Bad files are refused with a reason; nothing is silently dropped |
| 3 | Revenue in ₹ lakh normalised; GST basis; unmapped "Orders" row | Financials | Every figure links to its cell; nothing is guessed |
| 4 | Growth, repeat rate, CM1 and runway, each with formula and inputs | Financials / Model inputs | The engine, not a model, computes the numbers |
| 5 | The diligence run: contradictions (revenue, repeat rate, market size) and gaps | Diligence & IC report | Contradictions are surfaced, not averaged away |
| 6 | The planted injection had no effect: the recommendation stays capped | Diligence & IC report | Model text cannot raise the recommendation |
| 7 | Bottom-up market model vs management's SAM; competitor register | Market | Every driver states its source; management TAM stays a claim |
| 8 | Consumer panel: Live marked unavailable; the mock run labelled synthetic | Diligence & IC report | Live collection needs approval; mock data is always labelled |
| 9 | Five specialist reports; resolve a review point (a bare "ok" is refused) | Diligence & IC report | Review points need a real reason |
| 10 | Risk register with the related-party risk | Risks | Rules suggest; the analyst owns |
| 11 | Evidence explorer: one claim, its class, quote and links | Evidence | Every statement says what it rests on |
| 12 | Generate the evidence-only IC report; scroll the 22 sections and the calculations appendix | Diligence & IC report | Missing sections say what is missing; "Further diligence" is explained |
| 13 | Export PDF and DOCX | Diligence & IC report | Ready to circulate, with the synthetic label |
| 14 | Wait until the new report has finished, then submit it for review; sign in as the Partner and approve | Diligence & IC report | Four eyes: the submitter cannot approve. While a report is under review, a new version cannot be generated, and the panel says why |
| 15 | As the analyst, Overview shows "Only a partner or an administrator can record the deal decision" | Overview | Decisions belong to Partners |

**Say plainly during the demo:**

- model-written analysis, live research and live collection are switched off pending approval;
- the numbers and verdicts shown are produced without a model;
- the cases are fictional.

**Do not demo:**

- the "Generate IC Report (LLM analysis)" button (unavailable);
- Portfolio and Memory (placeholders);
- any real company.

---

### Addendum: full suite on the final HEAD

At `24f58d1`, on PostgreSQL in a separate worktree: **1,528 passed, 0 failed, 7 skipped** in 29 min 45 s.

All 7 skips are in `tests/test_ci_evidence_registry.py`. They need the local live evidence file, which is never committed
because it holds raw consumer data. The count equals the `9b66fb0` run because the later changes added assertions to
existing tests rather than new tests.
