# Stage 5: consumer intelligence validation results

**Date:** 2026-12-08.

**Conditions:** mock Apify transport only. No network call, no live collection and no spending. Every record is
synthetic, for a fictional brand.

**What is real in this test:**
- the production Apify client;
- the collection orchestrator;
- the source adapters;
- the ingestion pipeline;
- the rule-based analysis;
- the coverage vocabulary;
- the Consumer Intelligence Report and its exports.

**What is scripted:** Apify's HTTP responses (`FakeApifyTransport`).

**Reproduce:**

```bash
cd backend
CI_VALIDATION_OUT=../docs/evaluation pytest tests/test_ci_validation.py
```

This writes `docs/evaluation/ci_validation.{md,json}`, with the per-case detail.

The live test is prepared but not run; see `docs/LIVE_COLLECTION_TEST_PLAN.md`.

## Result: 36 of 38 cases pass; the 2 others are documented limitations

| Audit point | Cases | Passed |
|---|---|---|
| Source discovery | S1–S4 | 4/4 |
| Collection and pagination | P1–P5 | 5/5 |
| De-duplication | D1–D5 | 5/5 |
| Evidence provenance | V1–V5 | 5/5 |
| Coverage and inaccessible-source reporting | C1–C5 | 5/5 |
| Sentiment and themes | A1–A7 | 5/7 (A2, A7: known limitations) |
| Consumer and competitor comparisons | K1–K3 | 3/3 |
| Report generation | R1–R4 | 4/4 |

**Before the fixes:** the same 38 cases against the unchanged code passed **29**. All seven failures were real
defects, and all are fixed:

| Case | Defect | Effect before the fix | Fix |
|---|---|---|---|
| P2 | The dataset reader asked Apify for `clean=true` and stopped at the first page with fewer than `limit` items. `clean` drops empty items from a page, so a short page does not mean the end. This is confirmed by the official Apify client's documentation of `clean` and `skip_empty`. | A 600-record dataset with one empty record in the first page returned **249 of 499** records, silently. | Request only `skipHidden=true` and skip empty items locally (`apify_api.dataset_items`). The mock transport now models `clean`, `skipEmpty` and `skipHidden` as the API does. |
| K1, R1 | Brand sentiment, complaints, praise and implications counted reviews collected from **competitors'** listings (`analysis.insights`). | 4 positive brand reviews plus 6 negative competitor reviews were reported as the brand's sentiment: 4 positive, 6 negative. The consumer risks passed to diligence used the same mixed figures. | Competitor-listing reviews are excluded from the brand view and reported only under competitor reviews. Analyser version raised to `ci-rules-4`, so earlier results are re-analysed and never mixed. |
| K2 | "I prefer \<competitor\>, \<brand\> is too sweet" was counted as favouring the brand. | Comparison counts in favour of the brand were overstated. | For "prefer", the side named first after the word is the preferred one. |
| S2 | With no website given, the official site was found only if the domain contained the brand's full name (`brightleafoatco`). | `brightleafoats.example` was not found for "Brightleaf Oat Co". | Match the domain label against the brand's core name (dropping "Co", "Ltd", "India" and similar), plus usual suffixes and words from the deal's own products and category. |
| S3 | Any domain containing the brand name was accepted. | A reseller, `brightleafoatco-discounts.example`, was proposed as the official site, and the website crawl would have followed it. | Look-alikes with other suffixes never match. A site found by search stays labelled `search_result`, for the analyst to confirm. |
| D3 | The duplicate hash included the record's link, so the same review copied to another platform was counted twice. This contradicted the pipeline's stated behaviour. | A viral copy-paste review was counted as two independent records. | Substantive text (8+ words, 40+ characters) is hashed without its link. Short text ("love it") keeps the link, so different people's short comments are not merged. |

**Corrections to the harness itself,** made before the final runs and applied to both:
- **R2:** compares against title plus text, which is what the report shows.
- **R3:** counts covered section numbers. Sections 3–5 share one heading.
- **C1:** split into C1 (mixed outcomes) and C5 (spend cap). One spend cap could not produce every outcome in a
  single run.
- **P2:** made multi-page. The single-page version could not show the defect.
- **K1:** uses distinct review texts. Identical texts are now correctly linked as one record.
- **A4:** a cue-less complaint was moved to limitation A7.
- **The pytest wrapper:** closes each case's database sessions. Before this, it exhausted the connection pool and
  blocked teardown.

The app's code was not changed to make any harness case pass.

## Existing coverage that this validation builds on

238 existing consumer-intelligence tests (`tests/test_ci_*.py`, `test_consumer_discovery.py`,
`test_apify_auth_modes.py`) pass after the changes. They cover:
- client retries, and never retrying a run start;
- contract errors;
- runaway runs;
- spend caps;
- approvals and their single use;
- pricing review;
- the legacy-connector block;
- pseudonymisation;
- the evidence registry;
- the API and its exports.

With the IC report and diligence tests, **527 tests pass** in the affected areas.

## Unresolved limitations

- **Sarcasm (A2).** "Oh great, another leaking carton. Just perfect." is read as positive. The lexicon cannot detect
  irony; the report states this.
- **Complaints without a cue word (A7).** "Second order was different from the first, batch changed" is neutral. A
  theme whose records are all neutral appears in neither theme section of the report.
- **Over-reaching negation.** In "It was never stale, always fresh", the negation also reaches "fresh", giving
  "mixed" (A1: 21 of 22 labelled sentences correct).
- **Identical short comments without links** (for example Instagram comments that say only "love it") are still
  linked as one record. This is the earlier behaviour, unchanged.
- **Earlier items:** items collected before this change keep the old duplicate hash, so a copy of an old item is not
  linked to it. Re-collecting does not re-hash stored items.
- **Website discovery:** a brand whose domain does not contain its core name (for example an abbreviation) is not
  found automatically. The analyst enters the website.
- **Live behaviour of Actors other than Reddit** is unverified: their pricing has not been reviewed, and live runs
  are refused by policy.
