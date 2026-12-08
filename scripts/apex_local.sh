#!/usr/bin/env bash
# Apex Capital OS: repeatable local run (local-first, synthetic data, no external calls by default).
#
#   scripts/apex_local.sh preflight   check tools, environment file and database (changes nothing)
#   scripts/apex_local.sh setup       create backend/venv, install dependencies, write backend/.env if missing
#   scripts/apex_local.sh db-up       start the database (Docker) or check the native PostgreSQL
#   scripts/apex_local.sh migrate     back up (if data exists), then alembic upgrade head + alembic check
#   scripts/apex_local.sh start       start API, worker and frontend in the background; wait until healthy
#   scripts/apex_local.sh status      show what is running and the health checks
#   scripts/apex_local.sh logs [api|worker|web]
#   scripts/apex_local.sh stop [--db] stop API, worker and frontend (and the Docker database with --db)
#
# Options (environment variables):
#   APEX_DB_MODE=docker|native  docker (default when docker is installed): docker compose service "db";
#                               native: a PostgreSQL you run yourself (e.g. Homebrew postgresql@16)
#   APEX_PYTHON=python3.13      Python used to create backend/venv
#   APEX_WORKER=mock|live       mock (default): rule-based stand-in, refuses to start if any provider key or
#                               Apify token is set. live: the real worker; it needs APEX_LLM_MODE=live, a
#                               provider key and, for deal data, separate written authorisation.
#   APEX_WEB=dev|prod           dev (default): next dev; prod: next build + next start
#
# Works with macOS's bash 3.2. Never migrates on start; never deletes data; never prints secrets.
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
RUN="$ROOT/.apex-local"
ENV_FILE="$BACKEND/.env"
API_PORT="${APEX_API_PORT:-8000}"
WEB_PORT="${APEX_WEB_PORT:-3000}"
WORKER_KIND="${APEX_WORKER:-mock}"
WEB_KIND="${APEX_WEB:-dev}"
PY_BOOT="${APEX_PYTHON:-python3.13}"
VENV_PY="$BACKEND/venv/bin/python"

say()  { printf '%s\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; FAILS=$((FAILS + 1)); }
warn() { printf '  [warn] %s\n' "$*"; }
die()  { printf 'apex_local: %s\n' "$*" >&2; exit 1; }

db_mode() {
  if [ -n "${APEX_DB_MODE:-}" ]; then echo "$APEX_DB_MODE"
  elif command -v docker >/dev/null 2>&1; then echo docker
  else echo native; fi
}

# read one key from backend/.env without sourcing it (values may contain shell metacharacters)
env_get() {
  [ -f "$ENV_FILE" ] || return 0
  grep -E "^[[:space:]]*$1=" "$ENV_FILE" | tail -n1 | sed -E "s/^[[:space:]]*$1=//; s/^['\"]//; s/['\"][[:space:]]*$//"
}

venv_run() { (cd "$BACKEND" && "$VENV_PY" "$@"); }

# ------------------------------------------------------------------ preflight
cmd_preflight() {
  FAILS=0
  say "Tools"
  if command -v "$PY_BOOT" >/dev/null 2>&1 || [ -x "$VENV_PY" ]; then
    ok "Python: $( ( [ -x "$VENV_PY" ] && "$VENV_PY" --version ) || "$PY_BOOT" --version 2>&1)"
  else bad "$PY_BOOT not found (macOS: brew install python@3.13)"; fi
  if [ -x "$VENV_PY" ]; then
    case "$("$VENV_PY" -c 'import sys;print("%d.%d"%sys.version_info[:2])')" in
      3.13) ok "backend/venv uses Python 3.13" ;;
      *) bad "backend/venv is not Python 3.13; delete backend/venv and run setup again" ;;
    esac
  else warn "backend/venv missing (run: scripts/apex_local.sh setup)"; fi
  if [ -n "${CONDA_PREFIX:-}" ]; then
    warn "a Conda environment is active ($(basename "$CONDA_PREFIX")); the script uses backend/venv directly, but run 'conda deactivate' if python commands misbehave"
  fi
  if command -v node >/dev/null 2>&1; then
    NV="$(node -v)"; case "$NV" in v2[2-9]*|v[3-9][0-9]*) ok "Node $NV" ;; *) bad "Node $NV is too old; need 22 (brew install node@22)" ;; esac
  else bad "node not found (macOS: brew install node@22)"; fi
  [ -d "$FRONTEND/node_modules" ] && ok "frontend dependencies installed" || warn "frontend/node_modules missing (run setup)"

  say "Database ($(db_mode))"
  if [ "$(db_mode)" = docker ]; then
    if ! command -v docker >/dev/null 2>&1; then bad "docker not found: install Docker Desktop, or use APEX_DB_MODE=native with Homebrew PostgreSQL"
    elif ! docker info >/dev/null 2>&1; then bad "Docker is installed but not running: open Docker Desktop and wait for it to start"
    else ok "Docker is running"; fi
  else
    command -v pg_isready >/dev/null 2>&1 && ok "pg_isready available" || warn "pg_isready not found (brew install postgresql@16)"
  fi

  say "backend/.env"
  if [ ! -f "$ENV_FILE" ]; then bad "missing (run: scripts/apex_local.sh setup)"
  else
    [ "$(env_get APP_ENV)" = development ] && ok "APP_ENV=development" || bad "APP_ENV must be development for local use"
    DBU="$(env_get DATABASE_URL)"
    case "$DBU" in
      *@127.0.0.1*|*@localhost*|*host=/*) ok "DATABASE_URL is local" ;;
      "") bad "DATABASE_URL is not set" ;;
      *) bad "DATABASE_URL is not a local database" ;;
    esac
    [ "$(env_get ENABLE_AUTH)" = True ] && ok "authentication on" || bad "ENABLE_AUTH must be True"
    J="$(env_get JWT_SECRET_KEY)"; [ ${#J} -ge 32 ] && ok "JWT_SECRET_KEY set (${#J} chars)" || bad "JWT_SECRET_KEY must be at least 32 characters"
    [ "$(env_get STORAGE_BACKEND)" = local ] && ok "STORAGE_BACKEND=local" || bad "STORAGE_BACKEND must be local"
    SD="$(env_get STORAGE_LOCAL_DIR)"
    case "$SD" in
      /*) case "$SD/" in "$ROOT"/*) bad "STORAGE_LOCAL_DIR must be outside the repository" ;; *) ok "document store: $SD" ;; esac ;;
      *) bad "STORAGE_LOCAL_DIR must be an absolute path outside the repository" ;;
    esac
    if [ "$WORKER_KIND" = mock ]; then
      for k in ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY APIFY_TOKEN APIFY_API_TOKEN; do
        if [ -n "$(env_get $k)" ] || [ -n "$(printenv $k 2>/dev/null)" ]; then bad "$k is set: the mock worker refuses live credentials (unset it, or use APEX_WORKER=live with authorisation)"; fi
      done
      AM="$(env_get APIFY_AUTH_MODE)"; [ -n "$AM" ] || AM="$(printenv APIFY_AUTH_MODE 2>/dev/null)"
      [ "$AM" = proxy ] && bad "APIFY_AUTH_MODE=proxy is set: a proxy could supply Apify credentials; the mock worker refuses it (unset it)"
      [ "$(env_get APEX_LLM_MODE)" = test ] && ok "APEX_LLM_MODE=test (no model calls)" || warn "APEX_LLM_MODE is not test"
    fi
  fi
  if [ -x "$VENV_PY" ] && [ -f "$ENV_FILE" ]; then
    say "Migrations"
    CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
    case "$CUR" in
      *"(head)"*) ok "database at head: $CUR" ;;
      *rror*|*refused*|*"could not"*) bad "cannot reach the database: $CUR" ;;
      *) warn "database not at head (${CUR:-empty}); run: scripts/apex_local.sh migrate" ;;
    esac
  fi
  say ""
  [ "$FAILS" -eq 0 ] && say "Preflight passed." || say "Preflight: $FAILS problem(s) above."
  return "$FAILS"
}

# ------------------------------------------------------------------ setup
cmd_setup() {
  if [ ! -x "$VENV_PY" ]; then
    command -v "$PY_BOOT" >/dev/null 2>&1 || die "$PY_BOOT not found (macOS: brew install python@3.13; or set APEX_PYTHON)"
    say "Creating backend/venv with $PY_BOOT"
    "$PY_BOOT" -m venv "$BACKEND/venv" || die "venv creation failed"
  fi
  say "Installing backend dependencies"
  "$VENV_PY" -m pip install -q --upgrade pip || die "pip upgrade failed"
  "$VENV_PY" -m pip install -q -r "$BACKEND/requirements.txt" -r "$BACKEND/requirements-dev.txt" || die "pip install failed"
  say "Installing frontend dependencies"
  (cd "$FRONTEND" && npm ci --no-audit --no-fund) || die "npm ci failed"
  if [ ! -f "$ENV_FILE" ]; then
    STORE="${APEX_STORE_DIR:-$HOME/apex-blobstore}"
    mkdir -p "$STORE" && chmod 700 "$STORE"
    J="$("$VENV_PY" -c 'import secrets;print(secrets.token_urlsafe(48))')"
    H="$("$VENV_PY" -c 'import secrets;print(secrets.token_urlsafe(48))')"
    if [ "$(db_mode)" = docker ]; then
      DBU="postgresql://postgres:postgres@127.0.0.1:5432/apex_dev"; TDBU="postgresql://postgres:postgres@127.0.0.1:5432/apex_test"
    else
      DBU="postgresql://$(whoami)@127.0.0.1:5432/apex_dev"; TDBU="postgresql://$(whoami)@127.0.0.1:5432/apex_test"
    fi
    umask 077
    sed -e "s#__DATABASE_URL__#$DBU#" -e "s#__TEST_DATABASE_URL__#$TDBU#" -e "s#__JWT__#$J#" -e "s#__HMAC__#$H#" \
        -e "s#__STORE__#$STORE#" "$BACKEND/.env.local.example" > "$ENV_FILE"
    say "Wrote backend/.env (secrets generated locally, never printed; documents stored in $STORE)"
  else
    say "backend/.env exists; left unchanged"
  fi
  [ -f "$FRONTEND/.env.local" ] || printf 'NEXT_PUBLIC_API_URL=http://127.0.0.1:%s\n' "$API_PORT" > "$FRONTEND/.env.local"
  say "Setup done. Next: scripts/apex_local.sh db-up && scripts/apex_local.sh migrate && scripts/apex_local.sh start"
}

# ------------------------------------------------------------------ database
cmd_db_up() {
  if [ "$(db_mode)" = docker ]; then
    command -v docker >/dev/null 2>&1 || die "docker not found: install Docker Desktop, or use APEX_DB_MODE=native"
    docker info >/dev/null 2>&1 || die "Docker is not running: open Docker Desktop first"
    (cd "$ROOT" && docker compose up -d db) || die "docker compose up failed"
    i=0; until (cd "$ROOT" && docker compose exec -T db pg_isready -U postgres -d apex_dev >/dev/null 2>&1); do
      i=$((i + 1)); [ $i -gt 60 ] && die "database did not become ready"; sleep 1; done
    say "Database ready (Docker, 127.0.0.1:5432; data in the apex_pgdata volume)"
  else
    command -v pg_isready >/dev/null 2>&1 || die "pg_isready not found (brew install postgresql@16 && brew services start postgresql@16)"
    pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1 || die "no PostgreSQL on 127.0.0.1:5432 (brew services start postgresql@16)"
    for db in apex_dev apex_test; do
      psql -h 127.0.0.1 -p 5432 -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 \
        || createdb -h 127.0.0.1 -p 5432 "$db" || die "could not create $db"
    done
    say "Database ready (native PostgreSQL on 127.0.0.1:5432; apex_dev and apex_test exist)"
  fi
}

cmd_migrate() {
  [ -x "$VENV_PY" ] || die "run setup first"
  CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
  say "Current revision: ${CUR:-none}"
  case "$CUR" in *"(head)"*) say "Already at head."; venv_run -m alembic check; return $? ;; esac
  if [ -n "$CUR" ] && [ "$(db_mode)" = docker ]; then
    mkdir -p "$HOME/apex-backups"; F="$HOME/apex-backups/apex_dev-$(date +%Y%m%d-%H%M%S).dump"
    (cd "$ROOT" && docker compose exec -T db pg_dump -U postgres -Fc apex_dev) > "$F" && say "Backup: $F" || die "backup failed; not migrating"
  elif [ -n "$CUR" ] && command -v pg_dump >/dev/null 2>&1; then
    mkdir -p "$HOME/apex-backups"; F="$HOME/apex-backups/apex_dev-$(date +%Y%m%d-%H%M%S).dump"
    pg_dump -Fc "$(env_get DATABASE_URL)" > "$F" && say "Backup: $F" || die "backup failed; not migrating"
  fi
  venv_run -m alembic upgrade head || die "migration failed"
  venv_run -m alembic current | tail -n1
  venv_run -m alembic check || die "models and schema disagree"
}

# ------------------------------------------------------------------ processes
pid_alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

kill_tree() {   # pid: children first (portable: pgrep -P exists on macOS and Linux)
  local p c
  p="$1"
  for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c"; done
  kill "$p" 2>/dev/null
}

launch() {      # name dir command...
  local name="$1" dir="$2"; shift 2
  if pid_alive "$name"; then say "  $name already running (pid $(cat "$RUN/$name.pid"))"; return 0; fi
  # cd first, then background the command itself: $! is the server process, and no wrapper keeps the
  # caller's stdout open (so `start | tail` returns)
  (cd "$dir" || exit 1; nohup "$@" > "$RUN/$name.log" 2>&1 < /dev/null & echo $! > "$RUN/$name.pid")
  say "  $name started (pid $(cat "$RUN/$name.pid"), log .apex-local/$name.log)"
}

wait_http() {   # url seconds name
  local i=0
  until curl -sf --max-time 2 "$1" >/dev/null 2>&1; do
    i=$((i + 1))
    if [ $i -gt "$2" ]; then say "  $3 not responding at $1; see logs"; return 1; fi
    sleep 1
  done
  say "  $3 healthy: $1"
}

cmd_start() {
  mkdir -p "$RUN"
  [ -x "$VENV_PY" ] || die "run setup first"
  [ -f "$ENV_FILE" ] || die "backend/.env missing; run setup"
  CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
  case "$CUR" in *"(head)"*) ;; *) die "database not at the latest migration (${CUR:-unreachable}); run: scripts/apex_local.sh migrate" ;; esac
  say "Starting Apex (worker: $WORKER_KIND, web: $WEB_KIND)"
  launch api "$BACKEND" "$VENV_PY" -m uvicorn main:app --host 127.0.0.1 --port "$API_PORT"
  if [ "$WORKER_KIND" = live ]; then
    launch worker "$BACKEND" "$VENV_PY" -m agent_runtime.worker
  else
    launch worker "$BACKEND" "$VENV_PY" -m scripts.local_mock_worker
  fi
  if [ "$WEB_KIND" = prod ]; then
    (cd "$FRONTEND" && NEXT_PUBLIC_API_URL="http://127.0.0.1:$API_PORT" NEXT_TELEMETRY_DISABLED=1 npm run build > "$RUN/web-build.log" 2>&1) \
      || die "frontend build failed; see .apex-local/web-build.log"
    launch web "$FRONTEND" env NEXT_TELEMETRY_DISABLED=1 npx next start -p "$WEB_PORT"
  else
    launch web "$FRONTEND" env NEXT_TELEMETRY_DISABLED=1 npx next dev -p "$WEB_PORT"
  fi
  RC=0
  wait_http "http://127.0.0.1:$API_PORT/api/v1/health/readiness" 60 "API" || RC=1
  sleep 2; pid_alive worker && say "  worker running" || { say "  worker exited; see .apex-local/worker.log"; tail -n 5 "$RUN/worker.log"; RC=1; }
  wait_http "http://localhost:$WEB_PORT" 180 "web app" || RC=1
  [ $RC -eq 0 ] && say "Apex is running: open http://localhost:$WEB_PORT (stop with: scripts/apex_local.sh stop)"
  return $RC
}

tree_pids() { local c; echo "$1"; for c in $(pgrep -P "$1" 2>/dev/null); do tree_pids "$c"; done; }

cmd_stop() {
  local n pids p i alive
  for n in web worker api; do
    if pid_alive "$n"; then
      pids="$(tree_pids "$(cat "$RUN/$n.pid")")"
      kill_tree "$(cat "$RUN/$n.pid")"
      i=0                         # wait for a graceful exit (up to 15 s), then force
      while :; do
        alive=""; for p in $pids; do kill -0 "$p" 2>/dev/null && alive="$alive $p"; done
        [ -z "$alive" ] && break
        i=$((i + 1)); if [ $i -gt 15 ]; then kill -9 $alive 2>/dev/null; break; fi
        sleep 1
      done
      say "  stopped $n"
    fi
    rm -f "$RUN/$n.pid"
  done
  if [ "${1:-}" = "--db" ] && [ "$(db_mode)" = docker ]; then (cd "$ROOT" && docker compose stop db) && say "  stopped database (data kept in the apex_pgdata volume)"; fi
}

cmd_status() {
  for n in api worker web; do
    if pid_alive "$n"; then say "  $n: running (pid $(cat "$RUN/$n.pid"))"; else say "  $n: stopped"; fi
  done
  R="$(curl -s --max-time 2 "http://127.0.0.1:$API_PORT/api/v1/health/readiness" 2>/dev/null)"; say "  API readiness: ${R:-unreachable}"
  curl -sf --max-time 3 -o /dev/null "http://localhost:$WEB_PORT" && say "  web app: http://localhost:$WEB_PORT" || say "  web app: unreachable"
}

cmd_logs() { tail -n "${2:-60}" "$RUN/${1:-api}.log"; }

case "${1:-}" in
  preflight) cmd_preflight ;;
  setup) cmd_setup ;;
  db-up) cmd_db_up ;;
  migrate) cmd_migrate ;;
  start) cmd_start ;;
  stop) shift; cmd_stop "${1:-}" ;;
  status) cmd_status ;;
  logs) shift; cmd_logs "$@" ;;
  *) sed -n '2,22p' "$0"; exit 2 ;;
esac
