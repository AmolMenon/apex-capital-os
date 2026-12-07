# Consumer Intelligence: Apify integration (code-only, INACTIVE)

> **Live starts disabled (2026-12-07).** This connector can no longer start a live Actor run. The deal owner
> decided this because it has not been integrated with the authoritative collection policy
> (`docs/CONSUMER_COLLECTION_POLICY.md`, `backend/consumer_intel/collection_policy.py`) or with per-collection
> approvals and approval reservations. Its own approvals (two-person Actor and subscription approval, an approved
> budget) are no longer enough.
>
> - Every start is refused with `apify_legacy_live_collection_disabled`: in the connector, in its client and in
>   its HTTP transport. Activating a subscription that would start runs is refused by the API
>   (`APIFY_LEGACY_LIVE_COLLECTION_DISABLED`), and `GET /api/v2/consumer-intel/apify/status` reports the reason
>   under `live_collection`.
> - Still possible: reading the dataset of an existing run (`config.dataset_id`), finishing a run started before
>   this decision, aborting a run, and every historical record.
> - Consumer discovery (`consumer_intel/discovery`) is the only permitted live collection route.
>
> The rest of this document describes the connector as built, for the record.

Status (2026-12-05):

**Inactive.** The foundation is built and tested only against a synthetic, loopback mock of the Apify API.
- No Actor has been started.
- No credits have been consumed.
- No request has reached Apify.
- No credential is configured anywhere the application runs.

## 1. Verification results (what could and could not be checked)

| Item | Result |
|---|---|
| `APIFY_TOKEN` in the build session | **Not configured.** GitHub repository secrets are not passed into the session. |
| `APIFY_TOKEN` as a GitHub repository secret | **Not verifiable from the session.** Listing secret names is refused (HTTP 403). The manual workflow `Apify secret existence check` can confirm it (see §5). |
| Application token detection | **Works.** `scripts/ci_apify_status.py` and `GET /api/v2/consumer-intel/apify/status` report `{"configured": true/false}` only. Locally the result was `false`. |
| Account and spend | Paid Apify account (as you stated). The approved total spend is **USD 15**, enforced in code as a lifetime cap. The account's balance and limits are not verified from the session: that would need an authenticated call, which is a forbidden external request. |
| Apify API v2 endpoints and fields | **NOT VERIFIED.** They are implemented from prior knowledge, and every response is shape-checked (§3). |
| Candidate Actors (pricing, implementation, proxies, login) | **NOT EVALUATED.** Their Store pages were unreachable. The registry is empty and no Actor is pre-approved. |

Per your instruction, the integration stays inactive: account access could not be verified.

## 2. Policy encoded in code

| Rule | Enforcement |
|---|---|
| Only sources already permitted | Each Actor entry declares platforms within `youtube`, `web`, `forums`, `rss`, `blogs`, `news`. `allowed_input_hosts` must be YouTube hosts or approved allowlist domains of the same workspace. Every URL in the Actor input must be on those hosts. Dataset records from any other host are dropped (`apify_out_of_scope_item_dropped`). |
| Never fill coverage gaps | Hosts for Instagram, Facebook, X/Twitter, TikTok, LinkedIn, Amazon, Flipkart, Nykaa, Myntra, Trustpilot, Telegram and Threads are refused in entries, inputs and outputs. |
| Pricing | `free`, `pay_per_result` or `pay_per_event` only, enforced by the API schema, the policy and a database CHECK constraint. **Rentals are refused**: their fees are charged outside individual runs, so they cannot be held under a per-run cap. |
| Hard total budget: USD 15 | `APIFY_TOTAL_BUDGET_USD` defaults to `0`, which blocks every run, and is set to `15` at activation. A value above 0 requires `APIFY_BUDGET_APPROVED_AT` (startup validation), and an unapproved budget counts as 0. Before each start, under a database-wide lock, the all-time total of reported usage (or reserved caps for runs whose usage is not yet known), across every month and workspace, plus this run's cap must be ≤ 15. Where Apify reports an account usage limit, Apify's reported monthly usage plus the cap must also fit within it. Once the USD 15 is used up, new runs are blocked automatically (`apify_budget_exhausted` / `apify_account_limit_reached`). |
| Per-run limits | Pinned build (never `latest`), `timeout`, `memory`, `maxItems`, `maxTotalChargeUsd` = the reviewed per-run cap. If Apex sees a run overrunning, it aborts it. |
| No proxies, logins or fingerprinting | Input keys containing `proxy`, `cookie`, `session`, `login`, `password`, `credential`, `fingerprint`, `stealth`, `userAgent`, `captcha`, `residential`, `headers`, `authorization`, `bypass`, `evasion` or `antiblock`/`antibot` are refused, and `proxyConfiguration` is always forced to `{"useApifyProxy": false}`. Approval also requires the reviewer to confirm `no_proxy`, `no_login_or_cookies` and `no_fingerprinting_or_stealth`. |
| No double spending | The cap is reserved in `ci_apify_runs` before the start request, and start requests are never retried. A refused start (4xx, including 402) releases the reservation. If the outcome is unknown (network error or 5xx), the run is marked `start_unknown` and the subscription is blocked until an operator reviews it. An interrupted ingestion resumes from the recorded dataset offset without a second start. |
| Two-person review | An Actor entry starts `pending`. A different Admin or Partner approves it, recording terms and implementation review dates, the reviewer, notes and all six confirmations. The policy is re-validated at approval **and at every run**, so a tampered or out-of-date entry is refused. |

## 3. Credentials
- The token is read from the collection worker's `APIFY_TOKEN` environment variable at run time only. It is **not** a setting, and it is never stored, logged or returned.
- `ApifyToken` is an opaque wrapper: its repr and str are redacted, pickling it fails, and its value is used only for the `Authorization: Bearer` header, never in a URL.
- The secret guard recognises the `apify_api_…` token format, so the token is rejected in any configuration field and redacted from text.
- Subscriptions for `apify_actor` cannot carry a `secret_ref`.
- The GitHub workflow passes only the boolean `secrets.APIFY_TOKEN != ''`, never the value.

## 4. Components

| Component | Path |
|---|---|
| Token handling | `consumer_intel/apify/credentials.py` |
| API client (goes through the policy fetcher: live gate, api.apify.com scope, SSRF/DNS pinning, rate limit, circuit breaker, redaction). **The API contract is unverified**; any shape mismatch is reported as a contract violation. | `consumer_intel/apify/client.py` |
| Entry, input and output policy; dataset mapping | `consumer_intel/apify/policy.py` |
| Budget and run ledger | `consumer_intel/apify/ledger.py` |
| Connector (source `apify_actor`): run mode, plus dataset mode that ingests an existing dataset without starting an Actor | `consumer_intel/apify/connector.py` |
| Tables `ci_apify_actors` and `ci_apify_runs` (additive; no app-role DELETE) | migration `h4c5d6e7f8a9` |
| API: `GET /apify/status`; `POST/GET /apify/actors`; `POST /apify/actors/{id}/approve` and `/revoke`; `GET /apify/runs` | `routes/v2_consumer_intel.py` |
| Presence-only token check; no network | `scripts/ci_apify_status.py`, `.github/workflows/apify-secret-check.yml` (manual) |

Items enter the common pipeline unchanged. That covers term matching, thread context, pseudonymised authors, idempotent inserts and cross-source duplicate linking: a comment collected by both Apify and the official YouTube connector is linked, not duplicated. Provenance is recorded as `discovered_via = apify:<actor>@<build>`.

## 5. Activation steps (each needs your explicit approval)
1. **Confirm the secret.** Run the manual workflow `Apify secret existence check`. It prints only configured / not configured.
2. **Set the account-side limit.** In the Apify Console, set the account's own usage limit to USD 15 or less, if the Console offers one. Apex then enforces the cap twice: in its own ledger and through Apify's reported limit.
3. **Verify the API contract** against docs.apify.com:
   - the endpoints;
   - the `usageTotalUsd` and `defaultDatasetId` fields;
   - the limits endpoint;
   - `maxTotalChargeUsd`;
   - Bearer authentication.

   Update `client.py` if anything differs.
4. **Evaluate candidate Actors** from their own Store pages and source code: YouTube public comments and replies, approved public websites and forums, and RSS-compatible sources. Accept only Actors that meet all of these:
   - free, pay-per-result or pay-per-event (no rentals), with a per-run cap that fits within the remaining budget;
   - open-source, or with a documented implementation;
   - using the official API or plain public HTTP;
   - no Apify Proxy or residential proxies;
   - no login or cookies;
   - no fingerprinting or stealth.

   Record each one through `POST /apify/actors`, and have a second person approve it.
5. **Configure the collection worker** (production credentials need your separate approval):
   - `APIFY_TOKEN` as a secret environment variable;
   - `APIFY_TOTAL_BUDGET_USD=15`;
   - `APIFY_BUDGET_APPROVED_AT` (date of your approval);
   - the live-collection approval settings from `CONSUMER_INTEL_INGESTION.md` §6.
6. **Create one subscription per company and Actor**, then request activation, approve and activate it. Dataset mode can be used first to ingest a dataset produced by hand.

## 6. Limitations
- The API contract and every candidate Actor are unverified (§1).
- The USD 15 cap counts only runs Apex starts. Runs started by hand in the Apify Console are invisible to the ledger, so the account-side limit (activation step 2) is the guard for those.
- Budget enforcement depends on Apify reporting usage. Between start and finish, the reserved cap is counted in its place.
- `maxTotalChargeUsd` constrains pay-per-event charges. For free Actors, compute cost is bounded only by timeout × memory, so the reviewer must set a cap consistent with those.
- One Apify account is shared by all workspaces, so the USD 15 budget is account-wide. Each run is attributed to its workspace and subscription in `ci_apify_runs`.
