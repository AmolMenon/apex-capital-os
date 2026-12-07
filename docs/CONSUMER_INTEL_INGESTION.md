# Consumer Intelligence: ingestion layer

Status: **built and tested against synthetic mock servers only. Nothing is active.**
- No live collection has run.
- No external request has been made.
- No real portfolio data or credentials exist anywhere.

Branch: `claude/cool-franklin-fot8zk-consumer-intel` (not merged).

## 1. What this is (and is not)

This is the common ingestion pipeline for every portfolio company. It does four things:
- discovers and collects public posts, comments, replies, reviews and alert hits;
- matches them to each company's terms;
- pseudonymises authors and links duplicates;
- reports coverage honestly.

It then hands new items to downstream intelligence.

**Finding: the downstream systems do not exist.** The request referred to Apex's "existing sentiment, conversation intelligence and monthly reporting systems". None of these exist in the repository; they were planned as Workstream 4 layers L1 to L3. The ingestion layer therefore ends at:
- a **processing hand-off**: items with `processing_status='pending'`, available through `GET /consumer-intel/processing/pending` and `POST /consumer-intel/processing/results`;
- a **monthly ingestion and coverage report** that states plainly that sentiment and conversation intelligence are *not computed*.

## 2. Architecture

```
source (API | RSS | email | manual import | allowlisted crawl/render)
   │   connectors never touch the DB and reach the network only through PoliteFetcher
   ▼
PoliteFetcher ── live gate · scope · robots.txt · token bucket · circuit breaker ·
   │             Retry-After · no proxies/cookies/redirects · size cap · honest UA
   ▼
common pipeline (consumer_intel/pipeline.py)
   validate → per-company term match (exclude vetoes; thread context keeps replies)
   → HMAC author pseudonym → idempotent insert (company, source, external id)
   → cross-source duplicate LINK (canonical URL / normalised text) → batch accounting
   ▼
ci_items (pending)  ──►  hand-off API  ──►  [future L1–L3 intelligence]
   ▼
health (ci_source_health), coverage, monthly report, audit (ci_events)
```

| Module | Purpose |
|---|---|
| `consumer_intel/catalog.py` | Source catalog: an honest capability manifest per source and an explicit list of platform gaps |
| `consumer_intel/fetcher.py` | Policy-enforcing HTTP fetcher |
| `consumer_intel/connectors/official.py` | YouTube, Reddit, Bluesky, Mastodon, Hacker News, Apple reviews, Meta (owned), Google Business Profile (owned), Google Play (owned) |
| `consumer_intel/connectors/feeds.py` | Google Alerts and Talkwalker RSS/Atom, and generic RSS (DOCTYPE/ENTITY refused) |
| `consumer_intel/connectors/email_alerts.py` | `.eml` parsing for Google Alerts, Talkwalker, F5Bot and Social Searcher; Maildir drop folder; gated IMAP poller |
| `consumer_intel/connectors/imports.py` | CSV/JSON manual import with column mapping and presets |
| `consumer_intel/web/` | Scrapy spider (in a child process) and Playwright renderer for approved allowlisted sites, with declarative extraction |
| `consumer_intel/runner.py` | Runs a subscription; `run_due` uses `FOR UPDATE SKIP LOCKED`. Decides network scope and resolves secrets. |
| `consumer_intel/health.py` | Health records, disabled canaries, coverage |
| `consumer_intel/reporting.py` | Monthly ingestion and coverage report |
| `consumer_intel/access.py` | Interim role policy plus the audit trail |
| `routes/v2_consumer_intel.py` | v2 API |
| `scripts/ci_run_due.py` | Scheduler entry point (runs only `active` subscriptions) |

**Data model** (migration `g3b4c5d6e7f8`, additive):

| Table | Holds |
|---|---|
| `ci_companies` | Portfolio companies |
| `ci_terms` | Each company's terms. Kinds: brand, alias, product, competitor, keyword, misspelling, campaign, hashtag, exclude |
| `ci_subscriptions` | A company's subscription to a source, with its approval state |
| `ci_allowlist` | Websites approved for crawling, with their review record |
| `ci_batches` | One row per ingestion run |
| `ci_items` | Collected items |
| `ci_source_health` | Health observations (append-only) |
| `ci_rate_state` | Per-host rate-limit and circuit-breaker state |
| `ci_events` | Configuration and approval audit trail (append-only) |

Integrity rules:
- Composite `(workspace_id, id)` foreign keys keep each child row in its parent's workspace.
- The `apex_app` role has no DELETE or TRUNCATE on any `ci_*` table, and no UPDATE on the append-only tables.

## 3. Capability matrix (evidence never inflated)

Evidence levels:
- **S** = synthetic_verified: tested against a mock of the documented format. This proves Apex's code, not the live platform.
- **D** = documented: the provider documents it; not verified by Apex.
- **UV** = unverified: claimed by third parties only; treat as unknown.

Nothing is `live_verified`.

| Source | Ingestion | Posts | Comments | Replies | History | Automated? |
|---|---|---|---|---|---|---|
| youtube_data_api | API (free key) | yes S | yes S | yes S (all, via comments.list) | partial D (max_videos, quota) | yes, once approved |
| reddit_data_api | API (OAuth) | yes S | **partial** S (one tree request per post, limit 500/depth 10) | **partial** S (collapsed "more" replies are NOT fetched; reported as `collapsed_replies_not_fetched`) | partial D | yes, **only if free commercial access is confirmed** (see Reddit doc) |
| bluesky_public_api | API (public) | yes S | partial S | partial S (thread depth ≤ 10) | partial D | yes |
| mastodon_api | API (public, per instance) | partial S (latest 40 per hashtag) | **partial** S | **partial** S (only replies known to the configured instance; replies held on other federated servers may be missing) | partial D | yes (instance must be allowlisted) |
| hackernews_api | API (Algolia) | yes S | **partial** S (only comments whose own text matches a query; story threads are NOT fetched) | **partial** S (matching replies only) | partial D | yes |
| apple_app_store_reviews | public JSON feed | no | reviews S | no | recent only | yes |
| meta_graph_owned | company OAuth | own posts S | yes S | yes S | partial D | yes (company token) |
| google_business_profile_owned | company OAuth | no | own reviews S | owner replies S | partial D | yes (company token) |
| google_play_developer_owned | company OAuth | no | own reviews S | developer replies S | recent only D | yes (company token) |
| google_alerts | RSS + email | partial S (link and snippet) | no | no | no | RSS yes; email via upload |
| talkwalker_alerts | RSS + email | partial S (link and snippet) | no | no | no | RSS yes (feed host allowlisted); email via upload |
| f5bot | email only (free tier) | partial S (link and snippet) | partial S (comment links and snippets, no thread) | no | no | manual (email upload) |
| social_searcher | manual import + email | partial UV | no UV | no UV | no UV | **manual only** (free API unverified) |
| rss_feed | RSS | partial S (link and summary entries) | no | no | partial D | yes (feed host allowlisted) |
| allowlisted_web | Scrapy / Playwright | yes S | partial S (one level, only where public HTML shows them and the config names them) | **no** (nested replies are not extracted) | bounded by max_pages | yes (allowlist approved) |
| apify_actor | Apify API (approved Actors; free or per-run billed; USD 15 total cap) | partial S | partial S | partial S | partial UV | **live starts disabled** (2026-12-07): existing runs and datasets can still be read; live collection runs only through consumer discovery (see `CONSUMER_COLLECTION_POLICY.md`) |
| manual_import | CSV/JSON | yes S | yes S | yes S (when parent ids are present) | whatever the export holds | manual |

**Two tests stop declarations drifting above implementation:**
- Each connector carries a `ceiling` placed next to its code, and email and import have their own. `test_declared_capabilities_never_exceed_what_the_code_implements` fails if the catalog declares more than that ceiling.
- `check_capabilities`, run in every connector's synthetic test, fails if a run emits an item type the source does not declare. It also fails if a capability declared `synthetic_verified` is never exercised.

**Explicit gaps.** These appear in every coverage report:
- third-party Instagram and Facebook content;
- X/Twitter (paid API);
- TikTok;
- LinkedIn;
- Amazon, Flipkart, Nykaa and Myntra reviews;
- third-party Google reviews;
- Trustpilot;
- Telegram.

None of these is worked around:
- no proxies;
- no logins;
- no anti-bot evasion;
- no unofficial mirrors.

## 4. Automated vs manual ingestion

| Mode | Sources | Path |
|---|---|---|
| Automated (scheduled, once active) | YouTube, Reddit\*, Bluesky, Mastodon, Hacker News, Apple reviews, Meta owned, GBP owned, Play owned, Google Alerts RSS, Talkwalker RSS, generic RSS, allowlisted websites | `scripts/ci_run_due.py` → `run_due` |
| Email helpers (built, **not yet wired to the scheduler**) | Google Alerts, Talkwalker, F5Bot, Social Searcher alert emails | `ImapMailbox` (read-only; refuses unless live collection is approved) and `maildir_messages` exist and feed the same parser; a scheduled mailbox subscription is a follow-up. Today emails enter through upload. |
| Manual | Any alert email (`.eml` upload) | `POST /consumer-intel/companies/{id}/emails` (sender detected, or forced by `source_id`) |
| Manual | CSV/JSON exports (generic preset, Social Searcher preset marked unverified, explicit column mapping) | `POST /consumer-intel/companies/{id}/imports` |

\*Reddit is subject to the commercial-access question in `CONSUMER_INTEL_REDDIT_ACCESS.md`.

**Caveats on the parsers.** The alert-email and export parsers are generic:
- link extraction with sender-specific unwrapping and filtering;
- tested against synthetic layouts, not against real emails or exports.

Each must be checked against one genuine sample before it is relied on.

**Caveats on coverage.**
- Discovery services give links and snippets, not conversations.
- Historical comments are never assumed to be complete.

## 5. Policy controls (each proven by a test)

| Control | Where enforced | Test |
|---|---|---|
| Only loopback hosts while `CI_LIVE_COLLECTION=disabled`; `enabled` also needs `CI_LIVE_COLLECTION_APPROVED_AT` | fetcher, IMAP, canaries, activation endpoint | `test_ci_fetcher.py`, `test_ci_api.py` |
| Host scope (catalog hosts, loopback mocks, approved allowlist domains only); config cannot redirect an API to another host | runner `build_scope`, fetcher | `test_ci_connectors.py::test_unapproved_manual_only_and_bad_hosts_refused` |
| robots.txt including Crawl-delay; robots unavailable blocks crawling | fetcher, Scrapy `ROBOTSTXT_OBEY`, renderer `permit` | `test_ci_fetcher.py`, `test_ci_web.py` |
| Rate limit (DB token bucket), circuit breaker, Retry-After (capped), bounded retries | fetcher | `test_ci_fetcher.py` |
| No proxies (env ignored, Scrapy `HTTPPROXY_ENABLED=False`, Chromium `--no-proxy-server`), no cookies, no redirects, size cap, honest User-Agent | fetcher, spider settings, renderer | `test_ci_fetcher.py`, `test_ci_web.py` |
| Browser sub-requests outside scope are aborted | renderer route | `test_ci_web.py::test_playwright_...` |
| Pagination loops and page limits stop collection and are reported as gaps | `PageGuard` | Reddit test |
| Secrets only from `CI_SECRET_*` environment variables, only for approved subscriptions; never in config, logs, health or responses | runner, API validation | connector and API tests |
| Two-person approval for activation and allowlisting; prerequisites confirmed; legal basis recorded | API | `test_ci_api.py` |
| Allowlist approval requires terms URL, terms review date, reviewer, robots review date and notes; start URLs on the domain | API | `test_ci_api.py` |
| Tenant isolation (non-members get 404); Founder has no access; Viewer is read-only | `access.py` | `test_ci_api.py` |
| No deletion of items or history; append-only health and events | migration grants and triggers | `test_ci_api.py::test_items_and_audit_cannot_be_deleted...` |
| Internal destinations (SSRF), outside development/test: loopback, private, link-local, CGNAT, multicast, reserved and unspecified addresses, plus IPv4-mapped, NAT64, 6to4 and Teredo forms, are refused for literal IPs and for every resolved address. Loopback mocks are permitted only when `APP_ENV` is development or test. | `fetcher.vet_destination` (fetcher, renderer `permit`, Scrapy start URLs, IMAP), runner config URLs, allowlist API | `test_ci_units.py`, `test_ci_fetcher.py`, `test_ci_connectors.py`, `test_ci_api.py` |
| DNS rebinding: each request re-resolves and re-vets the host, then connects to the vetted address (pinned), keeping the hostname for the Host header and TLS. Scrapy uses a resolver that answers only with pinned addresses. Chromium gets `--host-resolver-rules` mapping only the vetted host (`MAP * ~NOTFOUND`). | `_PinnedAdapter`, `spider.PinnedResolver`, `render.py` | `test_dns_rebinding_cannot_redirect_a_vetted_connection`, resolver and renderer unit tests |
| Redirect destinations are never followed: any 3xx is refused, whatever the target. | fetcher, Scrapy `REDIRECT_ENABLED=False`, renderer | `test_redirects_to_internal_destinations_are_never_followed` |
| Secret detection: field names are checked case- and separator-insensitively and recursively (`access_token`, `refresh_token`, `api_key`/`apiKey`/`X-API-KEY`, `authorization`, `client_secret`, `password`, `cookie`, `session_id`, …). Values are matched against bearer/basic headers, JWTs and Google, Meta, GitHub, Slack, AWS and `sk-` keys, and URLs are checked for credential query parameters or userinfo. Matching config, allowlist entries and review records are rejected without echoing the value. | `secrets_guard.py`, API | `test_ci_units.py`, `test_ci_api.py` |
| Secrets cannot leak: URLs with userinfo are refused; logged and stored URLs drop credential query parameters; network errors carry only an error code (the URL and the chained exception are dropped); crawler stderr is redacted; only codes and counts are stored in health, batches and events. | fetcher, pipeline, crawl | `test_secrets_never_reach_logs_errors_or_stored_provenance`, `test_network_errors_never_carry_urls_or_keys` |
| No non-loopback socket during tests | `tests/support/ci_mock.socket_guard` | every consumer-intel Postgres test |

## 6. Activation steps per source

All sources share a common preamble.

**Once per deployment:**
1. Obtain your written approval for live collection.
2. Set `CI_LIVE_COLLECTION=enabled` and `CI_LIVE_COLLECTION_APPROVED_AT=<ISO date>`.
3. Set a unique `CI_AUTHOR_HMAC_KEY` of at least 32 characters, and a contactable `CI_USER_AGENT`.

**Per company:**
1. Create the company (`POST /consumer-intel/companies`) and add its terms.
2. Create the subscription, which starts `inactive`. Its config holds no secrets.
3. Request activation.
4. A different Admin or Partner approves it, confirming every catalog prerequisite and recording the legal basis.
5. Activate it.
6. Schedule `python scripts/ci_run_due.py`.

**Before the first scheduled run:** enable the source's canary in `consumer_intel/health.py` and confirm one live response shape. Until then the matrix says `S`, not `live_verified`.

| Source | Additional steps |
|---|---|
| YouTube | Create a Google Cloud project, enable YouTube Data API v3 and create an API key restricted to that API (free quota: 10,000 units/day as documented). Store it as `CI_SECRET_YOUTUBE_<CO>`. Config: `channel_id` (the company's channel) or `video_ids`; `quota_budget_units`. Confirm the prerequisites `free_api_key` and `legal_basis_review`. |
| Reddit | **Blocked until** `CONSUMER_INTEL_REDDIT_ACCESS.md` questions R1 to R7 are answered from Reddit's own pages and free commercial access is confirmed. Then register a "script/web" OAuth app and store `client_id:client_secret` as `CI_SECRET_REDDIT`. Config: `query` and/or `subreddits`. Implement deletion re-checks if Reddit requires them. Confirm `reddit_commercial_or_research_approval`, `oauth_app` and `legal_basis_review`. |
| Bluesky | No key. Config: `queries`. Review the AppView terms and record the legal basis. |
| Mastodon | Review the instance's rules and terms. Add the instance domain to the allowlist (approved by a second person). Config: `instance`, `hashtags`. Confirm `instance_rules_review`. |
| Hacker News | No key. Config: `queries`. Record the legal basis (Algolia HN API terms). |
| Apple App Store reviews | Review the feed terms. Config: `app_id`, `countries`. Only recent reviews are available; this is reported as a gap. |
| Meta (owned) | The company grants a Page/Instagram token through a Meta app. App Review is needed for the permissions used. Store the token as `CI_SECRET_META_<CO>`. Config: `instagram_user_id` and/or `facebook_page_id`. Third-party accounts remain a gap. |
| Google Business Profile (owned) | Request Business Profile API access from Google. The company authorises OAuth; store the access token. Config: `locations`. **Token refresh is not implemented**: a short-lived token must be refreshed outside Apex until a refresh flow is added. |
| Google Play (owned) | A service account added in the company's Play Console with reply/review permissions; store an access token. Same refresh limitation as above. Config: `package_name`. |
| Google Alerts | Create alerts for each company's terms on an Apex-controlled Google account. Choose "RSS feed" delivery: config `feed_url` (www.google.com is a catalog host). Or choose email delivery to a dedicated mailbox and upload the `.eml` files (scheduled mailbox polling is a follow-up). Validate the parser on one real alert. |
| Talkwalker Alerts | Create a free alert. For RSS, allowlist the feed host after terms review and set config `feed_url`. Otherwise use email as for Google Alerts. Validate on one real alert. |
| F5Bot | Free tier is email only. Create keyword alerts delivered to a dedicated mailbox and upload the `.eml` files. Validate on one real alert. |
| Social Searcher | Manual mode only. Use its own export (if the free plan allows) through the import endpoint, with `preset=social_searcher` (unverified column names; supply `mapping` if they differ), or upload alert emails. The free API is not used until its terms and limits are verified. |
| Generic RSS | Allowlist the feed host (terms and robots review), then set config `feed_url`. |
| Allowlisted website | `POST /consumer-intel/allowlist` with extraction selectors. A second person approves it, recording the terms URL, terms review date, reviewer, robots review date and notes. Create a subscription with `config.allowlist_id`. For JavaScript pages set `render_js` and install Chromium (`python -m playwright install chromium`, or set `CI_BROWSER_EXECUTABLE`). |
| Manual import | No activation needed: upload with a recorded export origin. |

## 7. Remaining limitations

1. **No live verification.** Every format is emulated from documentation. Real responses may differ, and the contract-violation detection will mark such a source `broken` rather than silently succeed.
2. **Downstream intelligence is absent.** No sentiment, conversation analysis or company-level analysis exists (see §1).
3. **Coverage is not measured against reality.** Discovery, collection and processing counts are reported, but true recall needs an independent reference sample (the planned coverage auditor).
4. **Reddit commercial access is unknown.** Reddit's pages were unreachable from the build environment.
5. **Social Searcher's free API and export columns are unverified.** F5Bot RSS/JSON is a paid feature, so only email is used.
6. **OAuth token refresh** for the Meta, Google Business Profile and Google Play owned sources is not implemented.
7. **Deletion propagation** (`deleted_at_source`) has no re-check job yet.
8. **Known partial coverage, by design:**
   - **Reddit:** collapsed replies ("more") are not fetched.
   - **Hacker News:** only comments that match a query are collected, not whole threads.
   - **Mastodon:** only replies the configured instance knows about are collected (federation).
   - **Allowlisted sites:** nested replies are not extracted.

   Each limitation is declared `partial` or `no` and, where it can be counted, reported as a run gap.
9. **SSRF pinning does not cover every Chromium sub-request.** Chromium's own sub-requests are confined to the approved host by the request router and the resolver rules. Literal-IP URLs inside a page are refused only because they fall outside scope. Chromium is used only for approved allowlisted hosts.
10. **Rate limits for Scrapy and Chromium.** Scrapy crawls use Scrapy's own per-domain delay and concurrency of 1, after the parent process applies the shared DB token bucket, circuit breaker and robots crawl-delay to the start URLs. Chromium sub-requests are limited to the approved host but are not individually rate-limited.
11. **Interim role policy.** RBAC uses the global roles (as diligence does) until Phase 1 Stage 1.6 introduces workspace-scoped membership roles. The `ci_*` tables carry `workspace_id` and composite foreign keys, so they are ready for RLS.
12. **Unavailable sources.** X, TikTok, LinkedIn, third-party Instagram and Facebook, and the marketplaces (Amazon, Flipkart, Nykaa, Myntra) are not available on free, terms-compliant terms. They remain gaps.
