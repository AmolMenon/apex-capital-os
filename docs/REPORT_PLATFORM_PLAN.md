# Apex: Investment Recommendation Report platform. Architecture gap assessment and phased plan

Status: **for review. No implementation has started.**
Branch context: `claude/cool-franklin-fot8zk-pilot` @ `7cf99cd`. Prepared 2026-12-06.

**Benchmark:**
- The DSGCP Pre-IC Investment Recommendation report supplied by DSG (confidential).
- It was used **only** for structure, depth and presentation.
- It is not stored in this repository, and none of its company facts, figures or conclusions are reproduced here or in any test.

---

## 1. What the benchmark actually requires

| Benchmark characteristic | Implication for Apex |
|---|---|
| About 70% of the content comes from **external research**: market history, sizing charts with named research sources, value-chain analysis, competitor tables (scale, margins, stores, capital raised), international and Indian case studies with multi-year financials, transaction and public comparables, a cost-curve and unit-economics appendix | The research engine and structured comparables data are most of the product. The data room alone cannot produce this report. |
| **Analyst inputs that cannot be derived**: round construct, pre-money rationale, cap table, scenario assumptions, an extensive reference-call programme, primary consumer interviews | Apex needs first-class analyst-input objects (terms, cap table, scenarios, interview and reference-call notes), not just document upload. |
| **Deterministic exhibits**: cap table, dilution, projected P&L with CM1/CM2/EBITDA, comparable means and medians, scenario MOIC | These are calculation engines, testable without any LLM. |
| **Presentation**: cover, contents, running header and page numbers, a sidebar panel of deal facts, numbered tables and charts with source lines, appendices | A real document compiler (HTML → PDF and DOCX), not markdown. |
| Length follows the evidence: an early-stage company gets thin historical financials and heavy market and comparables work | Sections are built from available evidence. Unsupported sections are stated as gaps, not padded. |

**Where the benchmark is weaker than what was requested**, and where Apex can exceed it:
- citations are sparse outside the charts;
- risks have narrative mitigations but no probability, impact or residual rating;
- there is IRR-free MOIC only;
- management projections are presented without sensitivity;
- there is no explicit separation of verified facts from claims.

Apex's evidence discipline is already stronger than the benchmark's. The gap is **breadth, depth and presentation**.

## 2. Current architecture: what can be reused

| Component | Status | Reuse |
|---|---|---|
| `docintel`: PDF, DOCX, PPTX and XLSX parsing; hashed, versioned segments; provenance at upload; hybrid search; quote verification | Works. Limits: **no OCR** (scanned PDFs are listed as having no text); charts and images are not read; the embedder is a local hashing scheme, so search is effectively lexical | **Reuse.** Add OCR (local), table extraction and exhaustive search for gap checks |
| `agent_runtime`: durable jobs, leases, retries, cancellation, tool registry, worker | Works | **Reuse** as the orchestrator for workstreams |
| `llm_gateway`: routing by purpose, budgets, cost ledger, test and live mode | Works; live use is untested | **Reuse** for extraction, drafting and the red team (live needs approval) |
| `diligence`: validator (citations, numbers, labels, downgrades), relevance screen, figure checks, `financials.py` (Decimal metrics, conflicts), playbook JSON, red-team stage, recommendation cap, run state and append-only events | Works; product gaps listed in the audit | **Reuse the validator, figures and financial core.** Replace the linear 10-stage flow with a workstream graph. Replace the cap with a decision engine. Replace `memo.py` with the report compiler |
| `consumer_intel`: connectors, ingestion policy (SSRF, robots, rate limits, secrets guard), manual import, Apify (inactive), rule-based analysis, evidence-pack bridge | Works on synthetic data | **Reuse** as the consumer workstream. The policy fetcher becomes the base of the **research web fetcher** |
| `evaluation`: synthetic data rooms with ground truth, fabrication injector, scorecard | Works with the stand-in | **Extend** to "gold" synthetic deals with expected reports |
| Frontend diligence workspace | Minimal | **Replace** with the analyst workspace (§5.9) |
| v1 `reasoning_engine`, v1 claims and documents panels | Legacy | Freeze and hide from the pilot UI; do not extend |

## 3. Gap assessment against the requested report (sections A–L)

Legend: ✅ exists · ◐ partial · ✗ missing. **Needs** shows what full quality requires: **L** = live LLM, **W** = external web (free), **P** = paid data, **A** = analyst input.

| Section | State | Missing capability | Needs |
|---|---|---|---|
| A. Executive summary | ◐ rationale, two thesis bullets, conditions | Thesis pillars (why company, market, now); highlights; top 5 risks; structured summary tables | L (drafting) |
| B. Structure and returns | ✗ only round size and pre-money as figures | Term and instrument model; cap table engine (pre/post, ESOP, dilution); valuation methodology; comparables; follow-ons; exit and returns (MOIC, IRR) | A (terms, cap table, scenarios), P/W (comparables) |
| C. Business overview | ◐ profile fields, business-model findings | History and milestones; product portfolio and price architecture; channels; CAC model; supply chain; strengths and weaknesses | L, W (website and catalogue) |
| D. Market and competition | ◐ TAM/SAM as stated by sources; competitor names | Value chain; **bottom-up sizing calculator**; historical and forecast series; price-band analysis; competitor benchmark tables; positioning maps; barriers and commoditisation | W, P (industry reports), A (uploads), L |
| E/F. International and Indian case studies | ✗ | Case-study entities with financial time series, funding and exits, lessons | W (filings, news), P (funding DBs), L |
| G. Consumer | ◐ lexicon analysis of public comments | Personas, motivations, discovery, pricing sensitivity, satisfaction, e-commerce reviews, campaigns; interview and survey ingestion; a **hypothesis layer**; sampling statements | A (interviews, surveys), P (review scraping via Apify), L |
| H. Financials and unit economics | ◐ annual metrics, conflicts, (mislabelled) LTV | Reconstruction from ledgers; channel, product and geography splits; CM1/CM2/CM3; cohorts; EBITDA; working capital; inventory turns and ageing; burn, runway, break-even; reconciliation; revenue quality; concentration; projection review and sensitivity | Mostly deterministic; A (data room depth) |
| I. Founders and management | ◐ (fails on retrieval) | Track record, previous ventures and outcomes, team map, hiring gaps, governance, key-person risk, interview and reference-call questions, verified vs claimed | W (public records), A (reference calls), L |
| J. Risks and mitigation | ◐ register with severity and likelihood | Full taxonomy; impact; existing mitigation (never invented); residual risk; diligence questions per risk; risk matrix | Mostly deterministic and L |
| K. Exit analysis | ✗ | Acquirer list; transaction and public comparables; multiples; time to exit; bear/base/bull; dilution path; gross and net MOIC; IRR; sensitivity | A (scenario inputs), P/W (comparables) |
| L. Appendices | ◐ sources list | Models, sizing calculations, benchmarking tables, source register, reference calls done and outstanding, information-request list | Deterministic once the data exists |
| §2 Sector playbooks | ◐ one `consumer.json` | 10 composable sector overlays; business-model classification | A (DSG review of content), L (classification assist) |
| §3 Research engine | ✗ (only the consumer collector) | Research planner, source connectors, snapshot store, research log, external-source register | W, P, L |
| §4 Report design | ✗ markdown only | Report model, HTML/PDF and DOCX renderers, charts, design system | Local only (Chromium is already present) |
| §5 Completeness | ◐ playbook "required" gaps | Question bank, coverage matrix, materiality, workstream completion, completeness label, ranked requests | Deterministic |
| §6 Decision engine | ◐ non-cumulative cap | Gates, thesis pillars with "must be true", red team per pillar, the six explanations | Deterministic + L |

## 4. Design principles (non-negotiable)

1. **Assertion-first.** Every sentence, number and chart point in the report is rendered from a stored *assertion* with an epistemic class and sources, or is explicitly marked as analyst-written. The renderer cannot introduce numbers.
2. **Seven epistemic classes** on every assertion:
   - verified fact;
   - management claim;
   - third-party claim;
   - analyst calculation (formula and inputs);
   - analyst interpretation;
   - hypothesis;
   - unavailable.
3. **Calculations are code, not prose.** Cap tables, returns, sizing, comparables statistics and financial metrics are deterministic engines with editable inputs and an audit trail.
4. **Research honesty.** Every attempted research task is logged with its outcome: found, not found, blocked or paywalled. The report states what was and was not researched. No source is cited unless it was stored with a URL or document hash, a retrieval date and a publication date.
5. **Completeness before conviction.** The decision engine cannot produce *Invest* while material workstreams are unresolved.
6. **Depth follows evidence.** Section length is a function of supported assertions. There is no page target.
7. **Local and offline by default.** Every external capability is a gated connector, disabled until approved.

## 5. Target architecture

```
           ┌────────────────────────── Analyst workspace (UI) ──────────────────────────┐
           │ coverage matrix · assertion review · terms/cap table/scenario editors ·     │
           │ research queue · interviews & reference calls · report preview/export      │
           └──────────────────────────────────────┬─────────────────────────────────────┘
                                                  │
 Sources ───► Evidence layer ───► Assertion & entity store ◄──► Workstream graph (agent_runtime)
 data room     docintel + OCR      (7 epistemic classes,          company · founders · market ·
 analyst docs  + snapshots of      sources, conflicts,            competition · case studies ·
 web snapshots   web sources       materiality)                   consumer · financials · unit
 imports (CSV)                         ▲   │                      economics · deal & returns ·
 interviews                            │   ▼                      exit · risks · red team
                          Deterministic engines              Coverage & completeness engine
                          financials · cap table · returns   (playbook question bank × evidence)
                          · sizing · comps statistics                     │
                                                  ▼                       ▼
                                         Decision engine ──► Report model (JSON) ──► HTML ► PDF (Chromium)
                                                                                └──► DOCX (python-docx)
```

### 5.1 Evidence layer (extend `docintel`)
- **New source kinds**, each with provenance class, publisher, publication date, retrieval date, URL or hash:
  - web snapshot;
  - analyst upload (industry report, filing, broker note);
  - structured import (comparables CSV, funding CSV);
  - interview note;
  - reference-call note;
  - analyst note.
- **Local OCR** (Tesseract) for scanned PDFs and decks, and PDF table extraction. Chart *images* are stored and cited as images; reading values from them needs a vision model (L).
- **Exhaustive search** for gap checks: before a required item is declared missing, every segment of the relevant documents is scanned. The result says "not found in N documents", never just "not retrieved".

### 5.2 Assertion and entity store (new; replaces stage-local outputs as the system of record)
- **Assertion:**
  - `id`, `subject` (entity), `predicate` / `metric`, `value`, `unit`, `period`, `currency`, `class` (the seven), `sources[]`, `as_of`;
  - `conflicts[]`, `materiality`, `workstream`, `created_by` (model / rule / analyst), `review_state` (proposed / accepted / rejected / edited).
- **Entities:**
  - company, person, product/SKU, price point, channel;
  - competitor, case-study company, transaction (funding / M&A), comparable (metrics with a date);
  - market datum (geography, segment, year, kind = historical / forecast);
  - consumer signal, interview, reference call;
  - risk, thesis pillar, information request, research task.
- Additive migrations only. The existing `diligence_stage_results` stay readable, and old runs remain renderable.

### 5.3 Sector playbooks (extend `diligence/playbooks`)
- Composable: a `base_consumer` playbook plus overlays:
  - beauty and personal care;
  - food and beverage;
  - fashion and apparel;
  - jewellery and lifestyle;
  - pet care;
  - consumer electronics;
  - health and wellness;
  - consumer tech and marketplaces;
  - home and personal products;
  - other.
- Each defines:
  - the **question bank**, the rows of the coverage matrix, with required/optional status and materiality;
  - metric definitions and sector KPIs, e.g. store economics, DIO, inventory turns, ROAS, revenue per sq ft;
  - required documents;
  - a regulatory checklist (as questions to verify, never asserted as fact);
  - the risk taxonomy;
  - comparables selection criteria and the valuation multiples to use.
- **Business-model classification:** rules over the evidence (channels, product type, revenue model) propose overlays, and the analyst confirms them. An LLM assist is optional and gated.
- Playbook *content* (KPIs, regulatory items) needs DSG review before it is trusted.

### 5.4 Workstream graph (replaces the linear 10 stages)
- Workstreams run as dependent jobs on `agent_runtime`.
- Each reads the assertion store, writes **proposed** assertions through the existing validator, and updates coverage.
- The red team runs per thesis pillar, with an evidence pack that prioritises evidence the pillar did not use.
- Re-running one workstream after new evidence arrives does not re-run everything.

### 5.5 Deterministic engines (no LLM; the highest value per unit of effort)

**Financials:**
- reconstruction from P&L, ledgers and order exports;
- splits by channel, product and geography;
- CM1, CM2 and CM3 as defined per playbook;
- EBITDA;
- working capital, DIO, DSO and DPO, inventory turns and ageing;
- burn, runway and break-even;
- cohort retention, where order-level data exists;
- reconciliation: GP = revenue − COGS; net-income bridge with unexplained remainder;
- revenue quality and concentration;
- review of management projections, with sensitivity.

**LTV:**
- shown only with an explicit retention basis;
- otherwise labelled "in-period gross profit per customer".

**Deal and returns:**
- instruments (equity, CCPS, SAFE/convertible notes as inputs);
- pre- and post-money, option-pool shuffle, dilution;
- round construct;
- future-round dilution path;
- exit waterfall (liquidation preference as an input);
- gross and net MOIC, IRR;
- bear/base/bull scenarios and a 2-way sensitivity grid.

All inputs are editable and tagged as analyst inputs.

**Market sizing:**
- formula trees (e.g. households × penetration × frequency × price);
- each leaf is either a sourced assertion or a flagged assumption;
- top-down and bottom-up side by side, with the variance shown.

**Comparables:**
- tables with dates and sources;
- mean and median, with recorded exclusions;
- multiple selection per playbook.

### 5.6 Research engine
- **Planner:** turns open coverage questions into research tasks (query, target source types, priority).
- **Connectors** (all gated; each records its outcome in the research log):

| Connector | Cost | Status in plan |
|---|---|---|
| Analyst uploads (industry reports, filings, broker notes) | free | build first |
| Structured import (comparables, funding, transactions as CSV) | free | build first |
| Interview and reference-call notes (templates, question bank from playbook) | free | build first |
| Company website and catalogue snapshot (policy fetcher, allowlisted domains) | free, external request | build; **live use needs approval** |
| Competitor websites and pricing | free, external request | same |
| News via RSS / official feeds | free, external request | same |
| SEC EDGAR filings (international comparables) | free API, external request | build; approval |
| BSE/NSE annual reports (Indian listed comparables) | free PDFs, external request | build; approval |
| MCA (Indian private-company) filings | paid per document / via paid aggregators | analyst upload only |
| Tracxn / Crunchbase / PitchBook / Venture Intelligence | paid | CSV import only, unless separately approved |
| Industry reports (Redseer, EY, Euromonitor, Statista) | paid | analyst upload only |
| E-commerce reviews / social at scale | Apify (USD 15 cap) | existing inactive integration; separate approval |
| Web search API | usually paid | not in plan without approval |

- **Snapshot store:** fetched pages are stored as text with URL, hash, retrieval time and detected publication date, so citations survive link rot.

### 5.7 Coverage and completeness engine
- **Matrix** = the playbook question bank × the assertion store. Each row holds:
  - required/optional;
  - evidence available;
  - sources;
  - verification status;
  - analysis completed;
  - outstanding items;
  - materiality;
  - impact on the recommendation.
- **Detectors:**
  - missing documents and financials;
  - unverified founder claims;
  - assumption-only market inputs;
  - conflicts;
  - unanswered questions;
  - incomplete research tasks;
  - blocked or paywalled sources.
- **Deal status:** *Incomplete* whenever any material workstream is unresolved.
- **Ranked information-request list:** materiality × decision impact × effort; deduplicated; addressed to the company, the analyst or an expert.

### 5.8 Decision engine
- **Thesis pillars**, each with "what must be true" assertions and their status. The red team must challenge every pillar.
- **Gates:**
  - unresolved material workstream → *Further diligence required*;
  - critical risk with evidence → *Pass* candidate;
  - unresolved conflicts on core figures → mandatory conditions;
  - severity accumulates.
- The model's proposal can only be **lowered** by the gates, never raised.
- **Outputs:** why invest; why not; what must be true; failure modes; evidence that would change the recommendation; conditions precedent.
- Conviction follows coverage and open issues.

### 5.9 Report compiler
- **Report model (JSON):** sections, then blocks:
  - paragraph, with assertion references for footnotes;
  - table (typed cells, units, sources);
  - chart spec;
  - callout;
  - risk matrix;
  - deal-facts sidebar;
  - exhibit numbering.
- **HTML + print CSS → PDF** through the locally installed headless Chromium:
  - cover;
  - contents with page numbers;
  - running headers and footers;
  - sidebar deal panel;
  - page-break control;
  - clickable footnotes and source register.
- **DOCX** through `python-docx`: native, editable tables; charts as images; numbered references (footnotes need low-level XML, which is planned).
- **Charts** rendered locally (matplotlib, a new free dependency, licence check pending), with consistent house styling: bar/line series, stacked shares, positioning bubble maps, price-band heatmaps, risk matrix.
- **Narrative:**
  - *offline mode*: deterministic, plain sentences generated from assertions (usable but dry);
  - *live mode* (approval): an LLM drafts **only from assertion IDs**, and the existing validator rejects any number or claim without support.
- **House style:** DSGCP-like layout (cover, red section headings, a page-number header), implemented as a template, **without** copying any benchmark content.

### 5.10 Analyst workspace (UI)
- **Deal header:** stage, completeness, recommendation, critical issues.
- **Tabs:**
  - Coverage;
  - Evidence;
  - Assertions (accept / reject / edit);
  - Financials;
  - Market and competition;
  - Consumer;
  - Deal and returns (cap table and scenario editors);
  - Risks;
  - Research queue;
  - Interviews and calls;
  - Report (preview, export PDF/DOCX, version diff, sign-off).

### 5.11 Evaluation
- **3–5 synthetic "gold" deals** with fictional companies only, in different sectors, with different expected outcomes (clear Pass, clean Invest, Incomplete). Each comes with synthetic industry reports, comparables CSVs and interview notes.
- **Automatic checks:**
  - no unsupported numbers;
  - calculation correctness;
  - coverage and gap correctness, including not-found vs not-retrieved;
  - decision correctness;
  - structural parity with the benchmark checklist (sections, exhibit types; no content).
- **Human rubric review** by DSG analysts of the rendered reports.

## 6. Phased implementation plan

Each phase ends with tests, CI and a stop for review. No merges, deploys or live activations happen without approval. Sizes are relative: S < M < L.

| Phase | Scope | Size | Live LLM / web / paid? | Visible outcome |
|---|---|---|---|---|
| **0. Correctness fixes** (from the product audit) | Cumulative decision gates; not-found vs not-retrieved; consumer-to-company reconciliation; consumer proportionality and polarity; honest LTV naming | M | none | The current memo stops being lenient or misleading |
| **1. Assertion store + coverage engine** | Assertion model with 7 classes; entity tables; external-source register; question bank for `base_consumer`; coverage matrix; completeness label; ranked request list; adapter from the current stage outputs | L | none | Coverage matrix and request list for the synthetic deal |
| **2. Deterministic engines** | Financial reconstruction and reconciliation, CM levels, working capital, runway and break-even, cohorts; cap table, dilution, ESOP; returns (MOIC, IRR, scenarios, sensitivity); sizing calculator; comparables statistics; analyst-input objects (terms, cap table, scenarios) | L | none | Sections B, H, K and the appendices populated with correct numbers on synthetic data |
| **3. Report compiler v1** | Report model; HTML/PDF via Chromium; DOCX; charts; design system; footnotes and source register; offline narrative from assertions; unsupported sections rendered as explicit gaps | L | none (new local dependencies: matplotlib, Jinja2; licence review) | First **full-structure A–L report**, PDF and DOCX, for a synthetic deal |
| **4. Gold synthetic deals + evaluation v2** | 3–5 fictional deals across sectors and outcomes, with synthetic research material; benchmark-structure checklist; regression gates | M | none | Measurable quality bar before any LLM work |
| **5. Sector playbooks + classification** | 10 overlays (question banks, KPIs, regulatory checklists, risk taxonomies, comparables criteria); rule-based classifier with analyst confirmation | L | DSG content review | Sector-specific coverage and KPIs |
| **6. Research engine (offline-capable)** | Planner; research log; analyst upload, CSV import and interview/reference-call connectors; snapshot store; web, EDGAR and BSE/NSE connectors **built but disabled** | L | none to build; **W approval** to activate each connector | Research-gap section; case-study and comparables tables from imported data |
| **7. Decision engine + red team per pillar** | Thesis pillars, must-be-true, gates, the six explanations, pillar-level red team, residual risk | M | none to build (rules); L for quality | Recommendation section matching §6 of the brief |
| **8. Analyst workspace** | The UI in §5.10, including scenario editors and report export | L | none | Analysts can drive and sign off a report |
| **9. Live LLM integration** (separate approval) | Section-drafting prompts tied to assertion IDs; extraction from unstructured sources; classification assist; live evaluation on the gold deals; cost per report measured | M | **L approval and budget** | Readable, benchmark-grade prose; measured hallucination and quality |
| **10. Consumer workstream expansion** | Personas, motivations, discovery, pricing sensitivity from interviews and surveys; hypothesis layer; review ingestion via the existing gated Apify path | M | A; **P approval** (Apify) for reviews | Section G at benchmark depth |
| **11. Live research pilot** (separate approval) | Activate approved free connectors on one synthetic-safe target (a public company) to test fetch, snapshot and citation end to end | S | **W approval** | Proof that external research is cited correctly |

**Recommended order:** 0 → 1 → 2 → 3 → 4, then 5, 6, 7 and 8 (can overlap), then 9, 10 and 11 once approved.

Phases 0–4 need no LLM, no network and no spend. They produce a full-structure, correctly calculated, honestly gapped report on synthetic data, with the prose still plain.

## 7. Functions that need external access, live LLMs or paid services

| Function | Live LLM | External web (free) | Paid | Analyst / DSG |
|---|---|---|---|---|
| Narrative drafting at benchmark quality | ● | | | review |
| Extraction from long unstructured sources (reports, transcripts) | ● | | | review |
| Reading values from chart images | ● (vision) | | | |
| Company website and catalogue, competitor pricing, news | | ● | | allowlist approval |
| International public comparables (EDGAR) | | ● | | |
| Indian listed comparables (exchange filings) | | ● | | |
| Indian private-company financials (MCA) | | | ● (or analyst upload) | upload |
| Funding and transaction databases | | | ● (or CSV import) | import |
| Industry and market reports | | | ● (or analyst upload) | upload |
| E-commerce reviews and social at scale | | | ● Apify (USD 15 cap) | two-person Actor approval |
| Reference calls, consumer interviews, terms, cap table, scenarios | | | | ● always |
| Sector playbook content (KPIs, regulation) | optional | optional | | ● DSG review |

## 8. Honest expectations

- **Without live LLMs, web access and analyst inputs, Apex cannot reach benchmark depth.**
  - Phases 0–8 build all the machinery and produce correct, well-structured, honestly gapped reports.
  - Benchmark-level prose and research breadth depend on Phases 9–11 and on analysts supplying reports, terms and call notes.
- **Apex will be an analyst copilot, not a replacement** for reference calls, founder meetings and IC judgement. The benchmark itself reflects an extensive expert-call programme and analyst conviction.
- **Development data stays fictional.** Case studies and comparables in tests use invented companies, so no unverified "facts" about real companies enter the codebase. Real-company research happens only through cited, live sources after approval.

## 9. Decisions requested

1. Approve the target architecture (§5), especially:
   - the assertion store becoming the system of record;
   - the workstream graph replacing the linear stages.
2. Approve Phases 0–4 for implementation (no LLM, no network, no spend).
3. New local dependencies for Phase 3: matplotlib, Jinja2, Tesseract OCR (system package), optionally pdfplumber. Licence review to follow.
4. Who at DSG reviews the sector playbook content (Phase 5) and the report house style.
5. Later, separately: live LLM budget (Phase 9), connector allowlist (Phase 11), Apify activation (Phase 10).
