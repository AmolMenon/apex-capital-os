# Evidence store and completeness engine (report platform Phase 1)

This is the foundation of the Investment Recommendation Report platform (`docs/REPORT_PLATFORM_PLAN.md`).

Every material statement Apex extracts, calculates or receives from an analyst is a structured, versioned, append-only record. Each record has:
- a classification;
- an exact source location;
- a verification state;
- links to the statements it rests on, supports, challenges or contradicts.

The completeness engine reads only this store, never raw keywords.

Code:
- `backend/evidence/`: `classify.py`, `store.py`, `project.py`, `coverage.py`
- API: `backend/routes/v2_evidence.py`
- Migration: `j6e7f8a9b0c1`
- Playbook: `consumer` 1.2.0, with requirement analysis criteria and `coverage_questions`

## 1. Data model

All tables are tenant-scoped (`workspace_id`, composite foreign keys) and deal-scoped (`decision_id`). They are **append-only** for the runtime role: SELECT and INSERT grants only, plus a trigger that rejects UPDATE and DELETE. Both are verified by the grants catalog test and by `test_evidence_store_is_append_only_for_the_runtime_role`.

| Table | Holds |
|---|---|
| `ev_sources` | A source of evidence. Each new version of a document has its own source record, linked to the previous version's through `supersedes_source_id` (the document revision chain). Fields: `kind` (`document_version`, `consumer_pack`, `web_snapshot`, `analyst_upload`, `structured_import`, `interview`, `reference_call`, `analyst_note`), provenance, `reliability` (high/medium/low/unknown) with its basis, `source_date` (as stated by the source), `retrieved_at`, content hash, URL or document version. |
| `ev_statements` | Stable identity of a statement about the deal. Fields: `stmt_key`, `kind`, `module`, `subject` (company, `competitor:<name>`, `person:<name>`, …), `metric`, `period`. |
| `ev_statement_versions` | **Immutable content.** Fields: text, value/unit/currency/period, **classification**, **verification**, **confidence**, `lifecycle` (active/withdrawn), `origin` (extraction/rule/calculation/analyst/consumer), producing run/stage/item, content hash, `supersedes_id`, `change_reason`, `attributes`, `created_by`, `created_at` (extraction timestamp), `source_date`. The latest version is current. |
| `ev_evidence` | Where a version comes from. Fields: source, segment, **anchor** (page / paragraph / slide / sheet + cell range), anchor label, **verbatim quote** and its hash, `quote_verified`, `role` (supports / contradicts / context). |
| `ev_links` | Typed relationships between statements (§3). Retraction is an audit event, never a delete. |
| `ev_run_items` | Maps every diligence-run item id (FIN-FG1, `M-gross_margin-FY2025`, RISK-R1, …) to the statement version it produced. |
| `ev_events` | Audit trail: classification changes, verifications, rejections, comments, added statements and links, link retractions and restorations, requirement N/A overrides, "extraction changed after review", "stage projected". |
| `ev_assessments`, `ev_coverage` | Each run of the completeness engine and its coverage matrix (§4). Insert-only; the latest is current. |

### Designed for the full report

The model is generic: a statement is any typed claim about any subject in any module. Future modules add statement kinds and source kinds without schema changes:
- market research: `market_size`, market history;
- competitive benchmarking: `competitor`, competitor metrics with `subject="competitor:X"`;
- case studies: `subject="company:<case>"`;
- founder assessment: `person`, track record;
- valuation and exit: deal terms, comparables, scenario inputs as analyst statements, outputs as `analyst_calculation`;
- consumer intelligence: hypotheses and consumer evidence.

Web research, imports, interviews and reference calls are already `ev_sources` kinds. Report sections (Phase 3) render from statement IDs, so every sentence and number traces back through `ev_links` and `ev_evidence` to a verbatim source location.

## 2. Classification (`evidence/classify.py`, one place)

| Class | Meaning | Must have |
|---|---|---|
| `verified_fact` | Quoted verbatim from a **company record** (financial statements, ledgers, contracts, order exports) and verified against it. Records are company-provided and not independently audited unless they say so. | A verified quote from a `record` (or untagged data-room) source, or analyst verification |
| `management_claim` | Stated in the company's own narrative or presentation material | Quote |
| `third_party_claim` | Stated by a third party: a market study, an auditor, a reference, a public consumer comment | Quote or recorded source (e.g. a reference call) |
| `analyst_calculation` | Computed deterministically by Apex; never an estimate | `derived_from` links to its inputs (enforced) |
| `analyst_interpretation` | A finding, risk, thesis pillar or objection drawn from evidence | Evidence or `derived_from` / `risk_basis` links (enforced) |
| `hypothesis` | Not yet supported: a drafted claim whose evidence did not verify, or a lead (e.g. a consumer signal) to test | — |
| `unavailable` | Required information that the data room does not provide, or a calculation whose inputs are missing | The reason, e.g. `missing: ["orders"]` |

Rules for **verification** (separate from class):
- `source_verified`: the quote was found verbatim in the hash-checked source.
- `analyst_verified`.
- `disputed`: contradicted by evidence of **equal or higher source reliability**. The more reliable side is not disputed, but keeps the `contradicts` link.
- `rejected`: by an analyst; never deleted.
- `unverified`: the default for interpretations and hypotheses.

Rules for **confidence**:
- Derived from class and verification. Examples: verified fact → high; management claim → low; calculation → high only when all its inputs are verified facts.
- One step lower when disputed.

**Source reliability** by provenance:

| Provenance | Reliability |
|---|---|
| record | high |
| third party | medium |
| company narrative / presentation | low |
| public consumer | low |
| analyst call or interview | medium |
| analyst note | low |

## 3. Relationships (`ev_links`)

| Relation | Direction (from → to) | Example |
|---|---|---|
| `derived_from` | calculation / interpretation → what it rests on | gross margin → revenue, COGS; finding → metric |
| `risk_basis` | risk → what creates it | "negative contribution" → contribution margin |
| `supports` | evidence → claim or thesis pillar | gross margin → thesis pillar 2 |
| `challenges` | objection / counter-evidence → target | red-team objection → thesis pillar |
| `mitigates` | mitigant → risk | |
| `contradicts` | symmetric | deck revenue ↔ workbook revenue |
| `corroborates` | symmetric | the same figure in two documents |
| `supersedes`, `related` | | |

Rules that create links automatically:
- **Figures:** the same metric and period in different documents corroborate each other (within 1%) or contradict each other.
- **Deterministic contradictions:** the contradiction is linked to its figures.
- **Analysis contradictions:** linked to the **factual statements whose own quote overlaps** each side's quote. Overlapping quote, not same slide, so a TAM on the same slide as a disputed SAM is untouched.
- **Rule risks and red-team objections:** linked to their basis or target.
- **Thesis pillars:** linked to supporting items; red-team objections against "thesis" challenge every pillar; the recommendation is derived from its pillars and rationale.

Any conclusion can therefore be walked back: recommendation → pillar → supporting statement → its inputs → verbatim quote and location. This is tested.

## 4. Completeness engine (`evidence/coverage.py`)

Requirements are the playbook's stage requirements plus its `coverage_questions`: 20 for `consumer` 1.2.0. Each defines:
- required / optional;
- materiality;
- `criteria`: which statements answer it;
- `analysis`: what "analysed" means, e.g. `revenue_growth` computed;
- `needs`: `any`, `record` or `independent` (not self-reported);
- `max_period_age_years`;
- probe terms;
- `blocks_investment`.

**Status** (first matching rule):

| Status | When |
|---|---|
| Not applicable | An analyst marked it N/A, with a reason (audited, reversible) |
| Verification pending | Answered, but an answer is disputed and nothing more reliable stands against it (every source contradicting it is itself disputed, i.e. sources of equal reliability disagree, or an analyst disputed it), or not verified to the level required (record / independent) |
| Incomplete | Answered but outdated (latest period too old), or the required analysis could not be done (a metric missing inputs, with the missing inputs listed), or partly answered, or **not found** in any of the N documents searched |
| Analysed | Answered, verified to the required level, current, analysis done. A conflict with a *less reliable* source keeps it analysed but raises `contradicted` and a reconciliation request |
| Extraction pending | Not answered; the workstream has run; an exhaustive scan finds possible evidence that was not extracted. Analyst review required |
| Evidence found | Not answered; the workstream has not run yet; possible evidence exists |
| Not started | Not answered; the workstream has not run yet |

Each row also records:
- the flags: evidence found, extracted, verified, contradicted, analysed, analyst action required;
- the reasons;
- the answering statement IDs;
- candidate locations;
- the decision impact: **blocking**, **condition**, **material** or **informational**.

**A keyword hit can never make a requirement "analysed"** (tested).

**Deal status:** `incomplete` while any required requirement is not analysed or N/A.

**Information requests:**

| Type | Addressed to | Raised when |
|---|---|---|
| `company_request` | company | Not found, partial, outdated, inputs missing |
| `analyst_review` | analyst | Extraction pending |
| `verification` | company | Needs a primary record or independent evidence |
| `reconciliation` | company | Conflicting sources |

Requests are ranked by impact, then materiality, and deduplicated.

## 5. Versioning, idempotency and analyst control

### Evidence identity and document revisions

- **Identity.** A statement version's content hash covers its text, value, unit, period, classification, verification, lifecycle, attributes and its evidence identity. Evidence identity is (logical document, location label, verbatim quote, role); it is never the file bytes or an internal row id.
- **Re-saved or reprocessed documents with unchanged text** create no new statement versions. The unchanged evidence stays tied to the version it was first quoted from, and the comparison below gives its location in the new version.
- **Changed text in a new document version** creates a new statement version whose evidence cites the new document version. The previous version and its evidence are kept, linked through `supersedes_id`.
- **Comparing two document versions.** `evidence/revisions.py` and `GET /decisions/{id}/documents/{doc}/evidence-comparison?from_version=&to_version=` list every evidence item quoted from the old version as:
  - **unchanged**, with its location in the new version;
  - **changed**, with old and new quote and value;
  - **missing**.

  The response also gives segment-level counts and the source revision chain.

### Concurrency and replay

- **Per-deal lock.** Projection and coverage take a per-deal, transaction-scoped advisory lock (`EvidenceStore.lock`). Concurrent or retried jobs therefore run one after the other, and the later one finds the work done (a no-op).
- **Unique constraints** guard every identity: statement key, (statement, version number), link edge, (run, item), (deal, document version) source.
- **Metrics are recorded only from the financial stage**, which computes all of them over the complete figure set. Earlier-stage provisional metrics, computed before later figures exist, are not analyst calculations of record. References to metrics from earlier stages are back-filled when the metrics are recorded, so the result does not depend on projection order.
- **No change, no record.** An audit event ("stage projected"), a link or a coverage snapshot is written only when something actually changed. Analyst no-ops are not recorded either, e.g. verifying with the same status or re-adding an existing link.

- **Never overwritten.** A changed statement gets a new version with `supersedes_id` and `change_reason`. A re-uploaded document produces a new version of the same statement, whose evidence points at the new document version; the old version and its evidence remain.
- **Idempotent.** Identical content is not re-recorded. A version derived by a rule (dispute) or an analyst remembers the extraction it was based on, so re-extracting that same content changes nothing.
- **Later stage wins within a run.** E.g. metrics recomputed by the financial stage with complete inputs.
- **Withdrawn, not deleted.** Statements a stage no longer produces in a later run get a `withdrawn` version.
- **Analyst corrections persist.** A new extraction is recorded only when the extracted content itself changed. It is then flagged `analyst_review_required`, an `extraction_changed_after_review` event is written, and the coverage row requires analyst action.

### API (`/api/v2`)

All endpoints are authenticated and workspace-scoped (another tenant's data returns 404). Roles follow `diligence/policy.py`: Viewer is read-only, Founder has no access.

| Method | Path | Purpose |
|---|---|---|
| GET | `/decisions/{id}/statements?kind=&module=&classification=&include_withdrawn=` | Current statements |
| GET | `/statements/{id}` | Full trace: every version with exact evidence, links in and out, audit events |
| POST | `/statements/{id}/classification` | Reclassify (reason required; class invariants enforced) |
| POST | `/statements/{id}/verification` | `analyst_verified` / `rejected` / `disputed` / `unverified` (reason required) |
| POST | `/statements/{id}/comments` | Comment |
| POST | `/decisions/{id}/statements` | Add missing information or an analyst conclusion. Document quotes are verified verbatim. Call / interview / note sources are recorded and can never be verified facts. Calculations need inputs; interpretations need a basis |
| POST | `/statements/{id}/links`, `/evidence-links/{id}/retract` | Link and retract (audited) |
| GET | `/decisions/{id}/coverage` | Coverage matrix |
| POST | `/decisions/{id}/coverage/assess` | Recompute the coverage matrix |
| POST | `/decisions/{id}/coverage/{req}/not-applicable`, `…/reinstate` | Analyst override (audited) |
| GET | `/decisions/{id}/information-requests` | Prioritised information requests |
| GET | `/decisions/{id}/documents/{doc}/evidence-comparison` | What happened to each evidence item between two versions of a document |

### Integration

- Every saved diligence stage is projected into the store in the same transaction (`agent_runtime/tools.diligence_save_stage`).
- After the memo stage the completeness engine runs.
- The existing run, memo and decision-gate behaviour is unchanged. Phase 7 moves the decision engine onto the store.

## 6. Known limitations

- **Support checks are lexical.** "Evidence supports the claim" means: the quote is verbatim in the source, plus the lexical relevance screen. It is not semantic entailment. A quote that shares words with a claim but contradicts it can still pass (documented since Phase 4B).
- **Source dates are empty for data-room documents.** The upload does not carry an "as of" date, so recency uses fiscal periods and document versions. `source_date` is populated for analyst-recorded sources and will be for web snapshots.
- **Probe terms are keywords.** `extraction_pending` can be a false positive. It always routes to analyst review and is never treated as an answer.
- **Most kinds re-key cleanly; three do not.** Finding keys use stage + topic + ordinal, so a model that renames topics between runs withdraws the old finding and creates a new one (no history is lost). Objection and response keys include a text hash, so a re-worded objection is a new statement.
- **No UI yet.** Analyst control is API-only; the analyst workspace UI is Phase 8.
