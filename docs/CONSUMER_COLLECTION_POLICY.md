# Consumer evidence collection policy

Policy version **2026-12-07**. The deal owner approved it on 2026-12-07. It replaces the earlier rule that Apify could collect only from YouTube, allowlisted websites and forums (`docs/CONSUMER_INTEL_APIFY.md`) for consumer due diligence.

The code that enforces this policy is `backend/consumer_intel/collection_policy.py`. It is the only place that decides whether a source is in scope:

- the planner (`consumer_intel/discovery/discover.py`) uses it to decide what is planned;
- the executor (`consumer_intel/discovery/orchestrator.py`) uses it to decide what is started;
- the older, subscription-based Apify connector (`consumer_intel/apify/`) reads it to refuse every live start (see below).

The policy names no company and is meant for every portfolio company. `tests/test_collection_policy.py` checks that this document and the code agree.

## The only live collection route

Consumer discovery (`consumer_intel/discovery`) is the only route that may start a live Apify Actor run. It is the only route that applies this policy's per-collection approvals, approval reservations, pilot cap and spend checks. Its entry point is the operator command `python -m scripts.apify_live_test collect --approval <file>`.

The older, subscription-based Apify connector (`consumer_intel/apify/`) **cannot start a live run** (decided on 2026-12-07). It was never integrated with per-collection approvals, so its own approvals and budget are not enough. The refusal does not depend on configuration, budget or approval state. It is applied at three points:

1. the connector refuses before any pricing read, spend reservation or start;
2. its client refuses to send a start request;
3. its HTTP transport refuses any request that would start or restart an Actor run, on any host.

This covers the scheduler (`scripts/ci_run_due.py`), the API and a direct call. Each refusal carries the code `apify_legacy_live_collection_disabled` and the reason, which are also shown by `GET /api/v2/consumer-intel/apify/status`.

Reading the dataset of an existing run, finishing a run started before the decision, and aborting a run are still possible.

The switch is the constant `LEGACY_APIFY_LIVE_STARTS` in `collection_policy.py`. No setting can change it, so re-enabling the connector needs a reviewed code change.

## Permitted sources

All sources are subject to the platform's terms, applicable law and public accessibility.

| Source | What may be collected |
|---|---|
| Reddit | public posts and comments |
| YouTube | public videos and comments |
| Instagram | the brand's public posts and the publicly accessible comments on them |
| E-commerce marketplaces | publicly accessible product reviews and ratings, where the marketplace permits it (Amazon, Flipkart, Nykaa, Myntra) |
| The company's own website | product pages, product claims, FAQs, policies and customer reviews shown on the site |
| Open web | press coverage, founder interviews, independent reviews and category discussions |

Outside the policy: Google Maps, Facebook, X, TikTok, LinkedIn, Telegram and Threads. These are never planned or collected, whatever Actor is configured.

## Exclusions

These do not change by configuration:

- No private accounts or private groups.
- No content behind a login or any other access control.
- No bypassing of access controls, rate limits or platform restrictions.
- No restricted personal information about individuals.
- No comments on paid Instagram ads. They are not publicly accessible, so they are recorded as a **source limitation** and are never collected.
- No Actor input carries proxy, cookie, login, session or evasion settings.

## Cost responsibility

Every Actor in `consumer_intel/discovery/actors.json` declares its reviewed pricing:

- the pricing model;
- who pays platform usage (compute and proxy);
- the highest reviewed price per charge event;
- the date of the review.

There are two cost responsibilities:

- `developer_pays_platform`: the Actor's developer pays compute and proxy. Apex pays only the listed price.
- `user_pays_platform`: compute and proxy are billed to Apex's Apify account, on top of any listed price. A run of this kind needs an approval that names this cost responsibility explicitly. An approval for a developer-paid run never covers it.

Apex derives the cost responsibility from Apify's own pricing:

| Apify pricing model | Who pays platform usage |
|---|---|
| Free | the user |
| Pay per result | the developer |
| Pay per event | the developer, unless `isPPEPlatformUsagePaidByUser` is true, in which case the user |
| Monthly rental | refused outright |

Just before every live run, Apex reads the Actor's current pricing from Apify. This is a read-only request and costs nothing. The run is refused if any of the following applies:

- the declaration was never reviewed;
- the pricing model or cost responsibility has changed;
- a charge event costs more than its reviewed ceiling;
- Apify has added a charge event that was not reviewed.

After the run, Apex checks Apify's reported platform-usage billing against the approval. A mismatch stops the collection.

Reviewed today: `clearpath/reddit-search-scraper`, which is pay-per-event with `developer_pays_platform`. It was reviewed on 2026-12-06 from the Actor's metadata and the 10-record pilot run.

No other Actor has been reviewed. Their live runs are refused until someone reviews them.

## Approvals

Every paid Actor run needs a **collection-specific approval**. An approval:

- names the brand, the Actor, the exact queries or targets (no wildcards), the record limit per run, the maximum spend per run, and the cost responsibility;
- has a reference and an approval date;
- can be used for one collection only, and a second collection that presents the same reference is refused.

Example:

```json
{
  "ref": "CI-<company>-<yyyymmdd>-01",
  "approved_on": "2026-12-07",
  "brand": "<brand>",
  "source_kind": "reddit",
  "actor_id": "clearpath/reddit-search-scraper",
  "scope": ["\"<brand>\""],
  "max_records": 10,
  "max_spend_usd": "0.05",
  "cost_responsibility": "developer_pays_platform"
}
```

When a run starts:

- Apex sends Apify the lower of the requested limits and the approved limits, as `maxItems` and `maxTotalChargeUsd`.
- A planned run that no approval covers is recorded with status `blocked_policy` and the reason "blocked by the collection policy (no_collection_approval)". Nothing is started for it.
- The run summary lists which approval authorised which job.

Approvals are supplied by an operator through `python -m scripts.apify_live_test collect --approval <file>`. To check a run without starting it, use `preflight`, which is read-only. The web API does not accept approvals, so a live run started through the API is refused.

### Single use, also under concurrent requests

When a live collection is created, each of its approvals is **reserved** by a row in `ci_approval_reservations`. The approval reference is unique in that table, so the database lets only one collection hold a given approval:

- If two requests present the same approval at the same moment, both may pass the early "already used?" check, but only one can insert the reservation. The other gets `APPROVAL_ALREADY_USED`, and nothing it created is kept.
- All the approvals of one request are reserved together or not at all.
- Reservations are append-only: the runtime role cannot update or delete them, and a trigger blocks it for every role.
- The executor reads a collection's approvals from its reservations, not from the request.

Reservations are never removed. A cancelled or failed collection keeps its approvals used. The database migration that created them refuses to be reversed while any exist.

A collection is also **claimed** before it executes: its status moves from `queued` to `discovering` in one atomic update. If the same collection is submitted twice, only one caller executes it.

## Scale before a platform's terms are verified

While a platform's terms of use have not been verified for commercial use, its collections stay at pilot scale: at most 25 records and USD 0.25 per Actor run.

This is an **internal operating cap**. Apex chose it to keep exposure small while the terms are unverified. It is:

- **not** a finding that the platform's terms permit the collection;
- **not** permission from the platform;
- **not** evidence of compliance.

Collecting 25 records is not more permitted than collecting 2,500. The cap only limits how much is collected, and spent, before someone has read and recorded the platform's terms.

The cap is enforced twice, both times before any Actor starts:

1. When the collection is created. An approval whose record limit or maximum spend is above the cap is refused (`APPROVAL_INVALID`, `scale_requires_terms_verification`). No collection is created and no approval is reserved.
2. Just before each Actor run, inside `authorise_run`. This catches a platform whose verification was withdrawn after the collection was created.

The cap is not changed by configuration. Changing it needs the deal owner's approval and a reviewed change to `collection_policy.py`.

**Reddit's commercial-use terms are not verified** (see `docs/CONSUMER_INTEL_REDDIT_ACCESS.md`). Reddit collection must not scale until they are. The other platforms' terms are not yet recorded as verified either, so the same pilot limits apply to them.

A verification is recorded only through a reviewed change to `collection_policy.py` (`Source.terms_verified`).

## Spend: the budget hierarchy

Spend is governed by four layers. A run starts only if every layer allows it.

| Layer | What it is | Status |
|---|---|---|
| 1. Global ceiling | USD 15.00 on all live Apify spend Apex records | Implemented. Fixed in code. |
| 2. Per-company budget | the most one company's live collections may spend in total | Implemented as an existing limit, at or below the global ceiling. Not a spending authority. |
| 3. Per-collection approval | the Actor, exact scope, record limit, maximum spend and cost responsibility for one collection | Implemented. Single use. |
| 4. Spend ledger | what each run reserved and what Apify reported it cost | Implemented. |

### 1. Global ceiling

USD 15.00 is a **hard ceiling** on all live Apify spend that Apex records. It covers every path and every workspace:

- the older connector's ledger (historical; it can no longer start runs);
- live discovery runs;
- the USD 0.00799 spent on the 2026-12-06 Reddit pilot before any ledger existed.

No setting can raise it. It is a ceiling, not an approval to spend: every live collection still needs its own approvals.

USD 15.00 is appropriate while consumer due diligence runs at pilot scale for one company.

### 2. Per-company budget

The per-company limit (`max_spend_per_company_usd`) already existed. It defaults to USD 5.00 and can never exceed the global ceiling.

It is a **limit, not an authority**: it never permits a run that the global ceiling or an approval does not. It is checked:

- when a collection is created;
- again just before each Actor run, under the budget lock, against the company's recorded spend.

No portfolio-wide spending authority exists. Before consumer due diligence runs for several portfolio companies, the deal owner should decide:

- each company's budget;
- who approves it;
- whether the global ceiling should change.

This file and `HARD_SPEND_CEILING_USD` would then change together.

### 3 and 4. Approval and ledger, and how they are checked

Just before each live Actor run, Apex:

1. reads the Actor's current pricing (read-only);
2. takes the budget lock (a database advisory lock, also used by the older connector's ledger, so concurrent reservations are serialised);
3. checks the approval, the pilot cap, the global ceiling and the company budget;
4. records the run's maximum charge as reserved spend and commits, which releases the lock;
5. starts the Actor.

The reservation is replaced by Apify's reported cost when the run finishes. A start request is sent once and never retried, because a timed-out or failed request may still have started a paid run.

- If Apify refuses the start with a 4xx response, no run exists and the reservation is released.
- If the outcome is unknown (no response, a timeout, a 5xx response or an unexpected body), the maximum charge stays reserved.

Apex never assumes a run cost nothing.

## Collection outcomes

Every planned source ends with one status. Each status maps to one coverage outcome, shown in the API (`coverage` on each job and run-level counts) and in the report (`4_collection_coverage.by_outcome` and `5b_sources_not_collected`).

| Status | Coverage outcome | Meaning |
|---|---|---|
| `succeeded`, `partial` | collected | the dataset was read |
| `blocked_policy`, `blocked_budget` | blocked by policy | refused by the collection policy, an approval or a spend limit before anything started. This is a decision, not a failure. |
| `not_found` | not found | the source was not discovered (no profile, no listing, no posts) |
| `inaccessible` | inaccessible | it exists but is not publicly accessible (Instagram ad comments) |
| `unsupported` | not supported | Apex has no collector for it |
| `failed` | collection failed | a technical failure: start, run, authentication or dataset retrieval |
| `skipped`, `cancelled` | not run | the job limit was reached, or the analyst cancelled |
| `unavailable` | unclassified | rows recorded before 2026-12-07, when these outcomes shared one status |

A source blocked by policy is never reported as a technical failure, and a technical failure is never reported as a policy decision.

## Changing this policy

Change `collection_policy.py`, this document and `tests/test_collection_policy.py` together, and record the decision and its date.
