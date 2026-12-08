# Stage 7: real-world intelligence readiness — audit, architecture and roadmap

**Date:** 2026-12-08.

**Status:** audit only. No code was changed. No external call, live model or collection was made. No real company
data was used. **Awaiting approval before any implementation.**

**Method:**
- a read-only code audit of `backend/` (external integrations, diligence and agent runtime, finance, evidence, IC
  report);
- the results of Stages 4–6 (`docs/AI_EVALUATION.md`, `docs/CONSUMER_VALIDATION.md`, `docs/ACCEPTANCE.md`);
- the metadata (not the content) of the one local live-collection output file.

---

## 0. Bottom line

**What Apex can genuinely do today.** It is a well-governed **document-centred** diligence workbench. Given a data
room, it:
- extracts figures with cell- and quote-level provenance;
- validates every model statement against verbatim source text;
- computes metrics deterministically;
- finds contradictions between the deck and the records;
- caps the recommendation with explicit decision gates;
- produces a traceable IC report (PDF and DOCX) with a seven-class evidence vocabulary.

All of this is proven on synthetic data, with scripted model output.

**What is unproven.** Three things that make it a real-world intelligence platform:
1. **The quality of a real model's output.** No live LLM has ever run a diligence stage. Every stage in every test
   is a hard-coded draft for one fictional company.
2. **Collecting external intelligence.** Exactly one live external collection has ever succeeded: one Reddit
   Actor, 7 records, about 0.001 USD, from a script on 2026-12-06. It did not go through the governed pipeline into
   evidence. Nothing else external has ever returned live data.
3. **Independent research.** There is no source of independent market, competitor, company-registry or founder
   information at all. The agents cannot look anything up; they only read the data room.

**The shortest credible path** is not five new agents. It is:
- **(a)** prove one live model on synthetic data, then on one approved real deal;
- **(b)** take one Reddit collection through the governed path into evidence;
- **(c)** add a small, governed **research tool layer**: an independent-source document intake first, then
  web/registry lookups;
- **(d)** only then split the existing ten stages into five analyst roles that can call those tools.

Sections 5 and 6 give the stages, costs and approvals.

---

## 1. Capability audit

Statuses:
- **Proven-synthetic:** works end to end on synthetic data with scripted model output.
- **Proven-live:** has worked against a real external service.
- **Built-untested:** code exists, never exercised live.
- **Stub:** fabricated or configuration-only.
- **Absent:** no code.

| Area | What exists | Status | Notes |
|---|---|---|---|
| Deal, roles, review | Deals; Analyst/Partner/Admin roles; four-eyes IC approval; an override needs a rationale | Proven-synthetic | Browser-tested (Stage 6). Partner approval is tested in unit tests only. |
| Document ingestion | PDF/DOCX/PPTX/XLSX parsing; segments with integrity hashes; versions; duplicates; hybrid retrieval | Proven-synthetic | Never run on a real, messy data room: scanned PDFs, password-protected files, 200-page CIMs. |
| Financial extraction | Spreadsheet facts with `Sheet!cell` provenance; scale, currency, period and tax checks; analyst label mappings | Proven-synthetic | **Gap B1:** an analyst cannot state the GST treatment of revenue. PDF financial statements are not extracted into facts. Cap-table and cohort sheets are detected but deferred. |
| Finance engine | Unit economics (CM1–3), cohorts and LTV, cash bridge, runway, scenarios, cap table, waterfall, exits, IRR/XIRR/MOIC, market sizing | Proven-synthetic (reference tests) | **Fed by the analyst only.** Not wired into the diligence stages, which use a separate, simpler metric path (`diligence/financials.py`). Two calculation paths can disagree (acceptance F1). |
| Ten-stage diligence | One `StageEngine`; playbook-driven; one structured model call per stage; verbatim-quote, hash, number and relevance validation; deterministic metrics, conflicts, requirement gaps, rule risks, red-team objections; decision gates | Proven-synthetic | **Never run with a real model.** Only one playbook exists (consumer). The relevance screen is lexical, not entailment. |
| Evidence store | Append-only versioned statements; 7 classes (verified fact, management claim, third-party claim, analyst calculation, analyst interpretation, hypothesis, unavailable); verification states; analyst correction with audit | Proven-synthetic | The diligence layer has only 5 bases and **no third-party basis**: a third-party document counts as a data-room record until the evidence is projected into the store. |
| IC report | 16 sections; evidence-only deterministic generator; an LLM generator with citation, number and recommendation guards; PDF/DOCX/MD exports | Evidence-only: proven-synthetic. LLM generator: mock-evaluated (31/32) | No live model has generated a section. Citation *semantics* are not checked (case C4). |
| Market | Analyst bottom-up sizing; challenge of the claimed size; competitor register | Proven-synthetic | **Nothing is looked up.** Not read by the diligence market stage (acceptance F9). |
| Consumer intelligence | Apify discovery and collection orchestrator; 8 Actor adapters; ingestion, pseudonymisation, de-duplication; rule-based sentiment, themes and comparisons; coverage; report; bridge into diligence (capped at hypothesis, medium severity) and into the IC pack | Pipeline: proven-synthetic (36/38). Reddit Actor: proven-live **once**, outside the pipeline | See section 2. |
| Valuation | Post-money and ownership from sourced inputs; engines for cap table, exits and returns | Partial | No comparables or multiples, no term-sheet extraction, no fund-level returns. |
| Founder diligence | People named in data-room documents (bios are management claims) | Partial | No registry, litigation, reference or background checks. Requirement `founder_backgrounds_verified` can never be met. |
| Agent runtime | Durable Postgres job queue, leases, retries, checkpoints; per-agent tool allowlist; budgets; ledger | Proven-synthetic | **No tool-using loop:** the model never calls tools, and code calls the tools. There are no web or external tools. |
| LLM gateway | Anthropic, OpenAI and Gemini adapters; per-purpose routing; deal-data authorisation gate; budgets; content-free ledger | Built-untested | No recorded live call. `LLM_PRICES_JSON` is empty, so cost is unknown; with a cost limit set, unpriced calls are refused. |
| Legacy v1 reasoning engine | Multi-persona debate over v1 claims | Legacy | Not used by diligence. Candidate for removal from the navigation, not for reuse. |

---

## 2. Integration readiness matrix

The columns are cumulative: "tested live" means it has returned real data at least once.

| Integration | Implemented | Mock-tested | Tested live | In governed pipeline → evidence | Blocked by / incomplete |
|---|---|---|---|---|---|
| **Apify: Reddit** (`clearpath/reddit-search-scraper`) | Yes | Yes | **Once:** 7 records, script, 2026-12-06 | **No.** The pilot went to local files; no live item has reached `CIItem` or diligence. | Approval per run, from the script only. The API route never passes approvals. Pilot cap of 25 records / 0.25 USD until Reddit's terms are verified. |
| Apify: Google Search (discovery) | Yes | Yes | No | No | **Pricing not reviewed** → every live start is refused. Without it, live discovery finds no listings, so Amazon, YouTube and Instagram targets are never found. |
| Apify: Website crawler (discovery) | Yes | Yes | No | No | Pricing not reviewed (Apify showed no pricing model). |
| Apify: Amazon reviews | Yes | Yes | No | No | Pricing not reviewed; marketplace terms unverified; depends on discovery. |
| Apify: Instagram posts / comments | Yes | Yes | No | No | Pricing not reviewed; terms unverified. Comments on ads are excluded by policy. |
| Apify: YouTube comments | Yes | Yes | No | No | Pricing not reviewed; depends on discovery. |
| Apify: Google Maps reviews | Yes | Yes | No | No | **Blocked:** disabled, and outside the collection policy. |
| Flipkart, Nykaa, Myntra reviews | No | — | — | — | **Absent:** no Actor is configured. These are core Indian D2C channels. |
| Official APIs (YouTube Data, Reddit, Bluesky, Mastodon, HN, App Store, Meta/Google/Play for the company's own accounts) | Yes | Yes | No | Yes (to `CIItem`) | `CI_LIVE_COLLECTION=disabled`. They need keys or OAuth; the company-owned ones need the company's consent. Not one has been run live. |
| RSS / Google Alerts / Talkwalker feeds | Yes | Yes | No | Yes | `CI_LIVE_COLLECTION=disabled`. |
| CSV/JSON import, `.eml` alert upload | Yes | Yes | n/a (manual) | Yes | Usable today with files an analyst obtains. The social_searcher column preset is unverified. |
| IMAP mailbox polling | Yes | Yes | No | — | No caller outside tests. |
| Allowlisted web crawl (Scrapy/Playwright) | Yes | Yes | No | Yes | `CI_LIVE_COLLECTION=disabled`; per-domain approval. |
| LLM providers (Anthropic, OpenAI, Gemini) | Yes | Yes | **No recorded call** | n/a | Approval, a key, `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` per deal, and prices configured. |
| S3 storage | Yes | Partly | No | n/a | Local-first by design; not needed for the pilot. |
| News, LinkedIn, GitHub, regulatory | **Stub** (`core/connectors/mock_*`, fabricated) | — | — | — | Development demo only. They must never be confused with evidence. |
| Company registries (MCA, Tofler, Zauba), Tracxn, Crunchbase, market and financial data APIs, news APIs | **Absent** | — | — | — | No code. Licensing and terms decide feasibility. |

**Reliability questions you asked about:**
- **Pagination:** a truncation defect was fixed and verified against the mock (Stage 5, P1–P5). It was
  verified live only for one 7-record page, so multi-page live behaviour is unproven.
- **De-duplication:** verified on mock (D1–D5), including cross-platform copies. Known limits: identical short
  comments, and older items keeping the old hash.
- **Source attribution:** every item carries the Actor, run, dataset, link, a pseudonymous author key, the
  collection method and the verification status (V1–V5). In the IC report, consumer items are labelled
  `public_consumer`, low reliability, *hypothesis*.
- **Data quality:** sentiment and themes are lexicon rules, with no model. Sarcasm and complaints without cue
  words are missed. They are adequate for counting themes, not for nuanced positioning analysis.
- **Storage → evidence → report:** verified on mock (Stage 6, steps 6, 7 and 9). **Not verified with a single real
  record.**

**Documentation inconsistencies found** (the first was corrected in `READINESS.md` in M1; the second is still open):
- `READINESS.md` (B3) and `CONSUMER_VALIDATION.md` say live collection was "never verified". The Reddit Actor *was*
  run live once; the correct statement is "never run live through the governed pipeline".
- Prior pilot spend is recorded as 0.00799 USD in `collection_policy.py`, while the pilot's output file shows
  0.00099 USD for its run. The larger figure may include other, earlier calls; the difference is unexplained.

---

## 3. Agent architecture and capability gap analysis

### 3.1 What exists, precisely

- One `StageEngine` runs ten playbook-defined stages: intake, business_model, market, competition, commercial,
  financial, founders, risks, red_team, memo.
- Each stage:
  1. builds an evidence pack from the data room: hybrid search, up to 28 segments of 1,500 characters each;
  2. makes **one structured model call**, plus one schema-repair retry;
  3. runs deterministic validation and additions.
- Specialist agent identities exist (`diligence_<stage>`, with read-only tool allowlists), but the workflow calls
  them inline.
- The tools (`search_documents`, `get_segment`, `verify_quote`, `scan_documents`, …) are called **by code, never by
  the model**.

**What is strong and must be kept:**
- verbatim-quote and hash validation;
- the number gate;
- deterministic metrics;
- requirement gaps found by exhaustive scan;
- decision gates that only lower the recommendation;
- red-team objections, with deterministic ones added;
- append-only evidence;
- per-purpose model routing (the red team runs on a separate model).

### 3.2 What a real analyst does that Apex cannot

| Capability | Why it matters | Missing piece |
|---|---|---|
| Look things up | Independent corroboration is the core of diligence | A governed research-tool layer: approved sources, caching, provenance, cost metering, licence tags |
| Follow a lead iteratively | "Revenue jumped in Q3 → why → find the channel split" | A bounded tool loop: maximum steps, a budget, an allowlist, every step logged |
| Use the analyst's own work | Market models, adopted risks and corrected evidence should inform the agents | Stages read the finance engine, the market model and the corrected evidence store, not only raw documents |
| Distinguish third-party claims during analysis | A Nielsen-style report is not a management record | Add a `third_party` basis to the diligence layer, matching the evidence store |
| Handle more than one business model | SaaS and marketplaces fail the consumer playbook | Additional playbooks, later |

### 3.3 The five analyst agents: capabilities, tools, data and dependencies

Design principle:
- Each agent is a **role over existing stages plus specific new tools**, not a new pipeline.
- Each writes only through the existing validator into the evidence store.
- Each is evaluated on its own.

| Agent | Built on (reuse) | Data required | New tools needed | Outputs, with their classification | Depends on |
|---|---|---|---|---|---|
| **Deal Analyst** | `intake`, `business_model` and `founders` stages; profile and team screens | Deck, company narrative, founder bios, incorporation documents | **Registry lookup** (MCA company master data, directors, charges, filings) through a licensed or approved source; **founder background** (registry directorships, litigation search, an analyst-entered reference log); allowlisted web fetch of the company site | Company profile (fact from registry; claim from deck); founder history (third-party claim from registry; hypothesis from web); deal snapshot | Research-tool layer (R1); approval for each source |
| **Financial Analyst** | `commercial` and `financial` stages, **plus the finance engine** (currently analyst-only) | Management accounts (xlsx), audited statements (PDF), bank statements, MIS, cohort sheets, cap table, term sheet | **Fact bridge:** diligence reads `fin_facts` and engine calculations instead of re-extracting; **PDF statement extraction** into facts; **tax-treatment attestation** (B1); **cohort and cap-table sheet ingestion**; comparables entered by the analyst with a source | Reconstructed P&L, cash and unit economics (analyst calculation, with formula and cells); revenue-quality checks; scenarios and valuation (assumption-labelled) | B1; merging the two calculation paths |
| **Market Intelligence Analyst** | `market` and `competition` stages; market model; competitor register | Third-party reports supplied by DSGCP; public statistics; competitor sites; marketplace listings | **Independent-source intake:** upload with provenance `third_party` and a licence note (no new connector needed, so this comes first); **web search and fetch** (a reviewed Apify Google Search, or an approved search API); marketplace listing and price snapshots; diligence stages read the analyst's market model (F9) | Independent sizing (third-party claim or analyst calculation); claim-versus-independent reconciliation; competitor matrix with sources | R1; review of the search Actor's pricing |
| **Consumer Intelligence Analyst** | The consumer pipeline as built; its diligence bridge | Public reviews and discussion within the collection policy; company-provided exports (its own reviews, CSAT, support tickets) | Live-verified collectors (Reddit first, then Amazon and YouTube after pricing and terms review); **company-export import** (largely exists via CSV import); an optional **model-assisted theme and sarcasm pass**, labelled, over pseudonymised text only and only with approval | Sentiment and themes (hypothesis; sample sizes shown); complaint-versus-claim reconciliation (e.g. a "45% repeat" claim against reviews mentioning reorders); positioning against competitors | Live-collection approvals; terms verification per platform |
| **Investment Analyst** | `risks`, `red_team` and `memo` stages; decision gates; IC composer; risk register | All of the above, plus analyst-adopted risks and corrected evidence | Reads the evidence store **after analyst corrections** (today it reads stage outputs); scenario and valuation linkage to the thesis; a **counter-thesis on a separate model** (routing exists) with a required response per objection | Thesis and counter-thesis (interpretation); risk register; scenarios (assumption); recommendation (rules-capped); conditions; questions | All four agents above |

**What not to build.** Free-roaming autonomous agents with open web access. Every tool must:
- be on an allowlist;
- be metered against a budget;
- be cached, so the same lookup costs once;
- produce provenance that the existing validator can check.

---

## 4. Proposed real-company pilot

### 4.1 Selection and preconditions (all need your approval)

- **One closed deal**, invested or passed, not under negotiation, chosen by a Partner. It should be a consumer
  brand, because only the consumer playbook exists. Prefer one where DSGCP holds the original IC memo, so Apex can
  be scored against a known human judgement (`docs/REAL_DEAL_VALIDATION.md`).
- Written authorisation for:
  - using the deal's data locally;
  - which model provider may see which documents (`APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` set for that run
    only);
  - each live collection run.
- Sanitisation per `REAL_DEAL_VALIDATION.md` §3. Local-only storage. Nothing in Git.

### 4.2 Workflow and what each step must show

| # | Step | Uses | Acceptance criteria |
|---|---|---|---|
| 1 | Ingest data room | Existing ingestion | Every document `ready` or explicitly `failed` with a reason. Every financial value traceable to a cell or page. Unmapped labels and tax, scale and period issues listed. **≥ 95% of the P&L and balance-sheet lines in the management accounts captured exactly** (checked by hand against the source). |
| 2 | Financial reconstruction | Finance engine; B1 fix | P&L, unit economics and cash computed with formulas. Runway either computed from cash data or marked unavailable, never estimated. **Every figure that differs between deck and records is listed** (checked by hand by the deal analyst). |
| 3 | Public external intelligence | Reddit (governed path), plus whatever is approved; analyst-uploaded third-party reports | Every record carries its platform, link, run, collection method and pseudonymous author. Coverage lists every source as collected, blocked by policy, not found or inaccessible. Spend within the approval. **0 records from non-permitted sources.** |
| 4 | Consumer, competitor, market analysis | Consumer pipeline; market model; competitor register | Sample sizes shown, and anecdotal samples (< 30) flagged. Independent market size present, or marked unavailable. Each competitor carries its source. **A blind analyst rating of theme accuracy on 50 sampled records reaches ≥ 80%.** |
| 5 | Reconciliation | Contradiction engine; consumer bridge | Each management claim that is checkable against external data is listed as corroborated, contradicted or not checkable, with both sources cited. |
| 6 | Thesis and counter-thesis | Live model (approved), memo and red-team stages | Every statement validated (quote, number). **The analyst finds 0 fabricated citations in a 100% review of the memo's citations.** Every red-team objection has a response or is explicitly open. |
| 7 | IC report | Composer (LLM or evidence-only, as approved) | Every number traces to a fact, calculation or quote. The six classes are used correctly: fact, management claim, third-party claim, calculation, assumption, hypothesis. **Partner review rates ≥ 90% of section claims correctly classified.** The recommendation follows the rules, and any override is justified. |
| 8 | Comparison with the human memo | `validation/memo_compare.py` | Apex finds **≥ 80% of the material risks** in the original IC memo. Every material risk Apex raises that the memo missed is reviewed and recorded as valid or invalid. |

**Pilot pass:**
- every criterion is met;
- no confidential data leaves the machine except under the written provider authorisation;
- the total external spend is within the approved budget.

---

## 5. Prioritised implementation roadmap

Each stage is small, testable and separately approved. The order puts the cheapest unproven-to-proven steps
first.

| Stage | Scope | External activity | Rough size |
|---|---|---|---|
| **7.0 Housekeeping** | Investigate the 1 failing test from the current suite run before any push. Correct the documentation inconsistencies (§2). | None | Small |
| **7.1 Close known defects** | B1 tax-treatment attestation (needs your decision on who may attest). F9: the diligence market stage reads the analyst market model and closes the "independent source" gap when one exists. Add a `third_party` basis to the diligence layer. | None | Medium |
| **7.2 Live model on synthetic data** | Configure `LLM_PRICES_JSON` and a monthly cap. Run the protected live evaluation (31-case IC evaluation plus one full diligence run) on Brightleaf. Record the quality scorecard. | **Paid LLM calls on synthetic data** | Small code, needs approval |
| **7.3 One governed live collection** | Run the prepared Reddit test (`LIVE_COLLECTION_TEST_PLAN.md`) through the orchestrator into `CIItem` and the evidence store. Verify multi-page pagination live. | **About 0.05 USD of Apify** | Run only, needs approval |
| **7.4 Unify finance** | Diligence financial and commercial stages read `fin_facts` and engine calculations (one calculation path). PDF financial-statement extraction. Cohort and cap-table sheet ingestion. | None | Large |
| **7.5 Research-tool layer** | An allowlisted, metered, cached tool interface with provenance. First tool: **independent-source document intake** (third-party reports uploaded with a licence note). Second: an allowlisted web fetch (the existing crawler, per-domain approval). | Web fetch only after approval | Medium |
| **7.6 Bounded agent loop** | Let selected stages call read and research tools iteratively, with a step cap, a budget and full logging, still behind the validator. Split into the five analyst roles (§3.3). | Uses 7.2 and 7.5 | Large |
| **7.7 Discovery and more sources** | Pricing review for Google Search and YouTube (and Amazon, after terms). Approval-aware discovery, so live runs can find listings. Assess Flipkart and Nykaa feasibility. Registry data source: needs a licensing decision. | **Paid, per approval** | Medium |
| **7.8 Real-company pilot** | §4 on one approved closed deal. | **Paid LLM and collection, per approval** | Run plus review |

**Shortest credible path to a first real pilot:** 7.0 → 7.1 → 7.2 → 7.3 → a **reduced 7.8**. That pilot:
- uses the existing agents (no tool loop);
- uses analyst-uploaded third-party reports as the independent sources;
- uses Reddit as the only live consumer source.

It would prove the platform on real data with the least new code. Stages 7.4–7.7 then deepen it.

---

## 6. Risks, costs, permissions and approvals for live data

### 6.1 Costs (estimates; none incurred)

- **Apify Reddit:**
  - the reviewed ceilings are 0.003 USD per actor start and per scraped result, plus 0.0001 USD per dataset item;
  - the pilot's actual cost was about 0.001 USD for 7 records;
  - a 25-record governed run is at most about 0.08 USD;
  - the prepared test is capped at 0.05 USD.
- **Other Actors:** unknown until their pricing is reviewed. The configured per-run caps are 0.30–0.75 USD.
  Existing limits: 2 USD per collection, 5 USD per company, 15 USD globally.
- **LLM per diligence run** (token estimate only; the dollar cost needs prices in `LLM_PRICES_JSON`):
  - each stage prompt is at most about 28 × 1,500 characters ≈ 10–12k input tokens, with output capped at
    4,096 tokens;
  - so roughly 150k tokens per ten-stage run;
  - an LLM-generated IC report adds 16 section calls, roughly 100–200k tokens more;
  - a tool loop (7.6) multiplies this by its step cap, which is why it needs a budget.
- **Data licences** (registries, Tracxn/Crunchbase, market reports) are commercial decisions outside the code.

### 6.2 Risks

| Risk | Control in place | Residual |
|---|---|---|
| Confidential deal data sent to a model provider | Deal-data gate (default off); authorisation per deal; content-free ledger | Provider data-retention terms must be checked for the chosen provider and account tier |
| Unapproved or excess spend | Approvals per run, single-use and reserved; pricing check against the reviewed declaration; per-run, company and global ceilings; never retry an ambiguous start | Models without prices are refused only when a cost limit is set; set one |
| Platform terms violations | Collection policy (permitted sources only; no logins, private content or access bypass); `terms_verified` not yet true anywhere, so pilot caps apply | Each platform's terms need a human review before the caps are lifted |
| Personal data of consumers | Pseudonymised author keys; no handles stored in reports; data kept local | A retention and deletion policy for collected text is needed before scale |
| Fabricated or wrong model output | Quote, hash and number validation; recommendation gates; red team; four-eyes review | Citation semantics are not checked (C4); real-model error rates are unknown until 7.2 |
| Over-reliance on small consumer samples | Anecdotal flag below 30 records; consumer risks capped at hypothesis and medium severity | Analyst judgement |
| Demo stubs mistaken for real data | Demo connectors are development-only | Remove them from any build used on real deals |
| Inherited live credentials (found in Stage 6) | The mock worker and preflight refuse tokens and proxy mode | Live mode must be started deliberately, with its own checklist |

### 6.3 Approvals required (none is assumed)

1. **Push and test hygiene:** fix or explain the current failing test before pushing `9a221a2` and `52bf0cc`.
2. **The B1 design decision:** who may attest the GST treatment of revenue, and whether it needs four eyes.
3. **Live LLM on synthetic data (7.2):**
   - the provider and model;
   - a monthly cost cap;
   - the prices configuration.
4. **Live Reddit test (7.3):** run the prepared plan at 10 records and 0.05 USD, with a filled approval file and a
   credential in the operator's shell.
5. **Pricing and terms reviews (7.7):** each additional Actor, and each platform's terms.
6. **Research sources (7.5 and 7.7):**
   - each web domain on the allowlist;
   - any registry or data licence.
7. **The real-company pilot (7.8):**
   - the choice of deal;
   - local use of its data;
   - the provider authorisation per deal;
   - the live collection approvals;
   - Partner sign-off on the acceptance criteria in §4.
