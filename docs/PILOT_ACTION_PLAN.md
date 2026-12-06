# DSG internal pilot: shortest safe path from `4459172`

Prepared 2026-12-06 from read-only inspection.
- Nothing has been merged, deployed, activated or charged.
- No PR has been opened (the drafts are in §1.3).
- Every item marked **Approval** waits for you.

## 1. Branch consolidation

### 1.1 Ancestry (verified)

```
origin/main 6f8e987  (PR #2 merged Stage 1.0a; local `main` ref was stale at e19d756)
  └─ claude/cool-franklin-fot8zk               497773f  +3 commits   Stage 1.0b (roles, grants, privileged runners; inactive)
      └─ claude/cool-franklin-fot8zk-phase-2   db8749d  +11          Phases 2–4B (durable jobs, document intelligence, diligence, evaluation)
          └─ …-consumer-intel                  c248831  +5           Consumer-intelligence ingestion, Apify foundation and audit
              └─ …-pilot                       4459172  +4           Analysis layer, diligence bridge, quality fixes, pilot UI
```

- **Strictly linear.** Each branch is an ancestor of the next, and `origin/main` is an ancestor of all of them. Every merge is a fast-forward: there are **no merge conflicts and no duplicate work**. The PR #2 commits are the same SHAs, not copies.
- **Other branches.** `staging-hardening` and `vigilant-franklin-dgczar` are already contained in `main`. No other unmerged branches exist.
- **Migrations: one linear chain, a single head.** None are modified on any branch; each branch only adds:

  | Branch | Adds |
  |---|---|
  | 1.0b | `e3f4a5b6c7d8` (runtime roles and grants) |
  | phase-2 | `a7b8…` → `f2a3…` (6 migrations) |
  | consumer-intel | `g3b4…`, `h4c5…` |
  | pilot | `i5d6…` |

  All are classified *additive* except `d0e1f2a3b4c5` (durable documents), which is **transformative**. Under the rollback policy it requires a verified backup or PITR point before it is applied. The migration lint and `alembic check` are clean on `4459172`.

### 1.2 Merge order and the one hazard

Merge order: **PR A (1.0b) → PR B (Phases 2–4B) → PR C (consumer intelligence and Apify) → PR D (pilot)**, as stacked PRs, re-targeting each to `main` after its predecessor merges.

**Hazard: merging is a deployment.**
- The current `render.yaml` has no `autoDeploy: false`.
- Its start command is `alembic upgrade head && uvicorn …`, run as the **database owner**.
- So the first merge into `main` would auto-deploy and apply 10 new migrations, including role creation, on the free staging database.

**Before any merge:** turn off Auto-Deploy for `apex-backend` and `apex-frontend` in the Render dashboard, or confirm it is already off.

### 1.3 PR drafts (to open on your approval; none opened)

| PR | Head → base | Scope | Reviewer focus |
|---|---|---|---|
| A | `claude/cool-franklin-fot8zk` → `main` | Runtime roles, grants, start-up role enforcement, gated db-migrate/db-ops workflows, render lints, runbook. **Inactive** until cutover. | Grants file; `migrate_runner`; workflow gating (main-only, environments, no free-text inputs) |
| B | `…-phase-2` → `…fot8zk` | Durable agent runtime, budgets, document intelligence (hash-verified segments), ten-stage diligence, deterministic finance, evaluation harness, live-eval workflow (gated) | Validator (`diligence/validate.py`); recommendation caps; insert-only stage results; `diligence-eval.yml` gating |
| C | `…-consumer-intel` → `…-phase-2` | Consumer-intelligence ingestion (policy fetcher, SSRF/DNS pinning, robots, rate limits), connectors, Apify (two-person approval, USD 15 cap, fail-closed reconciliation) | `fetcher.py`, `apify/ledger.py`, `apify/policy.py`, secret guard, source catalog honesty |
| D | `…-pilot` → `…-consumer-intel` | Consumer analysis layer, diligence bridge (evidence pack, snapshot, `ci_*` risks), relevance screen, number formats, provenance, document/job permissions, Diligence workspace UI | Relevance screen limits; consumer evidence never treated as fact or used as a financial figure; role policy coverage |

**Review checklist (every PR):**
1. CI green: all 6 jobs.
2. `alembic check` clean; migration classification lint passes.
3. Expected-grants catalog test updated for any new table.
4. No secrets in the diff.
5. New endpoints have tenant (404) and role (403) tests.
6. Inactive-by-default confirmed: `CI_LIVE_COLLECTION=disabled`, `APIFY_TOTAL_BUDGET_USD=0`, `APEX_LLM_MODE=test`, privileged workflows main-only and gated.
7. Docs match behaviour.

## 2. Apify readiness

| Check | Result |
|---|---|
| Integration configuration on `4459172` | `ci_apify_status.py`: token not configured, total budget USD 0, runs blocked (fail-closed default). The token is never a setting and is only read from the collection worker's environment. |
| Cap and reconciliation tests on `4459172` | **113/113 pass.** They cover the lifetime cap across workspaces, 6 concurrent workers never exceeding the budget, reservation before start, and max(cap, usage) accounting. Each of these fails closed: unverifiable or untracked spend, delayed billing, over-cap billing (until acknowledged), unknown start outcome, rentals and pricing mismatch. |
| Secret-existence check | `.github/workflows/apify-secret-check.yml` (manual; passes only `secrets.APIFY_TOKEN != ''`; no checkout or network). **It can only be dispatched once the file is on `main`** (after PR C). Until then, check the name in GitHub → Settings → Secrets and variables → Actions. |
| GitHub secret vs runtime | The GitHub secret is **not** used for collection. The collection worker needs its own copy as a Render secret environment variable. |

### Actor shortlist

**Unverified:** apify.com is unreachable from this session, so nothing below is confirmed from the Store. Under the current source policy, Apex's native, zero-cost connectors already cover every permitted source, so **Apify adds no coverage for the pilot**.

| Need | Recommendation | Apify candidates (verify before approval) | Policy notes |
|---|---|---|---|
| YouTube public comments and replies | **Use the native `youtube_data_api` connector** (official Data API, free key, all replies via `comments.list`) | Community "YouTube comments scraper" Actors (e.g. `streamers/youtube-comments-scraper`): typically scrape youtube.com rather than the Data API and may default to Apify Proxy | Likely **non-compliant** with "official or transparent methods"; not recommended |
| Approved websites and forums | Native Scrapy/Playwright allowlisted connector (robots, crawl-delay, scope) | `apify/cheerio-scraper`, `apify/website-content-crawler`, `apify/web-scraper` (Apify-maintained). Expected: platform-usage pricing ("free" Actor, compute billed), proxy configurable and off, no login. | Compliant **only if** proxy is off (Apex forces this), start URLs are allowlisted domains, and the reviewer fixes any `pageFunction` code in the approved template (Apex scans it, but code can build URLs at run time) |
| RSS-compatible sources | **Native `rss_feed` / Google Alerts / Talkwalker** connectors | Community RSS Actors | Not needed |

### To verify manually in the Apify account (Console)
1. Plan, current balance and usage this period.
2. **Set the account usage limit at or below USD 15.** Apex enforces USD 15 too, but only for runs Apex starts.
3. Whether the API token can be scoped (prefer a dedicated token for Apex).
4. For each candidate Actor:
   - pricing model and price;
   - latest build number to pin;
   - default proxy setting;
   - login or cookie requirements;
   - source-code availability.
5. Compute-unit price, to set a per-run cap consistent with timeout × memory (`maxTotalChargeUsd` may not bound compute for platform-usage Actors).
6. Dataset retention and storage charges.
7. API contract (Apex's client is shape-checked but unverified):
   - `GET /v2/users/me/limits` fields;
   - `pricingInfos` on `GET /v2/acts/{id}`;
   - `usageTotalUsd` and `defaultDatasetId` on runs;
   - Bearer authentication.

## 3. Live LLM readiness (no live calls made)

| Item | State |
|---|---|
| Protected evaluation | `.github/workflows/diligence-eval.yml`. It runs only if every one of these holds: manual trigger; ref `main`; repository variable `APEX_DILIGENCE_EVAL_ENABLED=true`; protected environment `diligence-eval`; `APEX_EVAL_SYNTHETIC_ONLY=yes`. It publishes only the aggregate scorecard. Dispatchable after PR B is on `main`. |
| Model configuration | Default provider Anthropic. `ANTHROPIC_MODEL=claude-sonnet-5-5`, with per-purpose overrides (`APEX_{EXTRACTION,REASONING,SYNTHESIS,GRADER}_MODEL`). **Recommendation:** set `APEX_GRADER_MODEL=claude-opus-5-5`, so the red team runs on a different model from the analysis. |
| Token and cost controls | Per call: `LLM_MAX_OUTPUT_TOKENS=4096`, `LLM_TIMEOUT_SECONDS=60`, `LLM_MAX_RETRIES=2`. Workspace token/cost budgets are enforced before runs. **Gaps:** `LLM_PRICES_JSON` is empty, so costs are recorded as unknown, and there is no default monthly cap. Set both before going live. |
| Error handling | Provider errors and retries go through the gateway, then the durable job retries; failed runs are resumable; every call is in the LLM ledger. Covered by the provider-contract, retry and smoke tests. |
| Evidence quality | Applies to any model: verbatim-quote validation, number provenance, the relevance screen, presentation-only labels, deterministic finance and caps. The live column of the scorecard is **untested**. |
| Cost estimate (smoke: 3 cases) | About 30 calls at up to about 14k input / 4k output tokens each. At the Sonnet 5.5 prices checked on 2026-12-05 ($2 / $10 per MTok): about **USD 2**, worst case with retries about USD 5. A full run (all cases) is about USD 10–30. **Re-check prices before approval.** |

## 4. Infrastructure: minimum exact steps

### A. Mandatory before synthetic demonstrations
1. Turn off Render Auto-Deploy on `apex-backend` and `apex-frontend` (§1.2).
2. Merge PRs A–D (§1).
3. **Stage 1.0b cutover**, following `docs/runbooks/stage-1.0b-setup.md`. It is required even for the demo, because:
   - the current blueprint has **no worker**, so diligence runs never execute;
   - the API currently holds owner credentials.

   The steps:
   - set up the GitHub environments `staging-migrate` and `staging-ops` (required reviewers, prevent self-review, main only);
   - add CODEOWNERS and branch protection;
   - run the bootstrap `db-migrate` (roles), then `set-role-passwords`;
   - switch the Blueprint to `deploy/render.cutover.yaml`, which adds `apex-agent-worker`, removes `fromDatabase` from the API and enforces the API role;
   - put the `apex_app` URL on the API and the worker.
4. Enable pgvector on the Postgres instance (`docs/runbooks/pgvector-render.md`).
5. Environment for API and worker:
   - `APP_ENV=staging`, `ENABLE_AUTH=True`;
   - a unique `JWT_SECRET_KEY` of at least 32 characters, and `CORS_ORIGINS` set to the frontend URL;
   - `CI_AUTHOR_HMAC_KEY`: a unique key of at least 32 characters, or ingestion refuses to run;
   - `APEX_LLM_MODE=test` for the first demo;
   - `CI_LIVE_COLLECTION=disabled`, `APIFY_TOTAL_BUDGET_USD=0`.
6. Pilot accounts: named investment-team users with the right role (Partner/Principal/Analyst; no Founder or Viewer unless intended), all in one workspace.
7. A demo dry run with the synthetic Brightleaf data room (`tests/support/synthetic_dataroom.py`) through the UI.

### B. Additionally mandatory before real DSG deal data
1. Paid Postgres with PITR, and a rehearsed restore (D1, D2).
2. Private document storage: S3-compatible bucket, `STORAGE_BACKEND=s3`, HTTPS endpoint (`docs/runbooks/object-storage.md`).
3. Phase 1 Stage 1.5 (RLS), Stage 1.6 (workspace-scoped RBAC and deal ACL) and Stage 1.8 (server-side sessions, httpOnly cookies, revocation).
4. Stage 1.7 (hash-chained audit), recommended.
5. A passed live-model evaluation (§3).
6. Error monitoring.
7. The G-DATA gate and your written approval.

These Phase 1 stages are **not built** and are outside a 48-hour window.

## 5. 48-hour sequenced checklist

| # | Task | Exact action | Depends on | Est. time | Risk if skipped | Approval |
|---|---|---|---|---|---|---|
| 1 | Freeze deploys | Render dashboard → `apex-backend` and `apex-frontend` → Settings → Auto-Deploy: **Off** | — | 10 min | A merge auto-deploys and migrates as owner on the free database | **Yes** (your action) |
| 2 | Open PRs | Open draft PRs A–D as in §1.3 (I do this) | 1 | 15 min | — | **Yes** |
| 3 | Review and merge PR A | Review; merge; CI on `main` | 2 | 1–2 h | — | **Yes** |
| 4 | Review and merge PRs B, C, D | Re-target each to `main` after its predecessor; merge; CI each time | 3 | 4–6 h | Pilot code absent | **Yes** |
| 5 | Database plan | Upgrade Postgres to a paid plan with PITR (or accept free tier, synthetic only, 30-day expiry); enable pgvector | — | 30 min | Data loss; instance expiry | **Yes** (cost) |
| 6 | Privileged-execution setup | GitHub environments, reviewers, main-only branch policy, CODEOWNERS, branch protection; name operators (D17); network path (D18) | 4 | 1 h | Cutover cannot run safely | **Yes** (repository settings) |
| 7 | Stage 1.0b cutover | Take a verified backup or PITR point first (the chain includes the transformative migration `d0e1f2a3b4c5`). Then the runbook steps: bootstrap roles, set passwords, cutover Blueprint (worker included), API as `apex_app`, `DB_ROLE_ENFORCEMENT=enforce`, verify the role self-check and P0 e2e | 5, 6 | 2–3 h | **No worker: diligence never runs**; API keeps owner credentials | **Yes** |
| 8 | Pilot environment | Set the §4A.5 variables; generate the secrets yourself in Render | 7 | 30 min | Auth off or ingestion refused | **Yes** (secrets) |
| 9 | Pilot users | Create accounts and assign roles via the ops path (no self-service roles) | 7 | 30 min | Wrong role exposes deal material | **Yes** (who gets which role) |
| 10 | Synthetic demo dry run | Create the deal, upload the synthetic Brightleaf files with provenance, run diligence (test model), read the memo; link a CI company and ingest the synthetic consumer dataset via import | 8, 9 | 1–2 h | Demo fails live | No |
| 11 | Live-LLM pre-flight | Set `LLM_PRICES_JSON` (verified prices), `BUDGET_DEFAULT_MONTHLY_COST_USD`, `APEX_GRADER_MODEL`; create the `diligence-eval` environment with reviewers and the `ANTHROPIC_API_KEY` secret; set `APEX_DILIGENCE_EVAL_ENABLED=true` | 4 | 30 min | Costs unrecorded; no cap | **Yes** |
| 12 | Live evaluation (smoke) | Dispatch `diligence-eval` with `cases=smoke` (about USD 2–5) | 11 | 30–60 min | Live quality unknown | **Yes** (cost, live calls) |
| 13 | Live model on staging | If the scorecard is acceptable, set `APEX_LLM_MODE=live` on API and worker | 12 | 15 min | — | **Yes** |
| 14 | Apify secret check | Dispatch `Apify secret existence check` (or check the name in Settings) | 4 | 5 min | — | **Yes** |
| 15 | Apify account verification | Console checks in §2 (limit ≤ USD 15, Actor pricing, builds, proxies) | — | 1 h | Untracked or unexpected spend | **Yes** (your account) |
| 16 | Apify activation (optional for pilot) | Only if §2 finds a compliant Actor with added value: register and two-person approve it; `APIFY_TOKEN` as a secret on a dedicated collection worker; `APIFY_TOTAL_BUDGET_USD=15` and `APIFY_BUDGET_APPROVED_AT`; live-collection approval; first run in dataset mode | 7, 14, 15 | 1–2 h | — | **Yes** (each step) |
| 17 | Go/no-go | Review dry run and live scorecard; confirm synthetic-only use; confirm the §4B list is accepted as outstanding | 10, 13 | 30 min | Pilot on unclear footing | **Yes** |

**Critical path:** 1 → 2 → 3 → 4 → 6 → 7 → 8 → 9 → 10, about 12–16 working hours including review. Steps 11–13 (live model) and 14–16 (Apify) run in parallel after step 4.

**Real deal data is not reachable within 48 hours.** It requires §4B, which includes unbuilt Phase 1 stages.
