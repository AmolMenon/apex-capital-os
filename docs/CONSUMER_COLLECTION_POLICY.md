# Consumer evidence collection policy

Policy version **2026-12-07**. The deal owner approved it on 2026-12-07. It replaces the earlier rule that Apify could collect only from YouTube, allowlisted websites and forums (`docs/CONSUMER_INTEL_APIFY.md`) for consumer due diligence.

The code that enforces this policy is `backend/consumer_intel/collection_policy.py`. It is the only place that decides whether a source is in scope:

- the planner (`consumer_intel/discovery/discover.py`) uses it to decide what is planned;
- the executor (`consumer_intel/discovery/orchestrator.py`) uses it to decide what is started;
- the generic Apify connector (`consumer_intel/apify/`) uses it for its own, narrower limits.

The policy names no company and is meant for every portfolio company. `tests/test_collection_policy.py` checks that this document and the code agree.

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
- A planned run that no approval covers is recorded as unavailable, with the reason "blocked by the collection policy (no_collection_approval)". Nothing is started for it.
- The run summary lists which approval authorised which job.

Approvals are supplied by an operator through `python -m scripts.apify_live_test collect --approval <file>`. To check a run without starting it, use `preflight`, which is read-only. The web API does not accept approvals, so a live run started through the API is refused.

## Scale before a platform's terms are verified

While a platform's terms of use have not been verified for commercial use, its collections stay at pilot scale: at most 25 records and USD 0.25 per Actor run.

**Reddit's commercial-use terms are not verified** (see `docs/CONSUMER_INTEL_REDDIT_ACCESS.md`). Reddit collection must not scale until they are. The other platforms' terms are not yet recorded as verified either, so the same pilot limits apply to them.

A verification is recorded only through a reviewed change to `collection_policy.py` (`Source.terms_verified`).

## Spend ceiling

USD 15.00 is a **hard ceiling** on all live Apify spend that Apex records. It covers every path and every workspace:

- the generic connector's ledger;
- live discovery runs;
- the USD 0.00799 spent on the 2026-12-06 Reddit pilot before any ledger existed.

No setting can raise it. It is a ceiling, not an approval to spend: every live collection still needs its own approvals.

USD 15.00 is appropriate while consumer due diligence runs at pilot scale for one company. Before the same workflow runs across several portfolio companies, the deal owner should decide on a per-company budget. This file and `HARD_SPEND_CEILING_USD` would then change together.

## Changing this policy

Change `collection_policy.py`, this document and `tests/test_collection_policy.py` together, and record the decision and its date.
