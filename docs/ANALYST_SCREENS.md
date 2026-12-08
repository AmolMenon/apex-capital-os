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
- is refused for withdrawn statements (409 `NOT_CORRECTABLE`) and for roles without write access (403).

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

- A value correction leaves the statement text unchanged (for example, the text "42% reorder" with a corrected
  value of 0.31). Correct the text in the same action when it states the number. The original stays visible in
  the history either way.
- When a saved model is reopened, its assumptions are listed in the order the database returns the keys, not the
  order in which they were entered.
- In the scenario engine, the funding requirement is the buffer only (buffer months x fixed costs) when cash never
  goes negative within the horizon, even if a scenario never breaks even. The bear case can therefore show the
  same funding requirement as the base case. The break-even line flags this with a warning. Review the definition
  before relying on it at IC.
