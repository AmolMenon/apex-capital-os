# Phase 1: evidence store and completeness engine. Results

| | |
|---|---|
| Branch | `claude/cool-franklin-fot8zk-pilot` |
| Final code commit | `56f5101` |
| Data | Local only, fictional companies only (Brightleaf Oat Co., Corvana Pet Foods) |
| Excluded | No live LLM, internet research, Apify, paid service, merge or deployment; no confidential DSG content in code, tests, fixtures or outputs |

Architecture reference: `docs/EVIDENCE_STORE.md`. Plan: `docs/REPORT_PLATFORM_PLAN.md` (Phase 1).

## 0. Commit-by-commit verification

| Commit | Role | Local full backend suite | Local unit tier | Migration round trip + drift | GitHub CI |
|---|---|---|---|---|---|
| `cdc7c8a` | Historical only (superseded) | `1047 passed, 5400 warnings in 981.45s (0:16:21)` | `642 passed, 405 deselected, 91 warnings in 14.62s` | Run earlier on this code: upgrade, downgrade, re-upgrade, `alembic check` clean | Frontend: success; static guards: success; backend (pull-request run, attempt 2): **failure**, 1 failed / 1046 passed (test_resaved_documents_with_unchanged_text_create_no_new_statement_versions, a timing-dependent test assumption fixed in 56f5101); end-to-end and rollback jobs skipped as a result; backend (push run, attempt 2): cancelled when 56f5101 was pushed |
| `56f5101` | **Final** | 1047 passed, 0 failed, 0 skipped, 0 errors (`1047 passed, 5400 warnings in 852.07s (0:14:12)`) | 642 passed, 0 failed, 0 skipped, 0 errors (`642 passed, 405 deselected, 91 warnings in 13.19s`) | upgrade, downgrade -1, re-upgrade, current = head, `alembic check`: no drift (log in §6) | Backend tests (PostgreSQL), migrations, startup smoke, dependency audit: success; End-to-end smoke (browser + API on PostgreSQL as apex_app): success; Frontend type check, lint, build, audit: success; Rollback-target compatibility (R0 candidate: this commit): success; Rollback-target compatibility (main e19d756 (informational)): success; Static guards (production boundaries, runtime DDL, migration classification): success |

Diff `cdc7c8a..56f5101` (verbatim `git diff --stat`):

```
backend/tests/test_evidence_idempotency.py |  32 +++++-
 docs/EVIDENCE_STORE.md                     |  24 +++-
 docs/PHASE1_RESULTS.md                     | 175 +++++++++++++++++++++++++++++
 3 files changed, 227 insertions(+), 4 deletions(-)
```

Application code changed between the two commits (backend excluding tests): **none**.
The only backend change is the test `tests/test_evidence_idempotency.py`; the rest are documentation.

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

| Scenario | statements (before → after) | versions (before → after) | evidence (before → after) | links (before → after) | events (before → after) | assessments (before → after) | sources (before → after) | run_items (before → after) | Note |
|---|---|---|---|---|---|---|---|---|---|
| `1_same_workflow_output_projected_twice` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 4 | 116 → 116 |  |
| `2_completed_stages_re_run_via_worker_tool` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 4 | 116 → 116 |  |
| `3_worker_restart_replays_existing_job` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 4 | 116 → 116 |  |
| `3b_interrupted_and_resumed_vs_uninterrupted` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 4 | 116 → 116 | before = uninterrupted deal, after = resumed deal |
| `4a_identical_bytes_uploaded_again_and_rerun` | 7 → 7 | 9 → 9 | 7 → 7 | 6 → 6 | 1 → 1 | 0 → 0 | 3 → 3 | 7 → 14 (**+7**) | run_items: the new run's item ids mapped to the existing statements (expected) |
| `4b_resaved_unchanged_documents_and_second_run` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 8 (**+4**) | 116 → 232 (**+116**) | sources +4: new document versions, each linked to the previous version's source; run_items: the new run |
| `5_reprocessed_identical_bytes_and_rerun` | 116 → 116 | 120 → 120 | 79 → 79 | 131 → 131 | 10 → 10 | 1 → 1 | 4 → 5 (**+1**) | 116 → 232 (**+116**) | sources +1: the reprocessed document version is a new source record; run_items: the new run |
| `6_genuinely_changed_extraction` | 7 → 7 | 9 → 12 (**+3**) | 7 → 9 (**+2**) | 6 → 6 | 1 → 2 (**+1**) | 0 → 0 | 3 → 4 (**+1**) | 7 → 14 (**+7**) | new versions: figure:revenue:FY2022, figure:revenue:FY2023, metric:revenue_growth:FY2023; COGS row unchanged: no new version; sources +1: the new workbook version (linked to version 1) |
| `7_analyst_override_then_original_reprojected` | 7 → 7 | 10 → 11 (**+1**) | 8 → 8 | 6 → 6 | 2 → 3 (**+1**) | 0 → 1 (**+1**) | 3 → 3 | 7 → 14 (**+7**) | versions +1 / events +1: revenue_growth re-versioned once because the analyst reclassified one of its inputs (inputs_verified true -> false, confidence high -> medium): a genuine downstream change. The overridden statement itself: unchanged. run_items: the new run; assessments: first assessment |
| `8_analyst_no_op_actions` | 7 → 7 | 10 → 10 | 8 → 8 | 7 → 7 | 3 → 3 | 0 → 1 (**+1**) | 3 → 3 | 7 → 7 | assessments +1: the first assess after the run |
| `9_four_concurrent_projections_then_one_more` | 7 → 7 | 9 → 9 | 7 → 7 | 6 → 6 | 1 → 1 | 0 → 0 | 3 → 3 | 7 → 7 | before = after four simultaneous projections of the same output |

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

## 5. Test results (final commit `56f5101`)

| Run | Tests | Passed | Failed | Skipped | Errors | Duration | pytest summary line (verbatim) |
|---|---|---|---|---|---|---|---|
| Full backend suite (PostgreSQL 16, as `apex_app`) | 1047 | 1047 | 0 | 0 | 0 | 852 s | `1047 passed, 5400 warnings in 852.07s (0:14:12)` |
| Unit tier (`-m unit`, no PostgreSQL) | 642 | 642 | 0 | 0 | 0 | 13 s | `642 passed, 405 deselected, 91 warnings in 13.19s` |

Skipped tests: none.

Flaky tests: none observed in this run (no reruns, no retries). The run was the only process using the test database; no evaluation or demo process ran concurrently.

New Phase 1 test files (all included above): `tests/test_evidence_store.py`, `tests/test_evidence_idempotency.py`, `tests/test_evidence_classify.py`, plus the evidence-store check in `tests/test_pilot_e2e.py`.

## 6. Migration and rollback

Fresh PostgreSQL 16 database, owner connection, at the final code commit:

```
INFO  [alembic.runtime.migration] Running upgrade  -> 79c1b9ef2ad2, Init V4 Schema Base
INFO  [alembic.runtime.migration] Running upgrade 79c1b9ef2ad2 -> 7397de62b953, Phase 5 and 6 Updates
INFO  [alembic.runtime.migration] Running upgrade 7397de62b953 -> a8190894c749, phase_2_integrity_hardening
INFO  [alembic.runtime.migration] Running upgrade a8190894c749 -> ea64aa6f63ad, Phase 1C-B State Loop
INFO  [alembic.runtime.migration] Running upgrade ea64aa6f63ad -> 7adc77359479, phase 2a-s security and idempotency
INFO  [alembic.runtime.migration] Running upgrade 7adc77359479 -> e3f438b2c7ca, Add unique constraint to challenge finding
INFO  [alembic.runtime.migration] Running upgrade e3f438b2c7ca -> 63de8db1c619, apex_4_v2
INFO  [alembic.runtime.migration] Running upgrade 63de8db1c619 -> adec3a9c4f68, Execution Ticket ActionItems
INFO  [alembic.runtime.migration] Running upgrade adec3a9c4f68 -> b4b2d545a4e0, Add Recommendation versioning
INFO  [alembic.runtime.migration] Running upgrade b4b2d545a4e0 -> c1a0d2f3e4b5, Create investor_meetings / investor_questions (resolve model drift)
INFO  [alembic.runtime.migration] Running upgrade c1a0d2f3e4b5 -> d2b1e3f4a5c6, Seed the `venture_capital` domain pack reference row
INFO  [alembic.runtime.migration] Running upgrade d2b1e3f4a5c6 -> e3f4a5b6c7d8, Runtime database roles, grants and the privileged-run migration log (Stage 1.0b)
INFO  [alembic.runtime.migration] Running upgrade e3f4a5b6c7d8 -> a7b8c9d0e1f2, Agent runtime: agent_jobs, agent_job_events, llm_calls (Phase 2)
INFO  [alembic.runtime.migration] Running upgrade a7b8c9d0e1f2 -> b8c9d0e1f2a3, Tenant budgets: workspace_budgets (limits) and workspace_usage (reservations) (Phase 2b)
INFO  [alembic.runtime.migration] Running upgrade b8c9d0e1f2a3 -> c9d0e1f2a3b4, Document intelligence: doc_documents, doc_versions, doc_segments (Phase 3A)
INFO  [alembic.runtime.migration] Running upgrade c9d0e1f2a3b4 -> d0e1f2a3b4c5, Durable documents: stored originals, reprocessing, evidence-integrity guards (Phase 3B)
INFO  [alembic.runtime.migration] Running upgrade d0e1f2a3b4c5 -> e1f2a3b4c5d6, Diligence workflow: diligence_runs and diligence_stage_results (Phase 4)
INFO  [alembic.runtime.migration] Running upgrade e1f2a3b4c5d6 -> f2a3b4c5d6e7, Diligence run audit trail: diligence_run_events (Phase 4B)
INFO  [alembic.runtime.migration] Running upgrade f2a3b4c5d6e7 -> g3b4c5d6e7f8, Consumer intelligence ingestion: portfolio companies, terms, subscriptions, allowlist,
INFO  [alembic.runtime.migration] Running upgrade g3b4c5d6e7f8 -> h4c5d6e7f8a9, Consumer intelligence: Apify approved-Actor registry and run ledger (Phase 4C)
INFO  [alembic.runtime.migration] Running upgrade h4c5d6e7f8a9 -> i5d6e7f8a9b0, Pilot: consumer-intelligence analysis, deal link, document provenance, diligence consumer snapshots
INFO  [alembic.runtime.migration] Running upgrade i5d6e7f8a9b0 -> j6e7f8a9b0c1, Evidence store (report platform Phase 1): central, append-only record of statements
INFO  [alembic.runtime.migration] Running downgrade j6e7f8a9b0c1 -> i5d6e7f8a9b0, Evidence store (report platform Phase 1): central, append-only record of statements
INFO  [alembic.runtime.migration] Running upgrade i5d6e7f8a9b0 -> j6e7f8a9b0c1, Evidence store (report platform Phase 1): central, append-only record of statements
j6e7f8a9b0c1 (head)
No new upgrade operations detected.
```

Sequence: `alembic upgrade head` (all migrations) → `alembic downgrade -1` (j6e7f8a9b0c1 removed) → `alembic upgrade head` → `alembic current` → `alembic check` (schema drift).

Migration classification lint, runtime-DDL guard and production-boundary guard: see §7 (Static guards) and the local runs recorded in this section's log.

## 7. GitHub CI

Check runs on the exact code commit `56f5101` (latest attempt per job; the first attempt of the backend, end-to-end and rollback jobs was cancelled by GitHub's concurrency rule when the docs-only commit `bd2f00c` was pushed, and those jobs were re-run for this commit):

| Job | Status | Conclusion | Completed |
|---|---|---|---|
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T10:23:17Z |
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T10:26:57Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T10:25:00Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T10:28:36Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T10:12:53Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T10:13:08Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T10:25:25Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T10:28:35Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T10:24:59Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T10:28:24Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T10:12:26Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T10:12:39Z |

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
