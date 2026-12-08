# Apex Capital: local setup (LOCAL-FIRST pilot)

> **Use `docs/LOCAL_RUN.md` and `scripts/apex_local.sh` for the current, tested workflow** (setup, start, stop, status; Docker or native PostgreSQL). This page keeps the background and the manual steps.

**Decision (2026-12-06):**
- Apex runs locally on one machine for internal DSG use.
- No Railway, Vercel or Render deployment.

**Defaults this guide keeps:**
- **Synthetic data only.** Use the Brightleaf data room and the synthetic consumer dataset. No real deal documents and no confidential DSG data.
- **No live LLM calls.** The worker uses the rule-based stand-in, `scripts/local_mock_worker.py`.
- **No Apify, and no external collection.** No `APIFY_TOKEN` locally, `APIFY_TOTAL_BUDGET_USD=0`, `CI_LIVE_COLLECTION=disabled`. Consumer evidence enters through the manual import route.
- **No paid services.** Everything runs on localhost.

Verified on 2026-12-06 on branch `claude/cool-franklin-fot8zk-pilot`. A fresh database was migrated explicitly, then:
1. register, create a deal, upload four synthetic files with provenance;
2. the worker extracts the documents;
3. import the synthetic consumer comments, analyse them, link them to the deal, publish the evidence pack;
4. the ten-stage diligence run succeeds;
5. the memo includes §9a, and the UI shows the data room, the memo and the consumer panel.

No provider key or Apify token was present at any point.

**Not run end to end:**
- `docker compose up` was not run, because no Docker daemon was available in the verification environment.
- The runs above used a local PostgreSQL 16 server with pgvector instead.
- `docker-compose.yml` passed `docker compose config`, but was not started.

## 1. Services and ports

| Service | Command | Port | Binds to | Required |
|---|---|---|---|---|
| PostgreSQL 16 + pgvector | `docker compose up -d db` | 5432 | 127.0.0.1 only | Yes |
| FastAPI backend | `uvicorn main:app` | 8000 | 127.0.0.1 | Yes |
| Agent worker (mock LLM) | `python -m scripts.local_mock_worker` | none (polls the DB) | — | Yes: document extraction and diligence runs are queued jobs |
| Next.js frontend | `npm run dev` | 3000 | localhost | Yes, for the UI |
| Redis, queue broker, object store | — | — | — | **Not used.** The job queue is Postgres (`agent_jobs`), and documents go to a local folder. |

Databases:
- `apex_dev` is the application database.
- `apex_test` is created automatically, for `pytest`.

## 2. Prerequisites

| Tool | Version | Check |
|---|---|---|
| Docker with Compose v2 | any recent | `docker compose version` |
| Python | 3.13 (the version CI and the Dockerfile use) | `python3.13 --version` |
| Node.js | 22 LTS | `node -v` |
| git | any | `git --version` |

Disk: about 2 GB for Python and Node dependencies. Playwright and Scrapy are installed from `requirements.txt`, but no browser download is needed: collection is off.

## 3. First-time setup

Run from the repository root.

```bash
git checkout claude/loving-albattani-irozvd
```

```bash
docker compose up -d db
```

```bash
docker compose ps
```

The `db` service must show `healthy`.

```bash
cd backend && python3.13 -m venv venv && source venv/bin/activate && pip install -r requirements.txt -r requirements-dev.txt
```

```bash
cd frontend && npm ci
```

## 4. Configuration

### 4.1 `backend/.env`

`.env` is git-ignored. Generate the two secrets locally:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Run it twice: once for `JWT_SECRET_KEY` and once for `CI_AUTHOR_HMAC_KEY`. Never commit or share either value.

```dotenv
# --- core ---
APP_ENV=development
DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/apex_dev
TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/apex_test

# --- authentication (keep on; see §8, blocker L2) ---
ENABLE_AUTH=True
ENABLE_WORKSPACES=True
JWT_SECRET_KEY=<generated, at least 32 characters>
CORS_ORIGINS=http://localhost:3000

# --- document storage: originals stay on this machine, outside the repository ---
STORAGE_BACKEND=local
STORAGE_LOCAL_DIR=/absolute/path/outside/the/repo/apex-blobstore

# --- LLM: no live calls. The mock worker never reads these. ---
APEX_LLM_MODE=test
# ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY: leave UNSET

# --- consumer intelligence and Apify: inactive ---
CI_LIVE_COLLECTION=disabled
CI_AUTHOR_HMAC_KEY=<generated, at least 32 characters>
APIFY_TOTAL_BUDGET_USD=0
# APIFY_TOKEN: leave UNSET (never in .env)

# --- other defaults, shown for completeness ---
ENABLE_DEMO_CONNECTORS=False
DB_ROLE_ENFORCEMENT=off
```

### 4.2 `frontend/.env.local`

This file is git-ignored.

```dotenv
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

### 4.3 Environment variable reference

| Variable | Local value | Why |
|---|---|---|
| `APP_ENV` | `development` | Allows local storage. Required by the mock worker. |
| `DATABASE_URL` | local `apex_dev` | The mock worker refuses a non-local host. |
| `ENABLE_AUTH`, `ENABLE_WORKSPACES` | `True` | With auth off, a fresh Postgres database returns 500 on deal creation (§8, blocker L2). Auth is also safer. |
| `JWT_SECRET_KEY` | generated | Signs login tokens. |
| `CORS_ORIGINS` | `http://localhost:3000` | The frontend origin. |
| `STORAGE_BACKEND`, `STORAGE_LOCAL_DIR` | `local`, an absolute path outside the repo | Without this, uploads are refused. The default path `backend/data/blobstore` is now git-ignored, but a path outside the repository is safer. |
| `APEX_LLM_MODE` | `test` | Live mode needs a key and is forbidden here. The normal worker fails closed with `LLM_NOT_CONFIGURED`. |
| `CI_LIVE_COLLECTION` | `disabled` | No scheduled or live collection. |
| `CI_AUTHOR_HMAC_KEY` | generated | Pseudonymises consumer-comment authors. The built-in dev key is accepted locally, but a generated key is recommended. |
| `APIFY_TOTAL_BUDGET_USD` | `0` | The cap is 0, so no Actor can start even if a token were present. |
| `APIFY_TOKEN`, `*_API_KEY` | unset | The mock worker refuses to start if any of them is set. |
| `NEXT_PUBLIC_API_URL` | `http://127.0.0.1:8000` | Frontend → API. This is also the built-in default. |

## 5. Migrations: an explicit step

The application never migrates by itself:
- `scripts/dev.sh` now only checks the migration state, and refuses to start unless the database is at the latest revision;
- `backend/Dockerfile` and `render.yaml` still migrate at start-up, but neither is used locally.

```bash
cd backend && source venv/bin/activate
```

Check the current revision:

```bash
alembic current
```

Back up first (from the second migration onwards):

```bash
docker compose exec -T db pg_dump -U postgres -Fc apex_dev > ~/apex-backups/apex_dev-$(date +%Y%m%d-%H%M).dump
```

Apply all pending migrations:

```bash
alembic upgrade head
```

Confirm it now shows `u7b8c9d0e1f2 (head)` (the latest revision as of 2026-12-08, M3):

```bash
alembic current
```

Confirm the models and the schema agree:

```bash
alembic check
```

The expected output is "No new upgrade operations detected".

**Safety:**
- Run `alembic` only with `backend/.env` pointing at the local database. Check that `DATABASE_URL` shows `127.0.0.1` before you run it.
- Do not use `alembic downgrade` on data you want to keep. `d0e1f2a3b4c5` drops `storage_key` on downgrade. Restore from the `pg_dump` instead:

  ```bash
  docker compose exec -T db pg_restore -U postgres -d apex_dev --clean < FILE.dump
  ```

- pgvector is created automatically, because the local `postgres` user is a superuser. Without it, the app falls back to array scoring.

## 6. Start the application

Use three terminals, all from the repository root.

**Terminal 1: API**

```bash
cd backend && source venv/bin/activate && uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

**Terminal 2: worker, mock LLM, no external calls**

```bash
cd backend && source venv/bin/activate && python -m scripts.local_mock_worker
```

Expected log line:

```
LOCAL MOCK WORKER …: rule-based LLM stand-in, synthetic data only, no external calls
```

The worker refuses to start, with exit code 2, if any of these is true:
- `APP_ENV` is not `development`;
- the database is not local;
- `STORAGE_BACKEND=s3`;
- any of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` or `APIFY_TOKEN` is set.

**Terminal 3: frontend**

```bash
cd frontend && npm run dev
```

Alternative to terminals 1 and 3:

```bash
./scripts/dev.sh
```

It starts the API and the frontend, and still needs terminal 2 for the worker. It expects `backend/venv` and an up-to-date database.

**Health checks:**

```bash
curl -s http://127.0.0.1:8000/api/v1/health/liveness
```

```bash
curl -s http://127.0.0.1:8000/api/v1/health/readiness
```

The readiness check should return `{"status":"ready","database":"connected"}`.

- UI: http://localhost:3000
- API docs (development only): http://127.0.0.1:8000/docs

## 7. Synthetic pilot walkthrough

### 7.1 Generate the synthetic files

```bash
cd backend && source venv/bin/activate && mkdir -p ~/apex-synthetic && python -c "
from tests.support import synthetic_dataroom as DR, synthetic_consumer as SC
import json, pathlib
o = pathlib.Path.home() / 'apex-synthetic'
for n, d in DR.files(): (o / n).write_bytes(d)
json.dump(SC.dataset(), open(o / 'consumer.json', 'w'))
json.dump({'terms': [{'kind': k, 'value': v} for k, vs in SC.TERMS.items() for v in vs]}, open(o / 'terms.json', 'w'))
print(sorted(p.name for p in o.iterdir()))"
```

This writes four data-room files, `consumer.json` (39 synthetic comments) and `terms.json`.

### 7.2 Diligence in the UI

1. Register at http://localhost:3000/register. Self-registered users are **Analyst**.
2. Create a deal, for example "Brightleaf Oat Co. Series A (SYNTHETIC)". The first deal creates your workspace.
3. On the deal page, scroll to **Diligence workspace → Data room**. Upload each file with its provenance:

   | File | Provenance |
   |---|---|
   | pitch deck | Presentation |
   | financials | Data-room record |
   | founder bios | Company narrative |
   | customer research | Third-party |

   Use the Data room uploader, not the older **Documents** uploader at the top of the page.
4. Wait for every file to show `ready`. The worker does the extraction.
5. Click **Run ten-stage diligence**. The page refreshes every 4 s. Ten stages complete, and then the IC memo appears.

### 7.3 Consumer evidence (no Apify)

The UI does not yet create consumer-intelligence companies or imports, so use the API.

**Get a token:**

```bash
TOK=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -d 'username=YOU@example.test&password=YOURPASSWORD' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
```

**Find your workspace id:**

```bash
docker compose exec -T db psql -U postgres -d apex_dev -Atc "select workspace_id from workspace_memberships m join users u on u.id=m.user_id where u.email='YOU@example.test'"
```

**Set the variables:**

```bash
B=http://127.0.0.1:8000/api/v2/consumer-intel; H="Authorization: Bearer $TOK"; WS=<workspace id>; DEAL=<deal id from the URL>
```

**Create the company:**

```bash
CID=$(curl -s -X POST $B/companies -H "$H" -H 'content-type: application/json' -d "{\"workspace_id\":$WS,\"name\":\"Brightleaf Oat Co.\",\"slug\":\"brightleaf\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
```

**Add the search terms:**

```bash
curl -s -X POST $B/companies/$CID/terms -H "$H" -H 'content-type: application/json' -d @$HOME/apex-synthetic/terms.json
```

**Import the comments:**

```bash
curl -s -X POST $B/companies/$CID/imports -H "$H" -F "file=@$HOME/apex-synthetic/consumer.json" -F format=json -F preset=generic -F 'mapping={"external_id":"cid","published_at":"date","item_type":"type"}' -F default_platform=youtube
```

Expected: `discovered 39, collected 37, duplicates 1, unmatched 1`.

**Analyse, link to the deal, and publish the evidence pack:**

```bash
curl -s -X POST $B/companies/$CID/analyse -H "$H"
```

```bash
curl -s -X POST $B/companies/$CID/link-deal -H "$H" -H 'content-type: application/json' -d "{\"decision_id\":$DEAL}"
```

```bash
curl -s -X POST $B/companies/$CID/evidence-pack -H "$H"
```

Then start a **new** diligence run in the UI. The consumer snapshot is frozen when a run starts. The memo then contains §9a and the cited `ci_*` risks, and the consumer panel shows the insights.

### 7.4 Script-only alternative

This runs the whole flow in a throwaway `_test` database, with a loopback mock of Apify. It makes no network calls.

```bash
cd backend && source venv/bin/activate && TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/apex_pilot_demo_test python -m tests.support.pilot_demo --out ~/apex-synthetic/demo
```

### 7.5 Tests

```bash
cd backend && source venv/bin/activate && pytest -q
```

This uses `apex_test` and rebuilds it every session.

```bash
cd frontend && npm run lint
```

## 7a. Delivery sprint additions: consumer discovery and IC reports

On the deal page, three new controls follow the diligence workspace:
- **Ingest financials:** a button on each ready `.xlsx` document.
- **Consumer intelligence — autonomous discovery (Apify):** a panel with the **DISCOVER CONSUMER REVIEWS** button.
- **Investment Committee report:** a panel with **Generate IC Report**, versions, per-section regenerate and edit, evidence pop-ups, and PDF / DOCX export.

**Apify credential:** either `APIFY_API_TOKEN` in the backend's environment (local execution), or
`APIFY_AUTH_MODE=proxy` where an HTTPS egress proxy injects the Apify credential (for example a managed cloud
sandbox). In proxy mode the process holds no token, `HTTPS_PROXY` must be set, `APIFY_API_TOKEN` must not be set,
and authentication is verified with `GET /v2/users/me` before the first Actor run. Check either mode, without
starting any Actor, with `cd backend && python -m scripts.apify_live_test check`.

**Without a credential:**
- live runs are recorded as `blocked_config`, and no Actor is started;
- **Mock** mode (development only) runs the same pipeline on labelled synthetic data.

**Further reading:**
- Live setup and verification steps: `docs/SPRINT_RESULTS.md` §9.
- Scripted end-to-end demo: `python -m scripts.sprint_e2e_demo` (with the API and mock worker running).

## 8. What still prevents a successful local synthetic pilot

| # | Item | Effect | Status / workaround |
|---|---|---|---|
| L1 | The normal worker (`python -m agent_runtime.worker`) has no mock mode: without a key every diligence run fails with `LLM_NOT_CONFIGURED` | Diligence never completes | **Resolved locally** by `scripts/local_mock_worker.py` (new, dev-only, guarded). The output is the rule-based stand-in: workflow mechanics, **not model judgement**. Real analysis needs your approval for live LLM use (`docs/PILOT_ACTION_PLAN.md` §3). |
| L2 | `ENABLE_AUTH=False` on a fresh Postgres database: deal creation returns 500, because the placeholder admin user does not exist in `users` | The UI is unusable with auth off | Keep `ENABLE_AUTH=True`, as in §4. No code change made. |
| L3 | **Shared team workspace.** Each self-registered user gets their own workspace, and no route or UI adds a user to another's workspace. | Colleagues cannot see each other's deals | Single-operator pilot: works. Team pilot: an operator SQL insert into `workspace_memberships`, or a small admin feature (needs your approval; not built). |
| L4 | Roles: self-registration gives **Analyst**. Consumer-intelligence approvals need Partner or Admin. | Analysts cannot approve | Local operator: `python scripts/set_user_role.py EMAIL Partner` |
| L5 | No UI to create consumer-intelligence companies, terms or imports | Consumer evidence needs the curl steps in §7.3 | Works through the API. A UI form is a feature (not built). |
| L6 | The deal page shows two uploaders: the older **Documents** one and the pilot **Data room** | Easy to upload to the wrong one | Use the Data room uploader. |
| L7 | Single-machine risks: no backups, unencrypted local disk, tokens in localStorage, no MFA | Acceptable **only** for synthetic data | Real data stays blocked by `docs/PILOT_ACTION_PLAN.md` §4B (RLS, sessions, backups and the G-DATA gate). |
| L8 | `docker-compose.yml` uses the fixed password `postgres` | Local only; bound to 127.0.0.1 | Acceptable for synthetic data. Change it before real data. |

## 9. Render, Railway and Vercel: dependencies and residual risk

**Nothing Render-, Railway- or Vercel-specific is needed or used locally.** The following files are inert for local runs:
- `render.yaml`, `deploy/render.cutover.yaml`: Render Blueprints (start command migrates at boot).
- `vercel.json`: Vercel configuration.
- `backend/Dockerfile`: its `CMD` migrates at boot. Not used locally.
- `scripts/check_render_config.py` and the Render runbooks under `docs/runbooks/`: CI lint and documentation only.

**No code path requires Render to execute.** `normalize_database_url` accepts standard `postgresql://` URLs, and nothing reads Render environment variables.

**Residual risk (UNVERIFIED):**
- GitHub shows a Railway integration ("lively-mercy / production", last deployment 2026-07-25) and historical `main - apex-backend` deployments.
- If any hosted service is still connected to this repository with auto-deploy on, a merge to `main` could deploy and migrate there.
- This session has no Render or Railway access, so this could not be checked.
- Before merging anything, confirm in those dashboards that no service auto-deploys from this repository, or disconnect them. That is your action; nothing was changed here.

## 10. Stop and reset

Stop the API, worker and frontend with Ctrl+C in each terminal. Then stop the database; data is kept in the `apex_pgdata` volume:

```bash
docker compose stop db
```

To **delete all local data**, irreversibly:

```bash
docker compose down -v
```

Then delete `STORAGE_LOCAL_DIR`.
