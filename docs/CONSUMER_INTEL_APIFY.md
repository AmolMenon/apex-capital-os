# Consumer Intelligence: Apify integration (code-only, INACTIVE)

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
| Account free credit (amount, renewal, behaviour at exhaustion) | **NOT VERIFIED.** Doing so needs an authenticated call, which is a forbidden external request, and apify.com and docs.apify.com are unreachable from the session. |
| Apify API v2 endpoints and fields | **NOT VERIFIED.** They are implemented from prior knowledge, and every response is shape-checked (§3). |
| Candidate Actors (pricing, implementation, proxies, login) | **NOT EVALUATED.** Their Store pages were unreachable. The registry is empty and no Actor is pre-approved. |

Per your instruction, the integration stays inactive: account access could not be verified.

## 2. Policy encoded in code

| Rule | Enforcement |
|---|---|
| Only sources already permitted | Each Actor entry declares platforms within `youtube`, `web`, `forums`, `rss`, `blogs`, `news`. `allowed_input_hosts` must be YouTube hosts or approved allowlist domains of the same workspace. Every URL in the Actor input must be on those hosts. Dataset records from any other host are dropped (`apify_out_of_scope_item_dropped`). |
| Never fill coverage gaps | Hosts for Instagram, Facebook, X/Twitter, TikTok, LinkedIn, Amazon, Flipkart, Nykaa, Myntra, Trustpilot, Telegram and Threads are refused in entries, inputs and outputs. |
| Free Actors only | `pricing_model` must be `free`, enforced by the API schema, the policy and a database CHECK constraint. Paid, pay-per-result and rental Actors cannot be registered. |
| Hard monthly budget | `APIFY_MONTHLY_BUDGET_USD` defaults to `0`, which blocks every run. A value above 0 requires `APIFY_BUDGET_VERIFIED_AT` (startup validation), and an unverified budget counts as 0. Before each start, under a database-wide lock: this month's reported usage (or reserved caps) plus the run's cap must be within the budget, **and** Apify's own reported monthly usage plus the cap must be within min(budget, the account's max monthly usage). When credit runs out, new runs are blocked (`apify_budget_exhausted`). |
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
2. **Verify the free allowance** in the Apify Console, from the account itself:
   - the monthly free credit amount;
   - whether it renews monthly;
   - what happens when it is exhausted on the Free plan.

   Also set the account's own usage limit in the Console to that amount, if the Console offers one.
3. **Verify the API contract** against docs.apify.com:
   - the endpoints;
   - the `usageTotalUsd` and `defaultDatasetId` fields;
   - the limits endpoint;
   - `maxTotalChargeUsd`;
   - Bearer authentication.

   Update `client.py` if anything differs.
4. **Evaluate candidate Actors** from their own Store pages and source code: YouTube public comments and replies, approved public websites and forums, and RSS-compatible sources. Accept only Actors that meet all of these:
   - free;
   - open-source, or with a documented implementation;
   - using the official API or plain public HTTP;
   - no Apify Proxy or residential proxies;
   - no login or cookies;
   - no fingerprinting or stealth.

   Record each one through `POST /apify/actors`, and have a second person approve it.
5. **Configure the collection worker** (production credentials need your separate approval):
   - `APIFY_TOKEN` as a secret environment variable;
   - `APIFY_MONTHLY_BUDGET_USD` equal to the verified free allowance;
   - `APIFY_BUDGET_VERIFIED_AT`;
   - the live-collection approval settings from `CONSUMER_INTEL_INGESTION.md` §6.
6. **Create one subscription per company and Actor**, then request activation, approve and activate it. Dataset mode can be used first to ingest a dataset produced by hand.

## 6. Limitations
- The free allowance, the API contract and every candidate Actor are unverified (§1).
- Budget enforcement depends on Apify reporting usage. Between start and finish, the reserved cap is counted in its place.
- `maxTotalChargeUsd` constrains pay-per-event charges. For free Actors, compute cost is bounded only by timeout × memory, so the reviewer must set a cap consistent with those.
- One Apify account is shared by all workspaces, so the budget is account-wide. Each run is attributed to its workspace and subscription in `ci_apify_runs`.
