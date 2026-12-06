# DSG internal pilot: shortest safe path from `4459172`

> **Deployment decision (2026-12-06): LOCAL-FIRST.** Apex runs on one machine for internal DSG use.
> - **Railway and Vercel are removed** from this plan. No configuration or deployment work is required for either.
> - **Render is not configured.** Render steps below (Auto-Deploy, Blueprint cutover, Render secrets, pgvector on Render) are **not applicable** while the pilot is local. They are kept only for a future hosted decision.
> - The local run procedure, services, ports, environment variables and remaining blockers are in **`docs/LOCAL_SETUP.md`**. §4A and §5 below are the local versions.
> - One residual hosted risk: if a Render or Railway service is still connected to this repository with auto-deploy on, a merge to `main` could still deploy. This is UNVERIFIED (no Render or Railway access from this session); see `docs/LOCAL_SETUP.md` §9.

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

### A. Mandatory before synthetic demonstrations (local-first)
1. Follow `docs/LOCAL_SETUP.md`: local Postgres 16 with pgvector, an explicit `alembic upgrade head`, API, worker and frontend on one machine.
2. Run the worker as `python -m scripts.local_mock_worker`, so diligence runs use the rule-based stand-in and no live model.
3. Keep `CI_LIVE_COLLECTION=disabled`, `APIFY_TOTAL_BUDGET_USD=0`, and no `APIFY_TOKEN` or LLM keys in the environment.
4. Synthetic data only: the Brightleaf data room and the synthetic consumer dataset (import route, not Apify).
5. Merging PRs A–D is **not required** for a local pilot. Run it from the `claude/cool-franklin-fot8zk-pilot` branch.

The previous hosted items (Render Auto-Deploy, Stage 1.0b cutover on Render, a Render worker, pgvector on Render, Render secrets) are **not applicable** under the local-first decision.

### B. Additionally mandatory before real DSG deal data
1. Paid Postgres with PITR, and a rehearsed restore (D1, D2).
2. Private document storage: S3-compatible bucket, `STORAGE_BACKEND=s3`, HTTPS endpoint (`docs/runbooks/object-storage.md`).
3. Phase 1 Stage 1.5 (RLS), Stage 1.6 (workspace-scoped RBAC and deal ACL) and Stage 1.8 (server-side sessions, httpOnly cookies, revocation).
4. Stage 1.7 (hash-chained audit), recommended.
5. A passed live-model evaluation (§3).
6. Error monitoring.
7. The G-DATA gate and your written approval.

These Phase 1 stages are **not built** and are outside a 48-hour window.

## 5. Local pilot checklist (replaces the hosted 48-hour sequence)

| # | Task | Exact action | Depends on | Est. time | Approval |
|---|---|---|---|---|---|
| 1 | Prerequisites | Docker, Python 3.13, Node 22 (`docs/LOCAL_SETUP.md` §2) | — | 30 min | No |
| 2 | Database | `docker compose up -d db`, then an explicit `alembic upgrade head` | 1 | 10 min | No |
| 3 | Configuration | Create `backend/.env` from §4 of the guide, with locally generated secrets | 1 | 10 min | No |
| 4 | Start the services | API on 8000, mock worker, frontend on 3000 | 2, 3 | 5 min | No |
| 5 | Pilot accounts | Register in the UI; set roles with `scripts/set_user_role.py` (local only) | 4 | 15 min | Who gets which role |
| 6 | Synthetic dry run | Deal → upload the Brightleaf files with provenance → run diligence → memo; consumer evidence through the import route | 5 | 1 h | No |
| 7 | Live LLM (later) | §3 of this plan, unchanged: protected evaluation first, then `APEX_LLM_MODE=live` with the normal worker | — | — | **Yes** (cost, live calls) |
| 8 | Apify (later) | §2 of this plan, unchanged | — | — | **Yes** (each step) |

**Real deal data is not reachable** on the local setup either. §4B still applies; for a single machine, read it as: an encrypted disk, backups of the local database and document store, and the unbuilt Phase 1 stages.
