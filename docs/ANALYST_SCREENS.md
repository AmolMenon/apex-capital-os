# Analyst screens: profile & team, evidence explorer, model inputs

Three deal-workspace tabs that sit on APIs that already existed (plus one new endpoint, analyst corrections).
Tested end to end in a browser against a local instance: `frontend/e2e/deal-screens.spec.ts`.

## Profile & team (`components/workspace/ProfileTeamTab.tsx`)

- **Deal profile**: company fields and round terms (stage, round, instrument, currency, round size, cheque,
  pre-money, target ownership, lead investor, source). Only changed fields are sent. Each save carries the
  profile version it was based on (`expected_version`), so a concurrent edit is refused rather than overwritten.
- **Deal team**: add workspace members with a deal role (lead, analyst, partner, reviewer, observer); remove them.
- **Founders and management**: add, edit and mark as former (records are kept). Each person has a *basis*
  (analyst input, management claim, verified). Equity defaults to a management claim.
- Round terms appear in the IC report as recorded by the deal team, not as verified facts (unchanged behaviour).

APIs: `GET/PATCH /api/v2/decisions/{id}/profile`, `GET/POST /decisions/{id}/team`, `POST /team/{member}/remove`,
`GET/POST /decisions/{id}/people`, `PATCH /people/{id}`, `POST /people/{id}/deactivate`, `GET /deals/options`.

## Evidence explorer (`components/workspace/EvidenceExplorerTab.tsx`)

- Lists every statement in the deal's evidence store, with counts by classification and the number that need
  analyst review.
- **Filters**: free-text search, kind, module, classification, verification, flag (needs review, corrected),
  and an option to include withdrawn statements.
- **Traceability, per statement**:
  - current classification, verification, confidence, value, period and version;
  - each source behind the current version: document or call, location, provenance, reliability, the exact quote
    and whether the quote was found verbatim in the source;
  - related statements (supports, contradicts and so on);
  - the full version history, original extraction included;
  - the audit trail.
- **Analyst actions**:
  - verify or dispute (analyst_verified, disputed, rejected, unverified);
  - reclassify;
  - comment;
  - **correct**, which is new.

  Each action needs a reason and creates a new version or event. Nothing is overwritten.

**New: analyst correction.** The endpoint is `POST /api/v2/statements/{id}/correction` (body: `text`, `value`, `unit`,
`period`, `reason`; the reason must be at least 10 characters). It:
- appends an analyst version marked `analyst_corrected`, recording which fields were corrected;
- records a `corrected` event with each field's old and new value;
- keeps the extracted version and its evidence in the history;
- does nothing when the values are unchanged;
- is refused for withdrawn statements (409 `NOT_CORRECTABLE`) and for roles without write access (403);
- **keeps text and value aligned**: a value correction is refused (422 `TEXT_VALUE_MISMATCH`) when the resulting
  text still states the old value and does not state the new one. Correct the text in the same action. The check
  (`backend/evidence/numbers.py`) recognises plain and grouped numbers (Indian and western grouping), ratios
  written as percentages ("42%", "42 per cent") and exact crore/lakh/million/billion multiples. Text that states
  no number (qualitative) does not block a value-only correction. Nothing is stored when a correction is refused.

The Evidence tab warns before saving when the text still states the old value, and offers "Replace the number in
the text", which keeps the way the number was written (a percentage stays a percentage).

Implementation: `EvidenceStore.correct` (`backend/evidence/store.py`). Test:
`test_analyst_correction_keeps_the_original` (`backend/tests/test_evidence_store.py`).

## Model inputs (`components/workspace/ModelInputsTab.tsx`)

- Lists saved models (latest version of each), and opens a model with its stored run.
- **Model kinds**: scenarios, cap table and round, exit returns, cohorts, inventory ageing, FX and analysis config.
  Market sizing stays on the Market tab.
- **Transparent assumptions**: every input value is listed by path and can be edited. A JSON editor is used for
  structural changes (adding a scenario, a holding or a cohort); invalid JSON is caught before anything is sent.
- **Preview** computes without storing. **Save** stores a new model version and its calculation run. Earlier
  versions are kept.
- **Outputs**: each calculation shows its value, validation status and issues, formula and formula version, the
  inputs used and the assumptions stated.
- **Guard against example data**: new models start from an example *structure* for the chosen kind, with a visible
  warning that the values are examples. Saving requires a stated source for the assumptions (at least 10
  characters), which is stored as the model's notes.

- **Assumption order**: a saved model reopens with its assumptions in the order they were entered (stored in
  `fin_models.inputs_ordered`, migration `s5f6a7b8c9d0`). Models saved before that migration still list keys in
  database order.

**Funding requirement (scenario engine, formula version 2).** For each scenario:

- `funding_requirement:{scenario}` = max(0, buffer months x fixed costs at the cash trough - minimum projected
  cash). It is the cash to raise now so that the lowest point of the projection still leaves the stated buffer.
  It is reported **only when the scenario reaches EBITDA break-even within the horizon**.
- When a scenario does not break even, `funding_requirement:{scenario}` is `unavailable` (no value) and states
  why: EBITDA and cash in the last month are shown, and the business is still burning cash, so the total need
  cannot be determined from this horizon. A separate calculation,
  `funding_shortfall_within_horizon:{scenario}`, gives the same formula as a **lower bound** and is labelled
  "LOWER BOUND, not a funding requirement".
- The earlier definition (version 1) added the full buffer whenever cash dipped below the opening balance and
  ignored the depth of the trough. It could show the bear case with the same figure as the base case. Stored runs
  keep their formula version, so old results can be told apart.

APIs: `GET /financial-engine`, `GET/POST /decisions/{id}/fin-models`, `GET /fin-models/{id}`,
`POST /decisions/{id}/fin-models/preview`.

## Portfolio and Memory placeholders: audit

| Page | Backend / data model | Defined workflow | Decision |
|---|---|---|---|
| Portfolio | None (no portfolio-company, holding or fund model) | None | Not built. Removed from the navigation; the route still shows a "not available" notice |
| Memory | None (no cross-deal search API). Per-deal decisions exist on each deal | None defined beyond "search past decisions" | Not built. Removed from the navigation; the route still shows a "not available" notice |

Building either now would mean inventing the workflow. A natural first Memory workflow, if wanted, is a
cross-deal log of IC decisions with their reports and rationale. It needs one read-only API over existing IC
review decisions. Agree the workflow before building it.

## Known limitations

- The text/value check recognises common written forms only. A number written in words ("forty-two per cent") or
  rounded differently ("about 40%") is not recognised, so such a correction is accepted; the original stays in the
  history.
- Models saved before migration `s5f6a7b8c9d0` reopen with keys in database order. Saving them again stores the
  entered order.
- The funding requirement is undefined beyond the projection horizon by design. Extend the horizon to size the
  need for a scenario that breaks even late.
