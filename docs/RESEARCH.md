# Governed research (M5)

External research reaches a deal only through a registered **research connector**. Every source is registered with
where it came from, when, how good it is and what became of it. Code: `backend/research/` and
`backend/routes/v2_research.py`. UI: the deal's **Research** tab. Tests: `backend/tests/test_research_governed.py`
and `backend/tests/migrations/test_v8_governed_research_migration.py`.

All validation so far uses the **offline connector and synthetic data** only. No live collection has been run, and
none may be run without separate approval.

## Connectors

| Connector | Status | What it does |
|---|---|---|
| `offline_fixture` | implemented | Reads synthetic packs from `research/fixtures/*.json`, in pages. No network, no cost. Refused outside development and test. |
| `web_page` | implemented, **never run live** | Fetches analyst-listed URLs through the consumer-intelligence `PoliteFetcher`: no cookies or login, robots.txt obeyed, per-host rate limit, and destinations re-checked on every request. External hosts are refused until live collection is approved (`CI_LIVE_COLLECTION=enabled` plus a recorded approval timestamp) and the host is on the run's allowlist. In development and test it reaches loopback hosts only. A page refused by `robots.txt`, too large, redirected or behind an open circuit is skipped and logged, and the run continues; scope and safety refusals stop the run. Each request has a total deadline (`CI_REQUEST_DEADLINE_SECONDS`). Pages not fetched are counted (`not_fetched`) and make the run `partial` (M10, `docs/RESEARCH_PIPELINE.md`). |
| `consumer_intel` | delegated | Reviews, Reddit, YouTube and social media are collected by the Consumer Intelligence module, which has its own approval gate and budget. Its results reach the data room as that module's evidence pack. |
| `news_api`, `industry_reports`, `regulatory_registry`, `founder_registry` | not implemented | No provider has been chosen or approved. They are listed so the gap stays visible, and attempting a run returns 409. |

## Pipeline (`research/service.py`)

1. **Budget gate.** Checked before anything is collected:
   - the run budget must be at most `RESEARCH_MAX_RUN_USD` (2 USD);
   - the worst-case cost (items × cost per item) must fit the run budget;
   - total research spending on the deal must stay within `RESEARCH_MAX_DEAL_USD` (5 USD).

   A run that fails any check is recorded with status `refused` and its reason. Collection also stops if spending
   reaches the budget.
2. **Collection.** Page by page, up to `max_items` (at most 50). Each page, stop and finish is logged in the run.
3. **Source register** (`research_sources`). Each source records:
   - URL and canonical URL (no tracking parameters, no fragment, no `www.`);
   - title, publisher, author and publication date;
   - retrieval time and the content SHA-256;
   - provenance, quality and the reason for the quality grade;
   - staleness threshold, data status (`synthetic` or `live`) and licence.
4. **Deduplication.** Content already collected for the deal is registered as a `duplicate` of the earlier source
   and is not ingested again. The same canonical URL with changed content becomes a new version of the same
   data-room document. A source with no readable content is registered as `failed`.
5. **Provenance.** The company's own website and catalogue are `company_narrative`; every other source type is
   `third_party`. No research source is ever a company record.
6. **Quality** (deterministic, `research/quality.py`).
   - Base grade by source type:
     - regulatory: high;
     - industry report and news: medium;
     - competitor, company and profile pages: low.
   - The grade drops one step for each missing item: publisher, publication date, URL.
   - **Stale** means published longer ago than the type's threshold. An undated source is always stale.
7. **Data room.** Each source becomes a DOCX in the deal's data room. It opens with a provenance header (and a
   SYNTHETIC banner for test content), and the document is tagged with the source's provenance.
8. **Claims.** Each claim a source carries is recorded in the evidence store:
   - The claim needs a verbatim quote, which must be found in the ingested text.
   - A claim whose quote is found is a management claim (company source) or a third-party claim (any other
     source), with verification `source_verified`.
   - A claim whose quote is not found is a `hypothesis`, `unverified`.
   - **No research claim can be a verified fact.** The code asserts this.
   - When ingestion is asynchronous (stored originals, as deployed), claims wait in the source and are recorded by
     the ingestion job when the document is ready.
9. **Conflicts.** A figure is compared with every current figure for the same metric and period:
   - beyond 1%, it is linked as `contradicts`, and marked `disputed` unless its source is more reliable;
   - within 1%, it is linked as `corroborates`.

   Conflicts are listed on the source and counted on the run. Later diligence runs also see research figures in
   their own corroboration and contradiction pass.

## Analyst review

`POST /research-sources/{id}/review` with `accepted`, `rejected` or `reopened` and a reason (append-only; the latest
review is the current state).

- **Rejected:**
  - the source's document is excluded (`doc_exclusions`), so it is no longer searched, scanned, cited or used by
    finance or later diligence runs;
  - its claims are set to `rejected`.
- **Reopened:** the document is included again and its claims return to `unverified`, not to verified.
- **Accepted:** records that the source was reviewed as usable. It does **not** verify the claims, which keep their
  class until they are verified one by one.

Any data-room document can also be excluded or restored directly, with a reason:
`POST /documents/{id}/exclusion` (Data room tab: Exclude / Restore).

## API

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v2/research/connectors` | catalogue with honest statuses |
| GET/POST | `/api/v2/decisions/{id}/research-runs` | list (with total spent) / start (`connector`, `query`, `max_items`, `budget_usd`) |
| GET | `/api/v2/research-runs/{id}` | run, log and its sources |
| GET | `/api/v2/decisions/{id}/research-sources` | register (`status`, `source_type` filters) |
| GET | `/api/v2/research-sources/{id}` | one source |
| POST | `/api/v2/research-sources/{id}/review` | accept, reject or reopen (reason required) |
| POST | `/api/v2/research-sources/{id}/claims` | record claims still pending (normally automatic) |
| POST | `/api/v2/documents/{id}/exclusion` | exclude or restore a data-room document |

Access is limited to members of the deal's workspace. Non-members get 404. Viewers can read only. Archived deals are
read-only.

## Schema (migration `v8c9d0e1f2a3`, additive)

The migration adds four tables:

| Table | Application role may | Notes |
|---|---|---|
| `research_runs` | select, insert, update | no delete |
| `research_sources` | select, insert, update | no delete |
| `research_source_reviews` | select, insert | append-only, enforced by trigger and grants |
| `doc_exclusions` | select, insert | append-only, enforced by trigger and grants |

Downgrade refuses while any of the four tables holds rows.

## Not done

- No live provider for news, industry reports, registries or founder background. Each needs a chosen provider, its
  terms and cost, and approval.
- The web connector has been tested against loopback servers only. The end-to-end path (research, review,
  diligence, IC report) is tested with mock collection in `docs/RESEARCH_PIPELINE.md`; a first live run awaits
  approval there.
- Claims come from what each connector supplies with a source (synthetic packs carry them). Extracting claims from
  a fetched web page needs a model, which comes with the M6 specialists and is not done here.
