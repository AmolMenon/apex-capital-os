# Phase 2 Step 2.1: ingestion and normalisation — results

**Scope:** ingestion and normalisation only. Nothing in this step selects figures of record, reconciles sources, or calculates metrics. Those are later steps (`docs/PHASE2_DESIGN.md` §14).

**Code commit:** `a7096fc` on branch `claude/cool-franklin-fot8zk-pilot`. Not merged, not deployed.

**Data used:** synthetic fictional workbooks only. No live services, LLM calls or external spending.

**Results:** every number in §6 comes from actual runs at the code commit.

## 1. What was built

| Part | Files | Notes |
|---|---|---|
| Number parsing | `backend/finance/numbers.py` | Exact `Decimal` from the stated text. Handles Indian (`1,23,45,678`) and western grouping, `(…)` / leading / trailing minus, `%`, inline currency and scale (`₹42.6 Cr`), and "Nil" as a reported zero. A lone dash or malformed text is refused, never guessed. Float cells are converted through `repr` (the stored value) and never used in arithmetic. |
| Periods | `backend/finance/periods.py` | FY, FH, FQ, FM, YTD, LTM, POINT (and CY when stated), resolved against the deal's fiscal-year end. Handles `FY2025`, `FY25`, `FY 2024-25`, `Q1 FY26`, `H2 FY26`, `9M FY26`, `YTD Sep-25`, `LTM Sep 2025`, `Sep-25`, `As at 31 Mar 2025` and date cells. A bare `2025`, `Q1 2025`, an invalid date, or a label whose stated months disagree raises an issue instead. Restated, audited and budget flags are read from column labels. |
| Hints | `backend/finance/hints.py` | Detects scale (`'000`, lakh, crore, mn, bn), currency, GST treatment, standalone/consolidated, accounting basis (Ind AS, Indian GAAP, IFRS, MIS, bank, GST return, platform report) and audit status. These are read from titles, notes, header and row qualifiers. Conflicting hints raise an issue. |
| Taxonomy | `backend/finance/taxonomy.py` (`consumer-1.0.0`) | 67 line items with unit, nature and role, and 7 channel types. Conservative mapping: exact alias, alias plus channel, or section header plus channel row. Ambiguous words (`orders`, `sales`, `units`, `commission`, `interest`, `tax`) are deliberately **not** aliases. A qualifying parenthetical such as "(before scheme reclassification)" is kept, so the label stays unmapped. |
| Table extraction | `backend/finance/extract.py` | xlsx (cached values, number formats, formulas) and csv. Finds period tables with their title and note context, keeping every cell reference. Order exports, cohort matrices and cap tables are classified and kept; their facts are deferred to Steps 2.3 and 2.6. |
| Normalisation | `backend/finance/normalise.py` | One fact per value cell. Records the stated and normalised value, scale and its source, precision and its source, currency, tax treatment, sign convention, period, entity scope, basis, audit status and source tier. Status is `normalised`, `incomplete` (with the missing attributes listed) or `unmapped`. Every issue carries a severity. |
| YTD review flags | `backend/finance/normalise.py` | Two heuristics only flag, they never change a value. A sub-annual period larger than the sum of the earlier periods in its run is flagged. So is a strictly rising run whose last value is ≥ 0.75 × n × the first. |
| Policy | `backend/finance/policy.py` | The deal's normalisation settings: fiscal-year end, bare-year rule, optional default currency. The built-in default is a **placeholder**: March year end, bare years ambiguous, no default currency. Facts normalised under it carry `PLACEHOLDER_POLICY`. |
| Persistence | `backend/finance/ingest_store.py` | Append-only and idempotent, under a per-deal advisory lock. A fact gets a new version only when its normalised content changes, and the version links to the prior one. A run that reproduces an existing result writes nothing. |
| Migration | `backend/alembic/versions/k7f8a9b0c1d2_financial_ingestion.py` | Additive. Seven `fin_*` tables, each with an append-only trigger. UPDATE, DELETE and TRUNCATE are revoked from `apex_app`. |
| API | `backend/routes/v2_finance.py` | `POST …/finance/ingest`; `GET …/finance/facts`, `…/issues`, `…/unmapped`, `…/tables`, `/finance/facts/{id}/history`, `/finance/taxonomy`; `POST …/finance/label-mappings` (map / ignore / clear, reason required); `GET`/`POST …/finance/policy`. Tenant-scoped (another deal returns 404). Viewers have read-only access. |
| Synthetic packs | `backend/tests/support/finance_packs.py` | P1 D2C monthly MIS, a hidden workings sheet and an order export csv. P2 marketplace channel P&L and M1 settlement report. P3 audited Ind AS statements in ₹ Cr and MIS in ₹ lakh. P4 apparel balance sheet with date headers, a cash flow statement, FY26 monthly figures, store metrics and a budget. P5 cap table. |
| Example outputs | `docs/phase2/step2_1/` | `facts.csv` (260 facts), `issues.csv`, `tables.md`, `summary.json` and `UNRESOLVED_MAPPINGS.md`, produced by `backend/scripts/finance_ingest_examples.py`. |

## 2. Planted defects and the issues they raised

Taken from `docs/phase2/step2_1/issues.csv`.

| Pack | Planted defect | Issue raised | Effect on the fact |
|---|---|---|---|
| P1 | Summary sheet states no scale, currency or GST | `SCALE_NOT_STATED`, `CURRENCY_UNKNOWN`, `TAX_TREATMENT_UNKNOWN` | Value kept as stated (8,700); `incomplete`, missing currency and tax treatment |
| P1 | Second sheet in ₹ '000 (stated) | None (correctly scaled) | 8,700 → 8,700,000, scale source `table` |
| P1 | Hidden workings sheet with an uncached formula | `HIDDEN_SHEET`, `FORMULA_NOT_CACHED` | No fact created (no value to read) |
| P1 | Deductions shown in parentheses | None (expected convention) | Stored as positive magnitudes with `expense_shown_negative` |
| P1 | Ambiguous "Orders" row; a non-cash barter row | `UNMAPPED_LABEL` | `unmapped`; listed for an analyst |
| P2 | `Q2 FY26 (Apr–Sep)` header | `PERIOD_LABEL_MISMATCH` | Period kept as labelled, flagged |
| P2 | `Q1 2025` header with a March year end | `AMBIGUOUS_PERIOD` | `incomplete`, no period |
| P2 | Settlement report "Net sales" without GST treatment | `TAX_TREATMENT_UNKNOWN` | `incomplete` |
| P2 | TCS / TDS withholdings, generic "Commission", "Amount settled", inbound freight | `UNMAPPED_LABEL` | `unmapped` |
| P3 | Channel split titled "Standalone" but noted as prepared from consolidated books | `SCOPE_CONFLICT` | Scope `conflict`; `incomplete` |
| P3 | Sheet titled "₹ lakh" with a note "in ₹ Cr" | `SCALE_CONFLICT` | No normalised value; `incomplete` |
| P3 | Q3 column holding a year-to-date value | `POSSIBLE_YTD_COLUMN` | Value unchanged; flagged for review |
| P3 | "Revenue (before scheme reclassification)" | `UNMAPPED_LABEL` | Not mapped to net revenue |
| P4 | Negative closing stock | `NEGATIVE_IMPOSSIBLE` | Kept as reported (−₹5 lakh), flagged |
| P4 | Bare `2025` header | `AMBIGUOUS_PERIOD` | `incomplete`. Resolved after the deal policy sets `bare_year = fiscal_end_year` (tested) |
| P4 | `FY27 (Budget)` column | `FORWARD_LOOKING_PERIOD` | Fact marked `forward_looking` |
| P5 / P1 csv | Cap table, order export | `TABLE_NOT_PERIODIC` | Classified; facts deferred |
| P3 audited | Clean statements | **None** | 20 facts, all `normalised`. No false positives. |

## 3. Unresolved mappings

The full list is in `docs/phase2/step2_1/UNRESOLVED_MAPPINGS.md`: 11 labels across 4 workbooks.

None was mapped by similarity. Each needs an analyst decision (map, ignore or leave), and the decision is recorded with a reason through the label-mappings API. Some are expected to be resolved by design in Step 2.2: TCS/TDS withholdings and settlement cash lines are reconciling items in the marketplace settlement bridge.

## 4. Deviations from the design, and decisions for you

1. **No Phase 1 statements for facts yet.** The design links each fact to a Phase 1 statement version. In this step, facts carry their own provenance: document version, sheet!cell, raw text and table. Projection into the evidence store (`fin_fact` statements with `derived_from` links) is planned for Step 2.2, when facts become figures-of-record candidates. This avoids writing hundreds of statements that the selection step would immediately supersede.
2. **CSV is parsed, but cannot be persisted yet.** The pure pipeline reads csv, as the P1 order export test shows. Persisted ingestion goes through data-room documents, and document upload (docintel) currently accepts pdf, docx, pptx and xlsx only. Adding csv upload changes the upload safety checks, so I have not done it without your approval. **Decision:** allow csv uploads in docintel (Step 2.2), or keep csv out of scope.
3. **Ingestion is started by an explicit API call.** It does not run automatically after a document is processed, so existing document and diligence flows are unchanged. **Decision:** trigger it automatically for xlsx records later, or keep it manual.
4. **The restatement link (`restates_fact_id`) is deferred to Step 2.2** with source selection. "Restated" labels are already captured on every fact (`labelled_restated`).
5. **New tables beyond the design list.** `fin_label_mappings`, `fin_ingest_runs` and `fin_ingest_issues` were added. They are needed for versioned analyst mappings, idempotent runs and per-version issues.
6. **Precision of General-format numeric cells.** Excel stores 6.00 as 6, so the decimals a cell displays cannot be recovered. These cells use the most decimal places shown in the same table, recorded as `precision_source = table_max_places`. Cells with an explicit number format use that format.

## 5. Known limitations

- **Only these sources are read:** xlsx, plus csv in the pure pipeline. PDF and DOCX tables, scanned documents, merged-cell headers spanning several rows, and tables with periods running down the rows (transposed) are not extracted. Transposed tables are classified `other`.
- **Mapping is conservative by design.** Real data rooms will produce more unresolved labels than these packs, and the analyst work list will be longer.
- **YTD detection is heuristic.** It raises review flags only.
- **Placeholder settings.** The placeholder policy (March year end) is not approved for any deal. It must be confirmed per deal.

## 6. Verification (actual outputs at the code commit)

### 6.1 Tests

| Run | Tests | Passed | Failed | Skipped | Errors | pytest summary (verbatim) |
|---|---|---|---|---|---|---|
| Full backend suite (PostgreSQL 16, as `apex_app`) | 1133 | 1133 | 0 | 0 | 0 | `1133 passed, 5540 warnings in 1170.65s (0:19:30)` |
| Unit tier (`-m unit`, no PostgreSQL) | 718 | 718 | 0 | 0 | 0 | `718 passed, 415 deselected, 91 warnings in 18.05s` |

New Step 2.1 tests included above: 85 (`tests/test_finance_ingest_units.py`, unit tier; `tests/test_finance_ingest_store.py`, PostgreSQL). The full run was the only process using the test database; no retries.

### 6.2 Migration

Fresh PostgreSQL 16 database (owner): `alembic upgrade head` → `downgrade -1` → `upgrade head` → `current` → `check`.

```
INFO  [alembic.runtime.migration] Running upgrade j6e7f8a9b0c1 -> k7f8a9b0c1d2, Financial ingestion and normalisation (report platform Phase 2, Step 2.1)
INFO  [alembic.runtime.migration] Running downgrade k7f8a9b0c1d2 -> j6e7f8a9b0c1, Financial ingestion and normalisation (report platform Phase 2, Step 2.1)
INFO  [alembic.runtime.migration] Running upgrade j6e7f8a9b0c1 -> k7f8a9b0c1d2, Financial ingestion and normalisation (report platform Phase 2, Step 2.1)
k7f8a9b0c1d2 (head)
No new upgrade operations detected.
mig_exit=0
```

### 6.3 Static guards

```
No test or mock providers reachable from production entry points (outside documented runtime gates).
Runtime DDL guard: OK (144 runtime modules, 4 allow-listed offline scripts)
Migration classification: OK (/home/user/apex-capital-os/backend/alembic/versions)
```

### 6.4 GitHub CI

Check runs on `acfe8ef` (each job appears twice: push and pull-request events). `acfe8ef` differs from the code commit `a7096fc` only by this draft document:

```
docs/PHASE2_STEP2_1_RESULTS.md | 94 ++++++++++++++++++++++++++++++++++++++++++
 1 file changed, 94 insertions(+)
```

| Job | Status | Conclusion | Completed |
|---|---|---|---|
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T11:42:03Z |
| Backend tests (PostgreSQL), migrations, startup smoke, dependency audit | completed | success | 2026-12-06T11:43:47Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T11:43:47Z |
| End-to-end smoke (browser + API on PostgreSQL as apex_app) | completed | success | 2026-12-06T11:45:13Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T11:31:15Z |
| Frontend type check, lint, build, audit | completed | success | 2026-12-06T11:31:23Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T11:43:46Z |
| Rollback-target compatibility (R0 candidate: this commit) | completed | success | 2026-12-06T11:45:35Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T11:43:26Z |
| Rollback-target compatibility (main e19d756 (informational)) | completed | success | 2026-12-06T11:45:17Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T11:30:44Z |
| Static guards (production boundaries, runtime DDL, migration classification) | completed | success | 2026-12-06T11:30:47Z |
