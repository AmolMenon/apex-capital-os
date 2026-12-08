# Deployment readiness (M12)

**Date:** 2026-12-08. **Nothing has been deployed.** This guide says what a deployment needs, how to check it
before deploying, how to deploy, roll back and restore, and what was rehearsed locally. Every step that touches a
hosted environment needs the owner's approval: activation, deployment, secrets, a paid database plan and pushes to
the deployed branch.

> **Deployment decision on record (2026-12-06): local-first.** The pilot runs on one machine (`docs/LOCAL_SETUP.md`,
> `scripts/apex_local.sh`, which also runs the worker). This guide covers the hosted path, kept for a future decision.
> For the local pilot, B1 and B2 below do not apply. B3 applies to any live model use, and B4's values matter only for
> a staging or production configuration. Before **real deal data**, the local pilot has its own gate:
> `docs/PILOT_ACTION_PLAN.md` §4B, which requires an encrypted disk, backups and the unbuilt Phase 1 access stages.

## 1. Verdict (hosted deployment)

**Not deployable as a complete product today.** Four items block it:

| # | Blocker | Why it matters | Who resolves it |
|---|---|---|---|
| B1 | **The active blueprint (`render.yaml`) has no agent worker.** Only `deploy/render.cutover.yaml` has one. | Diligence runs, specialists, IC reports, research ingestion with stored originals, and model-assisted jobs are queued jobs. Without a worker they stay queued for ever. Uploads, finance, the deal record and risk registers work. | Owner: approve the Stage 1.0b cutover (`docs/runbooks/stage-1.0b-setup.md`), which brings the worker with it. |
| B2 | **The database is on the free plan**, which has no backups or point-in-time recovery (lint rule R8). | No restore path for real deal data. | Owner: choose and pay for a plan (prerequisites D1/D2). |
| B3 | **The model gateway is not configured:** no price table and no provider key. | In live mode every model call is refused. The preflight reports NOT READY. | Owner: approve live model use (`docs/LIVE_MODEL_VALIDATION.md`), then set the key and prices as secrets. |
| B4 | **Owner-chosen values are not set:** `REGISTRATION_ALLOWED_DOMAINS`, `BUDGET_DEFAULT_MONTHLY_COST_USD`, `CORS_ORIGINS`, `JWT_SECRET_KEY`. | The API refuses to start without them (by design since M9). | Owner, in the hosting dashboard. |

Everything else (code, migrations, checks, procedures) is ready and was rehearsed locally (§7).

## 2. Architecture

| Component | Runs | Notes |
|---|---|---|
| API | `uvicorn main:app` (FastAPI) | Stateless. Health: `GET /api/v1/health/liveness` (process) and `/readiness` (database). API docs are hidden outside development/test. |
| Agent worker | `python -m agent_runtime.worker` | Durable job queue in PostgreSQL, with leases, retries, cancellation and crash recovery. Runs diligence, specialists, IC reports and queued ingestion. Scale it by adding workers; the leases prevent double work. |
| Web app | `next start` (Next.js) | Talks to the API at `NEXT_PUBLIC_API_URL`. Sends its own security headers. |
| PostgreSQL 16 | managed | All state, including the job queue and the model-call ledger. Restricted runtime role `apex_app` after the cutover. |
| Object storage (optional) | S3-compatible | Write-once originals and asynchronous ingestion. Off until approved (`docs/runbooks/object-storage.md`). |

Migrations never run inside the API at start in the target design (rule R3). They run through the gated
`db-migrate` workflow (`migrate_runner`). The **current** blueprint still runs `alembic upgrade head` before the API
starts; this is a documented pre-cutover exception.

## 3. Configuration reference

The API and the worker need the same values. **Bold** means required in staging and production: the service refuses
to start without it.

| Setting | Value | Notes |
|---|---|---|
| **`APP_ENV`** | `staging` or `production` | Must be one of four known values (M9). |
| **`DATABASE_URL`** | PostgreSQL URL, secret | After the cutover: the `apex_app` role's URL, never `fromDatabase`. |
| **`ENABLE_AUTH`**, **`ENABLE_WORKSPACES`** | `True` | Cannot be off outside development/test. |
| **`CORS_ORIGINS`** | the web app's https origin | `*` is refused. |
| **`JWT_SECRET_KEY`** | at least 32 random characters, secret | Known defaults are refused. Rotating it signs everyone out. |
| `JWT_ALGORITHM` | `HS256` (default) | Only HS256/384/512. |
| **`REGISTRATION_MODE`** | `domain` or `closed` | `open` is refused (M9). |
| **`REGISTRATION_ALLOWED_DOMAINS`** | the firm's email domain(s) | Required with `domain`. |
| **`APEX_LLM_MODE`** | `live` | Test providers are refused. |
| **`BUDGET_DEFAULT_MONTHLY_COST_USD`** | above 0 | Default monthly model-cost cap per workspace (M9). |
| `LLM_PRICES_JSON`, provider key(s) | secret | Needed for any model call (B3). Unpriced models are refused by the readiness check. |
| `APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED` | `false` unless approved | The blueprints carry the owner approval recorded on 2026-12-07. |
| `STORAGE_BACKEND` | `none` (default) or `s3` | `local` is refused. `s3` needs `S3_BUCKET` and an https endpoint. |
| `CI_LIVE_COLLECTION` | `disabled` | Enabling it needs `CI_LIVE_COLLECTION_APPROVED_AT` and a 32-character `CI_AUTHOR_HMAC_KEY`. |
| `APIFY_TOTAL_BUDGET_USD` | `0` | Legacy connector. Above 0 needs a recorded approval. |
| `APIFY_API_TOKEN` | secret, collection worker only | Live consumer discovery; every run still needs a single-use in-app approval. |
| `DB_ROLE_ENFORCEMENT` | `enforce` after the cutover | The API refuses to start unless it connects as the restricted role. |
| `LOGIN_MAX_FAILURES`, `LOGIN_FAILURE_WINDOW_SECONDS` | 5, 900 | Per process (M9). |
| `CI_REQUEST_DEADLINE_SECONDS` | 60 | Total per outbound request (M10). |
| `NEXT_PUBLIC_API_URL` (web app) | the API's https URL | Build-time value for Next.js: rebuild after changing it. |

## 4. Before every deploy

1. **Preflight**, with the values the service will get, from a file kept outside Git:

   ```bash
   cd backend
   python -m scripts.preflight_deploy --app-env staging --env-file /secure/apex-staging.env
   ```

   - It lists every problem at once and prints no values.
   - It also lints both blueprints.
   - Exit code 0 means READY. A WARN line is a decision to confirm, not a failure.
2. **CI is green** on the commit to deploy:
   - backend tests;
   - the boundary, runtime-DDL and migration-classification checks;
   - the frontend build and lint.
3. **A backup exists** that is newer than the last change to data (§6). On a free-plan database this has to be a
   manual `pg_dump`.
4. **Migrations reviewed.** Every migration since the last deploy is additive and classified (the CI check enforces
   this). Downgrades that would drop data refuse while the tables hold rows.

## 5. Deploy order

1. **Migrate.**
   - After the cutover: run the `db-migrate` workflow with `upgrade`, as a reviewed, gated action.
   - Before it: the API runs the migration itself on start.
2. **API.** Deploy, then check that `/health/readiness` returns `{"status":"ready"}`.
3. **Worker.** Deploy, then confirm it claims a job. A queued job should change from `queued` to `running` within
   `WORKER_POLL_SECONDS`.
4. **Web app.** Deploy, then open the login page. The response must carry `X-Frame-Options: DENY`.
5. **Smoke test** (about 2 minutes), as a test account in a test workspace:
   - sign in;
   - create a deal;
   - upload a synthetic document and see it reach `ready`;
   - start an evidence-only IC report and see it complete;
   - confirm that a second account gets 404 for the deal.

   `backend/scripts/acceptance_e2e.py` does all of this and more against any URL.

6. **First deploy only: form the team.**
   - Every account starts in a private workspace.
   - Once colleagues have registered, put them in one team workspace with `scripts/add_workspace_member.py`.
   - Give Partner and Admin roles with `scripts/set_user_role.py` (`docs/ADMIN_GUIDE.md` §1).
   - Without this, nobody shares deals, and IC four-eyes approval cannot happen.

The runtime services have `autoDeploy: false` in the target blueprint, so this order is kept by hand.

## 6. Rollback and restore

| Situation | Action |
|---|---|
| Bad application code, schema unchanged | Redeploy the previous commit for the API, worker and web app. Migrations are additive, so older code runs on the newer schema. |
| Bad migration, no data written to the new objects | `alembic downgrade -1` (after the cutover, through `db-migrate`), then redeploy the previous code. |
| Bad migration with data written, or data damaged | Restore the pre-deploy backup into a **new** database. Point `DATABASE_URL` at it, redeploy the previous code, verify, then retire the damaged database. Never restore over the live one. |
| A secret leaked | Rotate it in the dashboard and redeploy. Rotating `JWT_SECRET_KEY` signs everyone out. Rotate provider keys at the provider. |
| Runaway model spend | Remove the provider key in the dashboard and redeploy: every model call is then refused (503 `LLM_NOT_CONFIGURED`). For one workspace, an operator sets its `workspace_budgets` row to 0 in the database; there is deliberately no API to change budgets. Every call is reserved against the budget before it is sent and recorded in `llm_calls`. |

Backup and restore commands (the same commands used in the drill):

```bash
pg_dump -Fc "$DATABASE_URL" > apex-$(date +%Y%m%d-%H%M).dump
```

```bash
createdb apex_restore
```

```bash
pg_restore --no-owner -d apex_restore apex-YYYYMMDD-HHMM.dump
```

## 7. Local rehearsal (2026-12-08)

The drill ran on a local PostgreSQL 16 with throwaway databases. The databases were dropped afterwards.

| Step | Result |
|---|---|
| Empty database → `alembic upgrade head` | 3 s, head `w9d0e1f2a3b4`; `alembic check` clean |
| API started on it | liveness `ok`, readiness `ready` |
| Smoke test: register two users, create a deal, upload the synthetic workbook, read it back, outsider 404, no token 401 | 7/7 |
| `pg_dump` → `pg_restore` into a new database | row counts identical (users 2, deals 1, documents 1, versions 1, segments 3); migration version identical; document SHA-256 fingerprint identical |
| API started on the **restored** database | existing user signs in; the document is listed as `ready` |
| Migration rollback, empty database | 3 steps down to `t6a7b8c9d0e1`, back up to head; `alembic check` clean |
| Migration rollback, database with data | 1 step down, back up; `alembic check` clean |
| Preflight with a complete synthetic staging file | everything PASS except the model gateway (no key, no price table): NOT READY, as expected (B3) |

**Not rehearsed:**

- a hosted deploy;
- the `db-migrate` workflow on GitHub (it needs the self-hosted runner, prerequisite D18);
- object storage;
- restoring at production data volumes.

## 8. Monitoring

| Signal | Where |
|---|---|
| Up / database reachable | `/api/v1/health/liveness`, `/api/v1/health/readiness` (hosting health check) |
| Requests | Request log: path, user and role only, no bodies |
| Jobs | `agent_jobs` table: queued, running, failed counts, and the age of the oldest queued job. A growing queue means no worker (B1) or a stuck one. |
| Model spend | `llm_calls` (every call, with cost) against `workspace_budgets` or the default cap, by SQL. There is no budget screen in the app yet. |
| Consumer collection spend | `backend/scripts/ci_apify_status.py` (ledger against caps) |
| Security | 429 counts on login (throttle), 403 on decision recording, 409 on live calls without a workspace |

No external alerting service is configured. Choosing one is an owner decision.

## 9. Operating the system

See `docs/ADMIN_GUIDE.md` (accounts, roles, budgets, approvals) and `docs/ANALYST_GUIDE.md` (the analyst
workflow).
