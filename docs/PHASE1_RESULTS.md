# Phase 1: evidence store and completeness engine. Results

| | |
|---|---|
| Branch | `claude/cool-franklin-fot8zk-pilot` |
| Final code commit | `FINAL_SHA` |
| Data | Local only, fictional companies only (Brightleaf Oat Co., Corvana Pet Foods) |
| Excluded | No live LLM, internet research, Apify, paid service, merge or deployment; no confidential DSG content in code, tests, fixtures or outputs |

Architecture reference: `docs/EVIDENCE_STORE.md`. Plan: `docs/REPORT_PLATFORM_PLAN.md` (Phase 1).

## 1. What was built

| Component | Where | What it does |
|---|---|---|
| Schema | migration `j6e7f8a9b0c1` (additive) | 9 tenant-scoped, append-only tables: `ev_sources`, `ev_statements`, `ev_statement_versions`, `ev_evidence`, `ev_links`, `ev_run_items`, `ev_events`, `ev_assessments`, `ev_coverage`. Runtime role: SELECT and INSERT only, plus UPDATE/DELETE-rejecting triggers |
| Classification | `evidence/classify.py` | 7 classes, 5 verification states, source reliability by provenance, confidence |
| Store | `evidence/store.py` | Versioned statements (never overwritten), verbatim evidence with exact location, typed links, audit events, analyst corrections, per-deal write lock |
| Projection | `evidence/project.py` | Every saved diligence stage is projected into the store in the same transaction. It also: links figures that corroborate or contradict each other; links contradictions at quote level; marks claims disputed by more reliable evidence; withdraws statements a new run no longer produces |
| Revisions | `evidence/revisions.py` | What happened to each evidence item between two versions of a document |
| Completeness | `evidence/coverage.py` | 20-requirement coverage matrix (playbook `consumer` 1.2.0), 7 statuses, flags, decision impact, deal completeness, prioritised information requests |
| API | `routes/v2_evidence.py` | Trace, reclassify, verify/reject/dispute, comment, add statements, link/retract, coverage, N/A overrides, information requests, document evidence comparison |

### Schema at a glance

```
ev_sources ──< ev_evidence >── ev_statement_versions >── ev_statements ──< ev_links >── ev_statements
   │ supersedes_source_id (document revision chain)        │ supersedes_id (version chain)
   └─ doc_versions / doc_documents                          ev_run_items (diligence item id -> statement)
ev_events (audit: who, what, why)      ev_assessments ──< ev_coverage (coverage matrix rows)
```

### Relationships

| Relation | Meaning (from → to) |
|---|---|
| `derived_from` | A calculation or interpretation rests on the target |
| `risk_basis` | A risk is created by the target |
| `supports` | Evidence supports a claim or thesis pillar |
| `challenges` | An objection or counter-evidence challenges the target |
| `mitigates` | A mitigant mitigates a risk |
| `contradicts` | Symmetric |
| `corroborates` | Symmetric |
| `supersedes` | |
| `related` | |

### API capabilities

All endpoints are under `/api/v2`, authenticated and workspace-scoped. Viewers are read-only and Founders have no access.

| Capability | Endpoint |
|---|---|
| List current statements (filter by kind / module / class) | `GET /decisions/{id}/statements` |
| Full trace: every version (original extraction included), exact evidence, links, audit events | `GET /statements/{id}` |
| Reclassify (class invariants enforced; reason required) | `POST /statements/{id}/classification` |
| Verify / reject / dispute / reset | `POST /statements/{id}/verification` |
| Comment | `POST /statements/{id}/comments` |
| Add missing information or an analyst conclusion | `POST /decisions/{id}/statements` |
| Link; retract a link (audited) | `POST /statements/{id}/links`, `POST /evidence-links/{id}/retract` |
| Coverage matrix; reassess; N/A and reinstate | `GET /decisions/{id}/coverage`, `POST …/coverage/assess`, `POST …/coverage/{req}/not-applicable`, `…/reinstate` |
| Prioritised information requests | `GET /decisions/{id}/information-requests` |
| Document version comparison | `GET /decisions/{id}/documents/{doc}/evidence-comparison?from_version=&to_version=` |

Rules on `POST /decisions/{id}/statements`:
- Document quotes are verified verbatim against the stored source.
- Call, interview and note sources are recorded, and can never be verified facts.
- Calculations need inputs; interpretations need a basis.

## 2. Re-projection idempotency (release blocker): resolved

**Earlier symptoms and their causes.** Each was fixed and is covered by a test below.

| Symptom | Cause |
|---|---|
| 30, then 20 extra versions | Re-extracting a figure a rule had marked "disputed" reverted it and the dispute was re-applied |
| Re-versions on replay | Over-broad contradiction matching pulled in judgement statements (risks, responses) that quote the same text |
| Re-versions on every new run | Provisional metrics flip-flopped between the commercial and financial stages |
| Re-versions on a new document version | Statement text embedded the document version number |
| Unchanged evidence churned | The evidence identity included file bytes |
| Audit noise | "Stage projected" events, coverage snapshots and analyst no-ops were written even when nothing changed |

**Fixes:**
- Derived versions remember the extraction they were based on.
- Contradiction sides are limited to factual statement kinds.
- Metrics are recorded only from the financial stage, with earlier references back-filled.
- Evidence identity is the logical document, the location and the verbatim quote.
- Events, links and coverage snapshots are written only on genuine change.
- A per-deal transaction lock covers projection and coverage.

**Before and after counts per deal** (from `tests/test_evidence_idempotency.py` in the final run; `IDEMPOTENCY_REPORT`):

IDEMPOTENCY_TABLE

### How the re-saved-document test proves "new bytes, same text → no new statement versions"

The test is `test_resaved_documents_with_unchanged_text_create_no_new_statement_versions` (scenario `4b` in the table above). It runs these steps and assertions:

1. **First run.** The complete ten-stage workflow runs on the four synthetic Brightleaf documents (document version 1 each). The store counts are recorded (*before*).
2. **Re-save each file** with changed metadata only (`_resave`): the author and revision for `.docx`/`.pptx`, and creator / last-modified-by for `.xlsx`.
   - The helper **asserts the new bytes differ** from the original (`assert out.getvalue() != data`).
   - The text is untouched, because only document properties are edited.
3. **Upload each re-saved file.** The test **asserts that every upload became document version 2** (`versions == [2, 2, 2, 2]`). The bytes really are new, so document intelligence did not deduplicate them, and each new version was parsed and segmented afresh.
4. **Second run.** A second complete workflow runs. It retrieves and quotes the **version 2** segments, because retrieval only searches the latest ready version of each document.
5. **Counts compared.** The test **asserts zero change** in statements, statement versions, evidence rows, links, audit events and coverage snapshots between *before* and *after*.
6. **The new versions were really used.** The test **asserts** two things:
   - **Sources grew by one per new document version.** A source record is only created when a projection quotes that document version, so this proves run 2's evidence came from the version 2 files.
   - **Every new source is linked to its predecessor** (`supersedes_source_id`), which is the document revision chain.
7. **Run mappings.** The test asserts the run-item mappings doubled: run 2's item ids were mapped onto the *existing* statements rather than new ones.

Together, steps 3–7 show that changed document bytes with unchanged extracted text created no new statement versions, while the new document versions were processed, quoted and chained to their predecessors.

The earlier version of this test regenerated the files instead of re-saving them. Regenerated Office files can be byte-identical within the same second, because their embedded timestamps have one-second resolution. On a fast CI runner that made the step-3 assertion fail, even though the behaviour under test (no new statement versions) held either way. Re-saving with changed metadata makes the bytes differ every time.

**Changed text** is covered by scenario `6`:
- The restated revenue row produces new versions of exactly the statements whose quoted text or value changed.
- Each new version supersedes its predecessor; the old version and its evidence stay readable.
- The unchanged COGS row produces **no** new version.
- `GET …/evidence-comparison` reports COGS as **unchanged**, with its location in version 2, and revenue as **changed**, with old and new values and quotes.
- The version 2 source links to the version 1 source.

## 3. Evidence integrity

| Check | Result | Test |
|---|---|---|
| Contradictory financial figures | PASS. The record stands (source_verified); the deck figure becomes `disputed` (new version, original kept); `contradicts` link; revenue requirement *analysed* with a reconciliation request. Two records disagreeing: both disputed, requirement *verification pending*, reconciliation request | `test_conflicting_revenue_across_documents_is_recorded_both_ways`, `test_completeness_distinguishes_every_state` |
| Management claim vs third-party evidence | PASS. The deck SAM ($6.5B) is disputed by the third-party study ($5.1B); the TAM on the same slide is untouched (quote-level matching) | `test_management_claim_contradicted_by_third_party_evidence` |
| Analyst calculation with missing inputs | PASS. `metric:aov:FY2023` has class *unavailable*, `missing: ["orders"]`, and is linked to the input it has. A computed calculation must link to its inputs (`CALCULATION_WITHOUT_INPUTS`) | scenarios test, `test_class_invariants_and_analyst_additions` |
| Interpretations linked to evidence | PASS. Every risk rests on evidence or a `risk_basis` link; unsupported interpretations are refused (`INTERPRETATION_WITHOUT_BASIS`); recommendation → pillar → statement → inputs → verbatim record quote is walkable | `test_calculations_link…`, `test_thesis_risk_and_recommendation_are_traceable_to_sources` |
| Verified facts without valid quotations | PASS. Every verified fact has a verbatim, verified quote from a company record (or analyst verification). Refused: no record (`FACT_WITHOUT_RECORD`), wrong quote (`QUOTE_NOT_FOUND`), a call or interview as a "fact" | `test_no_verified_fact_without_a_verbatim_record_quote`, `test_class_invariants_and_analyst_additions` |
| Cross-workspace access | PASS. 404 for reading, writing or tracing another tenant's statements, coverage or requests; citing another tenant's segment → `UNKNOWN_SEGMENT`; linking to another tenant's statement → `UNKNOWN_STATEMENT` | `test_tenancy_and_roles`, `test_cross_workspace_links_and_evidence_are_refused` |
| Analyst corrections and immutable history | PASS. A reclassification is a new analyst version; the original extraction stays readable; the event records who, why and when. UPDATE and DELETE on every evidence table fail for the runtime role. Retracted links are kept and marked inactive | `test_analyst_override_of_an_incorrect_classification`, `test_evidence_store_is_append_only_for_the_runtime_role`, `test_links_retraction…` |
| Roles | PASS. Viewer: read 200, write 403; Founder: 403 | `test_tenancy_and_roles` |

## 4. Completeness engine

**Demonstrated on one fictional deal, Corvana Pet Foods** (`test_completeness_distinguishes_every_state`, plus the other completeness tests listed):

| Situation | Requirement | Status, with reason |
|---|---|---|
| Evidence not present | `burn` | incomplete, `not_found` (not in any of the deal's documents; evidence_found false) |
| Evidence present but not extracted | `cash` (before the analyst acts) | extraction_pending; candidate location in `Corvana_bank_letter.docx`; analyst review request (`test_present_but_not_extracted_before_any_analyst_action`) |
| Extracted but not verified | `founder_backgrounds_verified` | verification_pending, `needs_independent_verification: only self-reported` (`founders_identified` itself is analysed) |
| Verified but not analysed | `cash` (after manual extraction) | incomplete, `analysis_incomplete: runway_months not computed (missing: …)`; extracted and verified, not analysed |
| Conflicting evidence requiring reconciliation | `revenue_history` | verification_pending, contradicted, request type `reconciliation` |
| Not applicable | `channel_mix` | not_applicable (analyst reason recorded; reversible) |
| Workstream not run | `named_competitors` | not_started |
| Outdated | `revenue_history` (FY2023 assessed in 2026, single record) | incomplete, `outdated: latest period is 2023` |

A statement's existence never completes a requirement: every *analysed* row has extracted, verified (to the required level) and analysed answers, and keyword-only rows are never analysed (`test_keyword_alone_never_marks_a_requirement_analysed`).

**On the Brightleaf workflow:**
- Cash: incomplete and blocking.
- Revenue history: analysed with a reconciliation request (deck vs record).
- Founder backgrounds: verification pending.
- Deal status: incomplete.
- Information requests: led by the cash balance.

## 5. Test results (final commit `FINAL_SHA`)

TEST_RESULTS

## 6. Migration and rollback

MIGRATION_RESULTS

## 7. GitHub CI

CI_RESULTS

## 8. Examples (fictional companies)

**Brightleaf, revenue FY2025** (`GET /statements/{id}` trace, abridged):
- `figure:revenue:FY2025:<workbook>`:
  - class verified_fact, verification source_verified, confidence high;
  - evidence `Brightleaf_financials_FY2024_FY2025.xlsx`, `P&L!A1:C7`, "2: Revenue (USD) | 1500000 | 3600000";
  - `contradicts` link to the deck figure.
- `figure:revenue:FY2025:<deck>`:
  - v1 management_claim, source_verified (the original extraction, kept);
  - v2 *disputed*, with "contradicted by figure:revenue:FY2025:<workbook> (equal or higher source reliability)".

**Corvana, restated workbook.** The evidence comparison from version 1 to version 2 shows:

| Evidence | Status | Detail |
|---|---|---|
| Revenue FY2023 | changed | 1800000 → 1750000, old and new quotes shown |
| Revenue FY2022 | changed | Same row, so the quote changed |
| COGS FY2023 | unchanged | Location `P&L!…` in version 2; no new statement version |

Also:
- The version 2 source record links to the version 1 source.
- An analyst's verification of COGS survives the new document version.
- The changed revenue statement is re-versioned and flagged `analyst_review_required`, with an `extraction_changed_after_review` event.

## 9. Known limitations

- **Support checks are lexical.** "Evidence supports the claim" means a verbatim quote plus a lexical relevance screen, not semantic entailment.
- **No source dates for data-room documents.** Recency uses fiscal periods and document versions.
- **Probe terms are keywords.** `extraction_pending` can be a false positive, and always routes to analyst review.
- **Metrics are recorded only from the financial stage.** A run that stops before that stage records no metric statements until it is resumed.
- **Re-worded objections create new statements.** Objection and response keys include a text hash, so a re-worded objection is a new statement, and the old one is withdrawn. Finding keys use stage, topic and ordinal.
- **The per-deal lock serialises writers for one deal.** Different deals proceed in parallel.
- **No UI yet.** Analyst control is API-only until Phase 8. The memo and decision gates are unchanged; Phase 7 moves the decision engine onto the store.
