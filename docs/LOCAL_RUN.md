# Running Apex on your Mac

Apex runs entirely on your Mac and is free:

- PostgreSQL comes from Homebrew; Docker is not needed.
- Documents are stored in a folder in your home directory.
- AI is the built-in rule-based stand-in (mock mode).
- Nothing calls Anthropic, OpenAI, Gemini, Apify or any other external service.

One script does everything: `scripts/apex_local.sh`.

| Every day | Command |
|---|---|
| Start Apex | `scripts/apex_local.sh up` |
| Stop Apex | `scripts/apex_local.sh down` |
| Stop Apex and PostgreSQL | `scripts/apex_local.sh down --db` |
| See what is running | `scripts/apex_local.sh status` |
| Back up now | `scripts/apex_local.sh backup` |

## 1. Install the tools (once, needs internet)

You need Homebrew (https://brew.sh). Then, in Terminal:

```bash
brew install python@3.13 node@22 postgresql@16
```

You don't need to change your `PATH`. Homebrew does not put `node@22` and `postgresql@16` on it, but the script
finds both through `brew --prefix`.

The PostgreSQL extension pgvector is not needed: without it, Apex scores documents exactly instead.

If your Terminal prompt starts with `(base)`, a Conda environment is active. Run `conda deactivate` first.

## 2. Get the code and set up (once, needs internet)

These steps download the code from GitHub. They only give you the launcher described here (`up`, `down`, `backup`,
`restore`) once that version has been pushed to the `claude/loving-albattani-irozvd` branch on GitHub. To check
after cloning, run `scripts/apex_local.sh help`: its first lines must list `up` and `down`. If they don't, the
updated files are not on GitHub yet: don't continue with an older launcher.

```bash
git clone https://github.com/AmolMenon/apex-capital-os.git
```

```bash
cd apex-capital-os && git checkout claude/loving-albattani-irozvd
```

```bash
scripts/apex_local.sh setup
```

`setup` does four things:

- creates `backend/venv` with Python 3.13 and installs the backend packages;
- installs the frontend packages;
- writes `backend/.env` from `backend/.env.local.example`;
- creates `~/apex-blobstore`, the folder where uploaded documents are kept.

`backend/.env` sets:

- the database `apex_dev` on 127.0.0.1, connecting as your macOS user (Homebrew's default; no password);
- two secrets, generated on your Mac and never printed;
- local document storage in `~/apex-blobstore`;
- test AI mode, with live collection disabled.

An existing `backend/.env` is never overwritten.

After this step, Apex works without internet.

## 3. Start Apex

```bash
scripts/apex_local.sh up
```

`up` runs four steps and stops at the first problem.

1. **Database.**
   - If PostgreSQL is not running, `up` starts it with `brew services start postgresql@16`.
   - It waits until PostgreSQL accepts connections, for up to 30 seconds.
   - It creates the databases `apex_dev` and `apex_test` if they don't exist.
   - It checks that the app's connection settings work.
2. **Migrations.**
   - If the database is already up to date, nothing changes.
   - If it is behind and holds data, `up` **takes a backup first**, then migrates.
   - If the migration fails, `up` stops and prints the exact `restore` command for that backup.
   - An empty database is migrated without a backup, because there is nothing to save.
3. **Checks.** The safety preflight: local database, no model keys or Apify tokens set, authentication on.
4. **Application.** `up` starts the API, exactly one worker and the web app, then waits until each one is healthy.
   It then opens http://localhost:3000 in your browser.

`up` takes about 10 seconds. The first page you open after each start can take a little longer while the web app
compiles it.

Running `up` while Apex is already running is safe. It reports that everything is already running and starts
nothing twice.

**If startup fails, nothing is left half-running.** If the API, worker or web app does not become healthy, or you
press Ctrl-C, `up` stops whatever it started. It never touches processes it did not start.

`up` also refuses to start in two cases:

- another program is using port 8000 or 3000;
- another Apex worker is already running. Two workers must never process the same queue.

The first time you open Apex, register an account. Self-registered accounts are Analysts. Approving an IC report
needs a Partner or Admin account.

## 4. Stop Apex

```bash
scripts/apex_local.sh down
```

`down` stops the web app, the worker and the API. It waits up to 15 seconds for each to finish cleanly before
forcing it. PostgreSQL keeps running in the background. It uses little memory, and the next `up` is faster.

To stop PostgreSQL too, for example before shutting down your Mac:

```bash
scripts/apex_local.sh down --db
```

Your data is kept either way:

- the database is in Homebrew's PostgreSQL data folder;
- documents are in `~/apex-blobstore`.

Restarting or shutting down the Mac without running `down` does not lose saved data. Run `down` anyway, so that
nothing is stopped in the middle of writing.

## 5. Backups and restore

Backups go to `~/apex-backups`. Each one is a folder named by date and time, for example
`20261209-091306` or `20261209-091341-pre-migrate`.

Each backup folder contains:

| File | What it is |
|---|---|
| `apex_dev.dump` | the whole database: deals, reports, reviews, users |
| `documents.tgz` | the document store (`~/apex-blobstore`) |
| `backend.env` | a copy of your settings file. It contains your local secrets: keep backups private |
| `MANIFEST` | when the backup was made, which migration it is at, which code version made it |
| `SHA256SUMS` | checksums, verified before any restore |

Folders and files are readable only by your user.

**Making backups**

```bash
scripts/apex_local.sh backup
```

You can add a label to the backup name: `scripts/apex_local.sh backup before_demo`. A label may contain only
letters, digits, `-` and `_`.

Apex can be running or stopped. The database copy is always consistent. If an upload is still being saved, its
file may be missed, so back up when no upload is in progress, or after `down`.

The script also backs up automatically:

- before every migration (`-pre-migrate`);
- before a restore, when the current database has tables (`-pre-restore`; see "Restoring a backup").

**Retention: the 14 most recent backups are kept.** Each new backup deletes the oldest ones beyond 14. Only folders
this script created are counted or deleted. Anything else you put in `~/apex-backups` is left alone. To keep a
backup permanently, copy it somewhere else.

You can change the location or the number to keep: `APEX_BACKUP_DIR=/Volumes/Backup/apex` and
`APEX_BACKUP_KEEP=30`. Set them before the command, or in your `~/.zshrc`.

**Listing backups**

```bash
scripts/apex_local.sh backups
```

**Restoring a backup**

```bash
scripts/apex_local.sh down
```

```bash
scripts/apex_local.sh restore 20261209-091306
```

`restore` does the following:

1. Refuses while Apex is running.
2. Verifies the backup's checksums. A damaged backup is refused and nothing is changed.
3. Asks you to type `RESTORE`.
4. If the current database has tables, saves the current state as a new `-pre-restore` backup first, so the
   restore can be undone. If the current database is empty or missing, no pre-restore backup is made: there is no
   database to save. In that case, any files already in `~/apex-blobstore` are replaced without a copy, so run
   `scripts/apex_local.sh backup` first if you want to keep them.
5. Replaces the database and the document store with the backup's copies.

`restore` does not change `backend/.env`. The backup keeps its own copy if you ever need it.

Then start Apex again with `scripts/apex_local.sh up`. If the backup came from an older version, `up` backs it up
and migrates it.

**Keep a copy off the Mac.** All backups are on the same disk as the data. A failed disk or a lost Mac loses
both. Every so often, copy `~/apex-backups` to an external drive. Time Machine also covers it, because it is in your
home folder.

## 6. What runs

| Process | Command | Address |
|---|---|---|
| API | `uvicorn main:app` | 127.0.0.1:8000 |
| Worker | `python -m scripts.local_mock_worker` (rule-based stand-in model) | none: it polls the job queue in PostgreSQL |
| Web app | `next dev` | localhost:3000 (only this Mac) |
| Database | Homebrew `postgresql@16` | 127.0.0.1:5432 |

All four listen only on your Mac. Nothing is reachable from your network.

The worker handles everything that is queued:

- document ingestion and evidence extraction;
- diligence runs;
- IC report generation.

If the worker is stopped, uploads stay `queued` and reports stay "generating".

Logs and process IDs are kept in `.apex-local/` in the repository folder. Git ignores this folder.

| Command | What it does |
|---|---|
| `scripts/apex_local.sh status` | Shows the three processes, PostgreSQL, the health checks and the latest backup |
| `scripts/apex_local.sh logs api` | Shows the last 60 lines of a log; also `worker` or `web` |
| `scripts/apex_local.sh preflight` | Runs only the safety checks |

The individual steps `db-up`, `migrate`, `start` and `stop` still exist, and `up` and `down` use them.

## 7. Safety defaults (unchanged, checked by every `up`)

- Authentication is on. The JWT secret has at least 32 characters.
- The database must be local, and `APP_ENV=development`.
- Documents are stored outside the repository.
- The mock worker, and the preflight, refuse to start if any of these is set:
  - a model key: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `GEMINI_API_KEY`;
  - an Apify token: `APIFY_TOKEN` or `APIFY_API_TOKEN`;
  - `APIFY_AUTH_MODE=proxy`. In proxy mode an HTTPS proxy supplies the Apify credential, so it counts as a live
    credential.
- Live AI is only ever switched on by `APEX_AI=live` (section 11). It is never on by default. Do not put a key or
  any of the live AI settings in `backend/.env` or your shell profile.

## 8. Troubleshooting

| Message | What to do |
|---|---|
| `first-time setup is needed` | Run `scripts/apex_local.sh setup` once, with internet. |
| `PostgreSQL tools not found` | `brew install postgresql@16` |
| `could not start postgresql@16` or `did not accept connections within 30 s` | Run `brew services list`. If another PostgreSQL version (for example `postgresql@14` or Postgres.app) is using port 5432, stop it. Then try again. |
| `the app's DATABASE_URL in backend/.env does not connect` | `backend/.env` was written for a different setup (for example Docker). Rename it to `backend/.env.old`, run `setup`, and copy any settings you need back. |
| `port 8000 (or 3000) is in use by another program` | Find it with `lsof -i :8000` and quit it. |
| `another Apex worker is already running` | Another copy of Apex is running, perhaps from a second checkout. Stop it with `down` in that folder. |
| `the worker exited` | `scripts/apex_local.sh logs worker`. Usually a model key or Apify variable is set in your shell: list the variable names (never their values) with `env \| grep -oE '^[A-Z_]*(API_KEY\|APIFY)[A-Z_]*'`, then `unset` each one listed. |
| `migration failed` | Nothing was started. The message names the backup taken just before; `restore` it, then report the error in `.apex-local/migrate.log`. |
| `pg_dump: server version mismatch` | An older `pg_dump` is first on your `PATH`. Run `brew unlink postgresql@14` (or whichever version), or put `$(brew --prefix postgresql@16)/bin` first. |
| The page loads but uploads stay `queued` | The worker is not running: check `scripts/apex_local.sh status`, then run `up` again. |

## 9. Known behaviour and limits

- **Internet.** Only `setup` needs internet. Daily use works offline.
  - The optional production web mode (`APEX_WEB=prod scripts/apex_local.sh up`) runs `next build`. That needs
    internet once, to download the Google fonts. Offline, the build fails cleanly and nothing is left running.
    The default development mode does not need it.
- **Onboarding claim extraction.** In the default (mock) mode the legacy "extract claims" step reports that it
  was skipped, because no language model is configured. It works in live AI mode (section 11). The data room, document intelligence, evidence,
  financials, market, risks and IC reports are unaffected.
- **Smoke test.** The first test in `frontend/e2e/smoke.spec.ts` passes only in CI (`APP_ENV=test`). It is
  expected to fail against a local development instance.
- **Report readiness.** A new IC report shows "being generated" until the worker finishes it.
- **Docker is optional.** `APEX_DB_MODE=docker` uses the `db` service in `docker-compose.yml` instead of
  Homebrew PostgreSQL. It is not needed on a Mac. Docker Desktop needs a paid licence in larger organisations.
- **What a backup does not cover.** Your code checkout and `frontend/.env.local` are not backed up; they are
  recreated by `git clone` and `setup`.

## 10. Start completely fresh

This deletes all Apex data. Take a backup first if you might want it back.

```bash
scripts/apex_local.sh backup
```

```bash
scripts/apex_local.sh down
```

```bash
"$(brew --prefix postgresql@16)/bin/dropdb" apex_dev && rm -rf ~/apex-blobstore && mkdir -m 700 ~/apex-blobstore
```

```bash
scripts/apex_local.sh up
```

`up` recreates the database and migrates it.

## 11. Live AI with Claude (`APEX_AI=live`)

Live AI runs the same app with Anthropic's Claude in place of the mock worker. It uses the gateway that is already
in the code. It runs as a separate instance: its own database (`apex_ai`), document store (`~/apex-blobstore-ai`)
and backups (`~/apex-backups-ai`). Your mock-mode data in `apex_dev` is not touched and is never sent anywhere.

**Only synthetic or public company information may go into the AI instance.** Every document uploaded there is
sent to Anthropic when it is analysed. The app cannot tell confidential documents from public ones. Never upload
DSGCP or portfolio-company material to it.

### Store the key (once)

```bash
scripts/apex_local.sh ai-key-set
```

It asks for the workspace id of the dedicated Anthropic workspace (`wrkspc_...`), then for the API key at a hidden
prompt (twice). Both go into your login Keychain. The key is never shown, written to a file or put on a command
line. Check with `ai-key-check`; remove with `ai-key-delete`.

### Check, then one paid test call

```bash
APEX_AI=live scripts/apex_local.sh ai-preflight
```

No model call is made. It checks the Keychain, the workspace pin, model and limits, the spending cap, that no key
is in `backend/.env`, that Apify is off, and the gateway configuration.

```bash
APEX_AI=live scripts/apex_local.sh ai-smoke
```

This makes one paid call (a fixed "2 + 3" prompt, no deal data; at most about USD 0.02). You must type `SEND`.

### Run, and watch the spend

```bash
APEX_AI=live scripts/apex_local.sh up
```

```bash
APEX_AI=live scripts/apex_local.sh ai-usage
```

Stop with `scripts/apex_local.sh down`, as usual. To switch between mock and live mode, run `down` first; the
launcher refuses to mix them.

### What it does

- **Claude is used by:** document evidence extraction, the ten-stage diligence run (business model, market,
  competition, commercial, financial, founders, risks, red team, memo), the financial, market and investment
  specialists, the IC report sections, and the legacy claim extraction, investor review and evaluate endpoints.
- **Still deterministic:** the consumer specialist, the investment scoring and the IC recommendation, which are
  computed by rules. The model cannot change them. Apify collection stays off.
- **Limits:** model `claude-sonnet-5-5`, effort medium, at most 12,000 output tokens per call (thinking
  included), 240 s timeout, 2 retries. A hard cap of USD 25 on all recorded spend in `apex_ai`, below the USD 30
  limit of the Anthropic workspace; when it is reached, calls are refused before they are sent.
- **The key** is given only to the API and worker processes when they start, never to the web app.

Options, all optional: `APEX_AI_MODEL`, `APEX_AI_EFFORT` (low, medium, high), `APEX_AI_MAX_OUTPUT_TOKENS`
(1024–16384), `APEX_AI_CAP_USD` (must stay below `APEX_AI_PROVIDER_LIMIT_USD`, default 30),
`APEX_AI_MONTHLY_USD`.
