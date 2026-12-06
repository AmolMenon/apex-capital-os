# Delivery sprint: autonomous consumer intelligence and IC report generator — results

**Branch:** `claude/cool-franklin-fot8zk-pilot`. Not merged, not deployed.

**Data and services:**
- Synthetic data only: the fictional Brightleaf Oat Co. data room, plus a mock Apify transport whose records are labelled synthetic.
- No live Apify call. `api.apify.com` is unreachable from the build environment, and no token is present.
- No live LLM call and no external spending.

**Results:** every figure in §11 comes from an actual run.

## 0. Commits

| Commit | Content |
|---|---|
| `3630375` | Apify consumer discovery: client, registry, adapters, discovery, orchestration, report, API, live-test CLI |
| `379fcd8` | IC report generator |
| `77657f8` | UI panels, financial-ingest button, valuation calculations, E2E demo and artefacts |
| `3af06fe` | Boundary-guard declaration and defence in depth; docs (**final code commit**) |

## 1. Status at a glance

| Capability | Implemented | Locally tested (real services) | Mock-tested | Live-tested |
|---|---|---|---|---|
| Apify API client: auth, start run, poll, abort, paginated dataset, retries, contract checks | yes | — | yes | **no** (needs your token) |
| Actor registry (configurable IDs) + input builders + source adapters | yes | — | yes | **no**: output schemas unverified |
| Autonomous discovery: search, website, Instagram posts, products, profiles, listings, competitors | yes | yes (mock transport through the running API) | yes | **no** |
| Collection orchestration: limits, spend caps, concurrency, retries, partial results, cancel, re-run | yes | yes (mock) | yes | **no** |
| Normalisation, de-duplication, analysis (existing pipeline and ci-rules-2) | yes | yes | yes | n/a |
| Consumer Intelligence Report (25 sections), PDF/DOCX/Markdown export | yes | yes | yes | n/a |
| Guarded live-test command (`scripts/apify_live_test.py`) | yes | guards tested (refusals) | — | **no** |
| IC report generator: evidence-only mode (deterministic) | yes | yes | yes | n/a |
| IC report generator: LLM mode via the existing gateway | yes | failure path only (no model configured) | yes (fake gateway) | **no** (needs approved model use) |
| Section regeneration, analyst edits, version history, evidence inspection | yes | yes | yes | n/a |
| PDF/DOCX export (python-docx, PyMuPDF; no new dependencies) | yes | yes | yes | n/a |
| UI: discovery panel, review database, IC report panel, financial-ingest button | yes | yes (screenshots) | — | n/a |

**Not implemented:**
- Flipkart, Nykaa and Facebook collection: no Actor is configured; these are recorded as `unavailable`.
- Comments on paid Instagram ads: not publicly accessible.
- On-site review widgets on brand websites.
- Model-based sentiment.
- Valuation beyond post-money and round ownership. Dilution, MOIC and IRR await the Phase 2 returns engine.

## 2. Consumer intelligence architecture

```
UI "DISCOVER CONSUMER REVIEWS"  ->  POST /api/v2/decisions/{id}/consumer-discovery/runs
  orchestrator.create_run        validate inputs + limits; live mode: APIFY_API_TOKEN present AND spend confirmed
                                 (else status blocked_config, no network call); company spend cap
  runner (in-process pool)       execute off the request thread
  Executor.execute
    1 discovery jobs             Apify google_search (brand/product/marketplace/social/"vs" queries) + website crawler
    2 discover()                 official site, product pages/names, aliases, social profiles, marketplace listings
                                 (ASIN), Reddit threads, YouTube videos, review sites, competitors (confirmed/suggested)
    3 instagram_posts            public posts on the discovered profile
    4 plan()                     category-relevant sources within limits; unavailable sources recorded with the reason
    5 collection jobs            <= max_concurrent_runs in flight; maxItems/timeout/maxTotalChargeUsd sent to Apify;
                                 spend reserved before start; local runtime abort; retry on FAILED; partial datasets kept
    6 adapters -> pipeline       source-specific normalisers -> RawItem -> validation, term matching, pseudonymised
                                 authors, idempotent insert, cross-source duplicate linking -> ci_items + ci_review_meta
    7 analysis                   ci-rules-2 (sentiment, aspects, intent, repurchase, switching, competitor mentions)
  report.build                   25 sections, category theme taxonomy, every finding with counts, platforms, verbatims, links
```

**Tables** (migration `l8a9b0c1d2e3`, additive):

| Table | Holds | Write rules |
|---|---|---|
| `ci_discovery_runs` | One run per discovery request | Status updates allowed; no delete |
| `ci_collection_jobs` | One job per source | Status updates allowed; no delete |
| `ci_review_meta` | Review fields beside the original text in `ci_items` | Append-only |
| `ic_reports` | One row per report version | Status updates allowed; no delete |
| `ic_report_sections` | One row per section version | Append-only |

**Mode separation:**

| Record | Field | Values |
|---|---|---|
| Run and job | `mode` | `live` or `mock` |
| Job | `status` | `succeeded` / `partial` / `failed` / `unavailable` / `skipped` / `blocked_budget` / `cancelled` |
| Review | `collection_method` | `apify_live` / `apify_mock` / `csv_import` |
| Review | `verification_status` | `unverified` / `synthetic` |

The UI badges each run "MOCK — synthetic Apify data" or "LIVE". `live_collection_verified` becomes true only after a live job succeeded **and** its dataset was retrieved (records_retrieved > 0).

## 3. Apify Actors (`backend/consumer_intel/discovery/actors.json`)

Override any entry with `APEX_APIFY_ACTOR_<KEY>=username/actor-name`, or swap the whole file with `APEX_APIFY_ACTORS_FILE`.

| Key | Actor (candidate; availability, pricing and schema UNVERIFIED) | Use | Default max items | Max charge / run |
|---|---|---|---|---|
| google_search | apify/google-search-scraper | discovery | 10 | 0.50 USD |
| website_crawler | apify/website-content-crawler | discovery | 15 | 0.50 USD |
| instagram_posts | apify/instagram-scraper | discovery | 6 | 0.30 USD |
| reddit | trudax/reddit-scraper-lite | collection | 50 | 0.50 USD |
| amazon_reviews | junglee/amazon-reviews-scraper | collection (brand and competitors) | 50 | 0.75 USD |
| instagram_comments | apify/instagram-comment-scraper | collection | 50 | 0.50 USD |
| youtube_comments | streamers/youtube-comments-scraper | collection | 50 | 0.50 USD |
| google_maps_reviews | compass/google-maps-reviews-scraper | offline categories only (disabled by default) | 50 | 0.50 USD |

**Default safeguards** (environment `APEX_APIFY_<FIELD>`, clamped to hard maxima):

| Safeguard | Default | Hard maximum |
|---|---|---|
| Records per Actor run | 50 | 500 |
| Concurrent runs | 2 | 4 |
| Runtime per run | 300 s | 900 s |
| Spend per collection | 2.00 USD | 10 USD |
| Spend per company | 5.00 USD | 15 USD (the earlier lifetime cap) |
| Collection jobs per run | 12 | — |
| Job attempts | 2 | — |

Inputs never carry proxy, cookie, login or fingerprinting settings: every input is checked against the existing Apify governance list.

## 4. Sources collected, failed and unsupported (demo run, MOCK transport)

| Source | Status | Retrieved | Accepted | Duplicates |
|---|---|---|---|---|
| Google search (discovery) | succeeded (mock) | 10 | 10 | 0 |
| Website crawl (discovery) | succeeded (mock) | 2 | 2 | 0 |
| Instagram posts (discovery) | succeeded (mock) | 3 | 3 | 0 |
| Reddit, brand query | succeeded (mock) | 10 | 10 | 0 |
| Reddit, product query | succeeded (mock); same records returned, all linked as duplicates | 10 | 0 | 10 |
| Amazon reviews, brand listing | succeeded (mock) | 15 | 15 | 0 |
| Amazon reviews, competitor listing | succeeded (mock) | 15 | 15 | 0 |
| Instagram comments | succeeded (mock) | 12 | 12 | 4 |
| YouTube comments | succeeded (mock) | 8 | 8 | 8 (texts identical to other platforms' synthetic records) |
| Instagram ad comments | **unavailable**: not exposed by public post scrapers | 0 | 0 | 0 |
| Brand website review widgets | **unavailable**: no generic adapter | 0 | 0 | 0 |
| Live run attempt | **blocked_config**: "APIFY_API_TOKEN is not set in the backend environment. No Apify Actor was started." | — | — | — |

- **Records collected in a live test: 0.** No live test was performed (no token, and Apify is unreachable from this environment).
- **Mock spend accounting:** 0.23 USD. This is the sum of the usage values the mock transport reports, not real spend.

## 5. Consumer analysis output (demo, SYNTHETIC)

- **Volume:** 48 unique records (12 duplicate copies linked); 20 independent authors; reddit 10, amazon 30, instagram 8.
- **Sentiment (rule-based):** positive 19, negative 10, neutral 19; net 0.188.
- **Ratings:** 30 platform ratings, average 3.67.
- **Themes, purchase motivations and verbatims:** in `docs/sprint_demo/consumer_intelligence_report.md`, with themes and verbatims linked to their records. The report opens with its limitations and the SYNTHETIC warning.
- **Exports:** `docs/sprint_demo/consumer_intelligence_report.{pdf,docx,md}`.

## 6. IC report architecture

```
POST /api/v2/decisions/{id}/ic-reports {generator}
  pack.build     Phase 1 evidence store (current statement versions with classification, verification, document /
                 version / location / quote) + Step 2.1 financial facts (sheet!cell) + consumer report + coverage
                 information requests + latest diligence memo. Ids: E# F# C# Q#. Pack hashed and stored on the report.
  compose.recommendation   starts from the diligence workflow's gate-capped recommendation; IC rules can only lower it
                 (no financials, blocking gaps); synthetic or absent consumer data stated
  per section (16):  evidence_only  deterministic: classified, cited items per subsection; gaps -> Unavailable +
                                    investment implication; valuation: post-money and round ownership from sourced
                                    inputs, everything else unavailable
                     llm            existing LLMGateway, one request per section with that section's items only;
                                    blocks with unknown citations, uncited facts or numbers absent from cited items
                                    are removed and reported; failure -> section FAILED with the error (no placeholder)
  appendices     source register, calculation traceability, financial facts, consumer evidence, information
                 requests, documents, methodology
  versions       new report per generation; section regenerate/edit = new section version; all versions kept
  export         Markdown -> DOCX (python-docx) and PDF (PyMuPDF Story)
```

## 7. Sample report and exports

All files are in `docs/sprint_demo/`:

| Report | Files |
|---|---|
| IC report, evidence-only | `ic_report_v1.md`, `.docx`, `.pdf` |
| Consumer intelligence report | `consumer_intelligence_report.md`, `.docx`, `.pdf` |
| Step-by-step log | `demo_log.json` (produced by `backend/scripts/sprint_e2e_demo.py`) |

**IC report contents:**
- 16 sections plus appendices.
- Recommendation **FURTHER DILIGENCE REQUIRED**, explained by the existing decision gates: missing cash balance, a single co-packer, negative contribution after marketing, and revenue and repeat-rate conflicts between the deck and the workbook.
- Evidence pack: 115 evidence-store items, 16 financial facts, 30 consumer items, 7 information requests.
- Every line carries its classification and a citation that resolves in Appendix A.

## 8. Demonstration evidence (screenshots of the running UI)

All in `docs/sprint_demo/screenshots/`:

| File | Shows |
|---|---|
| `1a_consumer_discovery_jobs.png` | Discovery form, token status, MOCK badge, sources discovered, the job table (status, retrieved, accepted, duplicates, Actor/run, reasons) |
| `1b_review_database.png` | Searchable review database: verbatim text, rating, date, rule-based sentiment, method `apify_mock (synthetic)`, source links |
| `2_ic_report.png` | IC report: recommendation and its basis, export buttons, sections with citation counts |
| `3_evidence_inspection.png` | Clicking [E1] shows the source document, version, location and quote |
| `4_llm_unavailable_sections_fail_visibly.png` | LLM report without a model: every section shows the failure, with no placeholder text |

The end-to-end demo ran against a running API (uvicorn), the local mock worker and a fresh PostgreSQL database. Its steps:
1. Deal creation.
2. Upload of four documents.
3. Extraction.
4. Financial ingestion: 20 facts, 1 unresolved label.
5. Live discovery attempt, which was blocked (no token).
6. Mock discovery.
7. Ten-stage diligence.
8. IC report generation.
9. Evidence inspection.
10. Section regeneration (versions 1 and 2).
11. LLM attempt without a model (failed visibly).
12. Exports.

## 9. First live Apify collection: exact steps (on your machine)

1. Create an Apify account, then copy the API token: Apify Console → Settings → Integrations.
2. In the backend shell, set the token in the environment only (never in `.env` or a committed file):

   ```bash
   export APIFY_API_TOKEN=<your token>
   ```
3. Free check (no Actor run, no spend). It reports authentication and whether every configured Actor exists, with its pricing model:

   ```bash
   cd backend && python -m scripts.apify_live_test check
   ```

   Replace any Actor reported as `[FAIL]` with `export APEX_APIFY_ACTOR_<KEY>=username/actor-name`.
4. One small live Actor run, with a ceiling of 10 records, 0.20 USD and 180 s:

   ```bash
   python -m scripts.apify_live_test single --actor reddit --query "Moromaa" --max-records 10 --max-spend 0.20 --max-runtime 180 --confirm-spend 0.20
   ```

   - It writes `backend/live_test_output/reddit-<timestamp>.json`, which is git-ignored and holds the run ID, dataset ID, cost, raw field names and normalised samples.
   - It prints `LIVE APIFY VERIFIED` only when the run succeeded and its dataset was retrieved.
   - Send me the evidence file's `raw_field_names` if any adapter needs adjusting.
5. Full pipeline for one brand against your local database and an existing deal (at most 3 collection jobs, 1 concurrent run, 0.50 USD):

   ```bash
   python -m scripts.apify_live_test collect --decision-id <deal id> --brand "Moromaa" --website https://<official site> --category food --max-records 10 --max-spend 0.50 --confirm-spend 0.50
   ```
6. Or, from the UI, with the API started in a shell that has `APIFY_API_TOKEN` set:
   - choose **Live Apify collection**;
   - tick the spend approval;
   - click **DISCOVER CONSUMER REVIEWS**.

Do **not** run the local mock worker in a shell with the token set: it refuses to start, by design.

## 10. Local setup and environment variables

Follow `docs/LOCAL_SETUP.md`, plus:

| Variable | Purpose | Default |
|---|---|---|
| `APIFY_API_TOKEN` | Live Apify collection (environment only) | unset → live runs `blocked_config` |
| `APIFY_AUTH_MODE` | `token` (default: use `APIFY_API_TOKEN`) or `proxy` (an HTTPS egress proxy injects the credential; needs `HTTPS_PROXY`, no token in the process; verified with `/v2/users/me` before the first run) | `token` |
| `APEX_APIFY_ACTOR_<KEY>` / `APEX_APIFY_ACTORS_FILE` | Actor IDs | `actors.json` |
| `APEX_APIFY_MAX_RECORDS_PER_ACTOR`, `…_MAX_CONCURRENT_RUNS`, `…_MAX_RUNTIME_S_PER_RUN`, `…_MAX_SPEND_PER_COLLECTION_USD`, `…_MAX_SPEND_PER_COMPANY_USD`, `…_MAX_COLLECTION_JOBS` | Safeguards (clamped) | 50 / 2 / 300 / 2.00 / 5.00 / 12 |
| `APEX_LLM_MODE=live` + a provider key | LLM-written IC sections (needs separate approval) | `test` → LLM sections fail visibly; use evidence-only |

**Demo:**
1. Start the API and the mock worker.
2. Run the demo driver:

   ```bash
   cd backend && python -m scripts.sprint_e2e_demo --out ../docs/sprint_demo
   ```

## 11. Verification (actual outputs)

### 11.1 Tests

| Run | Commit | Tests | Passed | Failed | Skipped | Errors | pytest summary (verbatim) |
|---|---|---|---|---|---|---|---|
| Full backend suite (PostgreSQL 16, as `apex_app`) | `77657f8` | 1161 | 1161 | 0 | 0 | 0 | `1161 passed, 5736 warnings in 1062.14s (0:17:42)` |
| Unit tier (`-m unit`) | `3af06fe` (final) | 728 | 728 | 0 | 0 | 0 | `728 passed, 433 deselected, 91 warnings in 15.48s` |
| Sprint-focused PostgreSQL tests (discovery, IC reports, finance store, grants, boundaries) | `3af06fe` (final) | — | — | 0 | — | — | `60 passed in 51.68s` |

New sprint tests in the full run: 27 (`tests/test_consumer_discovery.py`, `tests/test_ic_reports.py`). `77657f8` → `3af06fe` changes only: a two-line defence-in-depth check in `consumer_intel/discovery/runner.py`, the boundary-guard allow-list, and docs. The full suite also ran on the final commit in GitHub CI (§11.4).

### 11.2 Migration

Fresh PostgreSQL 16 database (owner): upgrade head → downgrade -1 → upgrade head → current → check.

```
INFO  [alembic.runtime.migration] Running upgrade k7f8a9b0c1d2 -> l8a9b0c1d2e3, Consumer discovery runs, Apify collection jobs, review metadata, IC reports (delivery sprint)
INFO  [alembic.runtime.migration] Running downgrade l8a9b0c1d2e3 -> k7f8a9b0c1d2, Consumer discovery runs, Apify collection jobs, review metadata, IC reports (delivery sprint)
INFO  [alembic.runtime.migration] Running upgrade k7f8a9b0c1d2 -> l8a9b0c1d2e3, Consumer discovery runs, Apify collection jobs, review metadata, IC reports (delivery sprint)
l8a9b0c1d2e3 (head)
No new upgrade operations detected.
mig_exit=0
```

### 11.3 Static guards and frontend

```
No test or mock providers reachable from production entry points (outside documented runtime gates).
Runtime DDL guard: OK (162 runtime modules, 4 allow-listed offline scripts)
Migration classification: OK (/home/user/apex-capital-os/backend/alembic/versions)
```

Frontend: ESLint `lint_exit=0`, TypeScript `tsc_exit=0`, `next build` `build_exit=0`.

### 11.4 GitHub CI

Check runs on the final commit `3af06fe` (push and pull-request events):

| Job | Status | Conclusion | Completed |
|---|---|---|---|
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T13:18:09Z |
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T13:19:05Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T13:19:52Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T13:21:12Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T13:07:21Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T13:07:31Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T13:20:01Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T13:20:44Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T13:19:51Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T13:20:33Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T13:06:57Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T13:06:58Z |

## 12. Known limitations

- **Live Apify is unverified.** Actor IDs, inputs and output schemas are candidates from public Store listings. The adapters are defensive, but the first live run may need field mappings adjusted, using the evidence file from §9.
- **Collection depth.** Discovery relies on Google search results and a shallow website crawl. Brands with little search presence will discover few sources, and the coverage table will show this.
- **Source coverage.** Flipkart, Nykaa, Facebook, on-site review widgets and paid-ad comments are not collected; they are listed as `unavailable`.
- **Execution.** Collection runs in an in-process thread pool. A run interrupted by an API restart keeps its last status; use Re-run, which is incremental (duplicates are linked).
- **Analysis quality.** Sentiment and themes are rule-based (lexicon) classifications, not model-based. Public reviews are not a representative sample of customers.
- **Product attribution.** Reviews are attributed to products by the listing title, which is the marketplace title, not a normalised SKU.
- **IC report, evidence-only mode** lists classified evidence. It is not narrative analysis, and its quality is bounded by the diligence run and the evidence store. LLM mode is implemented and validated against a fake gateway, but has not been run with a real model.
- **Valuation.** Only post-money and round ownership are computed from sourced inputs. Dilution, MOIC, IRR and comparables remain unavailable until the Phase 2 returns engine.
- **Carried forward.** The Phase 1 caveats still apply: relevance is lexical, keyword completeness needs analyst review, and evidence quality is not the same as investment-conclusion quality.

## 13. Remaining blockers

1. **Apify token and approval to spend:** required for the first live run (§9).
2. **LLM provider key and approval:** required for model-written IC sections.
3. **Network:** the build environment cannot reach `api.apify.com`. The live run must happen on your machine, or in an environment whose network allows that host.
