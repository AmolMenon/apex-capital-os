# Stage 5: approval-gated live collection test (prepared, NOT executed)

**Status:** prepared on 2026-12-08. **Not run.** Running it needs the deal owner's explicit approval, a filled-in
approval file kept outside the repository, and an Apify credential in the operator's own shell. Nothing in this
repository starts it.

## What it is

One Reddit collection for one brand: one exact query, 10 records at most, 0.05 USD at most. It is the smallest run
that tests the live path end to end:

- authentication;
- the pricing check against the reviewed declaration;
- approval reservation;
- the Actor run with `maxItems`, a timeout and `maxTotalChargeUsd`;
- dataset pagination;
- ingestion, pseudonymisation and de-duplication;
- analysis;
- coverage reporting;
- the Consumer Intelligence Report.

Reddit is chosen because it is the only source whose Actor (`clearpath/reddit-search-scraper`) has reviewed pricing.
Pricing was reviewed on 2026-12-06: pay per event, platform usage billed to the developer.

## Limits (all within the existing policy)

| Limit | This test | Policy |
|---|---|---|
| Records per run | 10 | pilot cap 25 while Reddit's terms are unverified |
| Spend per run | 0.05 USD (also sent to Apify as `maxTotalChargeUsd`) | pilot cap 0.25 USD |
| Spend per collection | 0.05 USD (`--max-spend` and `--confirm-spend` must match) | 2.00 USD |
| Spend per company | adds at most 0.05 USD | 5.00 USD |
| Global live ceiling | adds at most 0.05 USD | 15.00 USD across all live collection |
| Runtime | 180 s | live-test ceiling 300 s |
| Approvals | one, single use, reserved in the database | single use |

Every other source (web search, website crawl, Amazon, Instagram, YouTube) has no approval. Each is recorded as
**blocked by the collection policy**, which is a decision and not a failure, and nothing is started for it. A paid
run whose start is ambiguous is never retried. The legacy connector stays blocked.

## Prepared and checked without running anything

| Check | Result (2026-12-08) |
|---|---|
| Template `docs/validation/live_collection_approval.TEMPLATE.json` used as is | refused by the policy (`approval_invalid: ref`) |
| A filled-in copy (10 records, 0.05 USD, developer-paid) | parses as a valid approval |
| `preflight` and `collect` without a credential | `REFUSED: No Apify credential is configured` (before any network call) |
| The same live code path against the mock transport | `test_live_run_requires_explicit_spend_confirmation_and_company_cap` passes. It needs spend confirmation and an approval; records are marked `apify_live` / unverified |
| Stage 5 validation (mock) | 36/38 pass, 2 known limitations; see `docs/CONSUMER_VALIDATION.md` |

No live check was run: not even the free `check` command, which calls Apify's API.

## Steps for the operator, after approval

1. **Approval.** Copy the template **outside the repository**, then fill in:
   - `ref`;
   - `approved_on`;
   - `brand`;
   - `scope` (the exact query, with quotes, e.g. `"Brand Name"`).

   Keep 10 records, `0.05` and `developer_pays_platform`.
2. **Deal.** In the local app, create or choose the deal for this brand and note its id.
3. **Credential.** Put the credential in the current shell only, with `export APIFY_API_TOKEN=…`. Never put it in
   `.env`, in Git or in chat.
4. **Read-only checks.** These start no Actor run:
   - `python -m scripts.apify_live_test check`. It authenticates, reads Actor metadata and compares pricing. Stop if
     Reddit shows `review=CHANGED` or anything other than `review=matches`.
   - `python -m scripts.apify_live_test preflight --approval <file> --actor reddit --brand "<brand>" --query '"<brand>"'`.
     It must say the run would be authorised.
5. **The run:**
   ```bash
   python -m scripts.apify_live_test collect --decision-id <id> --brand "<brand>" --approval <file> \
       --max-records 10 --max-spend 0.05 --confirm-spend 0.05
   ```
6. **After the run:** `unset APIFY_API_TOKEN`.

## Pass criteria

- The Reddit job **succeeded**, and its dataset was read. 0 to 10 records is valid; 0 means no public matches.
- Every other source is reported as blocked by policy, not found, inaccessible or not supported, never as a
  failure.
- Spend is at most 0.05 USD, and the run's reported platform-usage billing is DEVELOPER. A mismatch stops the
  collection by design.
- Every stored record has:
  - its provenance: Actor, run, dataset, `apify_live`, `unverified`;
  - a Reddit link;
  - a pseudonymous author key, with no handle anywhere.
- The report shows data status LIVE, flags the sample as anecdotal (fewer than 30 records), and lists the blocked
  sources.

## Abort and failure handling

- If authentication, pricing or preflight fails, stop. Nothing has been spent.
- If the run's start is ambiguous (for example a timeout on start), **do not retry**. Check the Apify console for a
  run, and record it.
- If the run fails after it starts, the records read so far are kept and the job is marked partial or failed with
  the reason. The approval stays used: a new run needs a new approval.

## What must stay out of Git

The filled approval, the credential, run and dataset ids, handles and consumer text all stay in the local database
or the gitignored `backend/live_test_output/`. Report only counts and outcomes.

## What this test will not show

- Ten records say nothing about the brand's market position. They test the pipeline only. (This is the same reason
  the earlier 7-record Reddit pilot is not used for market claims.)
- It does not verify any other Actor. Those need their own pricing reviews and approvals.
