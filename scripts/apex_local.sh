#!/usr/bin/env bash
# Apex Capital OS: repeatable local run (local-first, synthetic data, no external calls by default).
#
# Everyday use:
#   scripts/apex_local.sh up          start everything with one command: PostgreSQL (if needed), databases,
#                                     migrations (backed up first), checks, API, worker and web app; opens the
#                                     browser on macOS
#   scripts/apex_local.sh down [--db] stop the web app, worker and API (--db: also stop PostgreSQL)
#   scripts/apex_local.sh status      show what is running and the health checks
#   scripts/apex_local.sh backup [LABEL]  save the database, the document store and backend/.env to ~/apex-backups
#   scripts/apex_local.sh restore NAME  replace the current data with a backup (Apex must be down)
#   scripts/apex_local.sh backups     list the backups
#
# Individual steps (used by `up`; also usable on their own):
#   scripts/apex_local.sh setup       create backend/venv, install dependencies, write backend/.env if missing
#   scripts/apex_local.sh db-up       start PostgreSQL if needed, wait until it is ready, create the databases
#   scripts/apex_local.sh migrate     back up (if data exists), then alembic upgrade head + alembic check
#   scripts/apex_local.sh preflight   check tools, environment file and database (changes nothing)
#   scripts/apex_local.sh start       start API, worker and frontend in the background; wait until healthy
#   scripts/apex_local.sh logs [api|worker|web]
#   scripts/apex_local.sh stop [--db] same as down
#
# Options (environment variables):
#   APEX_DB_MODE=native|docker  native (default): a PostgreSQL on 127.0.0.1:5432, normally Homebrew
#                               postgresql@16, started with `brew services` when it is not running.
#                               docker: the docker compose service "db" (optional; not needed on a Mac).
#   APEX_BREW_PG=postgresql@16  Homebrew formula started by `up` / `db-up` in native mode
#   APEX_PYTHON=python3.13      Python used to create backend/venv
#   APEX_WORKER=mock|live       mock (default): rule-based stand-in, refuses to start if any provider key or
#                               Apify token is set. live: the real worker; it needs APEX_LLM_MODE=live, a
#                               provider key and, for deal data, separate written authorisation.
#   APEX_WEB=dev|prod           dev (default): next dev; prod: next build + next start
#   APEX_BACKUP_DIR=~/apex-backups   where backups are written
#   APEX_BACKUP_KEEP=14         how many backups `backup` keeps (older ones are deleted, newest first kept)
#   APEX_NO_BROWSER=1           `up` does not open the browser
#   APEX_YES=1                  `restore` does not ask for confirmation
#
# Works with macOS's bash 3.2. Never migrates on start. Never prints secrets. Application data is only replaced by
# `restore`, which first saves a backup of the current state; `backup` deletes only its own oldest backups.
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
BREW_PG="${APEX_BREW_PG:-postgresql@16}"
DB_HOST=127.0.0.1
DB_PORT=5432
BACKUP_ROOT="${APEX_BACKUP_DIR:-$HOME/apex-backups}"
BACKUP_KEEP="${APEX_BACKUP_KEEP:-14}"
BACKUP_MARK="apex-local-backup v1"
STARTED=""          # processes launched by this invocation (stopped again if the start fails)
LAST_BACKUP=""

say()  { printf '%s\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; FAILS=$((FAILS + 1)); }
warn() { printf '  [warn] %s\n' "$*"; }
die()  { printf 'apex_local: %s\n' "$*" >&2; exit 1; }

db_mode() { echo "${APEX_DB_MODE:-native}"; }

# Homebrew installs postgresql@16 and node@22 "keg-only" (not on PATH): add their bin directories when needed
brew_path() {   # command formula
  command -v "$1" >/dev/null 2>&1 && return 0
  command -v brew >/dev/null 2>&1 || return 0
  local p
  p="$(brew --prefix "$2" 2>/dev/null)/bin"
  if [ -x "$p/$1" ]; then PATH="$p:$PATH"; export PATH; fi
}
brew_path pg_isready "$BREW_PG"
brew_path node node@22

# read one key from backend/.env without sourcing it (values may contain shell metacharacters)
env_get() {
  [ -f "$ENV_FILE" ] || return 0
  grep -E "^[[:space:]]*$1=" "$ENV_FILE" | tail -n1 | sed -E "s/^[[:space:]]*$1=//; s/^['\"]//; s/['\"][[:space:]]*$//"
}

venv_run() { (cd "$BACKEND" && "$VENV_PY" "$@"); }

# DATABASE_URL as libpq understands it (drops a SQLAlchemy "+driver" suffix)
db_url() { env_get DATABASE_URL | sed -E 's#^postgres(ql)?\+[A-Za-z0-9_]+://#postgresql://#'; }

compose() { (cd "$ROOT" && docker compose "$@"); }

sha256() { if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$@"; else sha256sum "$@"; fi; }

pg_ready() { pg_isready -h "$DB_HOST" -p "$DB_PORT" -q >/dev/null 2>&1; }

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
    if ! command -v docker >/dev/null 2>&1; then bad "docker not found: use the default native mode with Homebrew PostgreSQL"
    elif ! docker info >/dev/null 2>&1; then bad "Docker is installed but not running"
    else ok "Docker is running"; fi
  else
    if command -v pg_isready >/dev/null 2>&1; then
      ok "PostgreSQL tools available"
      pg_ready && ok "PostgreSQL accepting connections on $DB_HOST:$DB_PORT" \
               || warn "PostgreSQL is not running on $DB_HOST:$DB_PORT ('up' or 'db-up' starts it)"
    else bad "PostgreSQL tools not found (brew install postgresql@16)"; fi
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
  command -v npm >/dev/null 2>&1 || die "npm not found (macOS: brew install node@22)"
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
  say "Setup done. Next: scripts/apex_local.sh up"
}

# ------------------------------------------------------------------ database
ensure_db_server() {
  if [ "$(db_mode)" = docker ]; then
    command -v docker >/dev/null 2>&1 || die "docker not found (the default native mode needs no Docker: unset APEX_DB_MODE)"
    docker info >/dev/null 2>&1 || die "Docker is not running"
    compose up -d db || die "docker compose up failed"
    i=0; until compose exec -T db pg_isready -U postgres -d apex_dev >/dev/null 2>&1; do
      i=$((i + 1)); [ $i -gt 60 ] && die "database did not become ready"; sleep 1; done
    say "  PostgreSQL ready (Docker, $DB_HOST:$DB_PORT; data in the apex_pgdata volume)"
    return 0
  fi
  command -v pg_isready >/dev/null 2>&1 || die "PostgreSQL tools not found (macOS: brew install $BREW_PG)"
  if pg_ready; then say "  PostgreSQL already running on $DB_HOST:$DB_PORT"; return 0; fi
  if command -v brew >/dev/null 2>&1; then
    say "  PostgreSQL not running: brew services start $BREW_PG"
    brew services start "$BREW_PG" >/dev/null 2>&1 || die "could not start $BREW_PG (check: brew services list)"
  else
    die "no PostgreSQL on $DB_HOST:$DB_PORT and Homebrew is not available to start one"
  fi
  i=0; until pg_ready; do
    i=$((i + 1)); [ $i -gt 30 ] && die "PostgreSQL did not accept connections within 30 s (check: brew services list)"; sleep 1; done
  say "  PostgreSQL started and accepting connections on $DB_HOST:$DB_PORT"
}

ensure_databases() {
  [ "$(db_mode)" = docker ] && return 0       # the compose service creates its databases
  local db
  for db in apex_dev apex_test; do
    if ! psql -h "$DB_HOST" -p "$DB_PORT" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" 2>/dev/null | grep -q 1; then
      createdb -h "$DB_HOST" -p "$DB_PORT" "$db" || die "could not create database $db"
      say "  created database $db"
    fi
  done
  if [ -f "$ENV_FILE" ]; then
    psql "$(db_url)" -tAc "SELECT 1" >/dev/null 2>&1 || die "the app's DATABASE_URL in backend/.env does not connect"
  fi
  say "  databases ready (apex_dev, apex_test)"
}

cmd_db_up() { ensure_db_server; ensure_databases; }

db_has_tables() {
  local n
  if [ "$(db_mode)" = docker ]; then
    n="$(compose exec -T db psql -U postgres -d apex_dev -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" 2>/dev/null)"
  else
    n="$(psql "$(db_url)" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" 2>/dev/null)"
  fi
  [ -n "$n" ] && [ "$n" -gt 0 ] 2>/dev/null
}

cmd_migrate() {
  [ -x "$VENV_PY" ] || die "run setup first"
  CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
  case "$CUR" in
    *"(head)"*)
      say "  database at the latest migration ($CUR)"
      venv_run -m alembic check >/dev/null 2>&1 || die "models and schema disagree (run: cd backend && venv/bin/python -m alembic check)"
      return 0 ;;
    *rror*|*refused*|*"could not"*|*Traceback*) die "cannot read the migration state: $CUR" ;;
  esac
  if db_has_tables; then
    say "  database is behind (${CUR:-no revision recorded}): backing up before migrating"
    do_backup pre-migrate || die "backup failed; not migrating"
  else
    say "  empty database: nothing to back up"
  fi
  mkdir -p "$RUN"
  venv_run -m alembic upgrade head > "$RUN/migrate.log" 2>&1 \
    || die "migration failed (see .apex-local/migrate.log)${LAST_BACKUP:+; the data before it is in $LAST_BACKUP (scripts/apex_local.sh restore $(basename "$LAST_BACKUP"))}"
  say "  migrated to $(venv_run -m alembic current 2>/dev/null | tail -n1)"
  venv_run -m alembic check >/dev/null 2>&1 || die "models and schema disagree after migrating"
}

# ------------------------------------------------------------------ backup and restore
backup_names() {    # newest first; only directories written by this script
  [ -d "$BACKUP_ROOT" ] || return 0
  local p n
  for p in "$BACKUP_ROOT"/[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]*; do
    n="$(basename "$p")"
    [ -f "$p/MANIFEST" ] && grep -q "^$BACKUP_MARK" "$p/MANIFEST" && echo "$n"
  done | sort -r
}

prune_backups() {
  local n i=0
  for n in $(backup_names); do
    i=$((i + 1))
    if [ $i -gt "$BACKUP_KEEP" ]; then rm -rf "${BACKUP_ROOT:?}/$n" && say "  removed old backup $n"; fi
  done
}

do_backup() {       # [label] [noprune]
  local label="${1:-}" name d sd files i
  [ -f "$ENV_FILE" ] || die "backend/.env missing (run setup)"
  (umask 077; mkdir -p "$BACKUP_ROOT") || { say "  cannot create $BACKUP_ROOT"; return 1; }
  i=0
  while :; do   # mkdir is atomic: a name already taken (same second) is never reused
    name="$(date +%Y%m%d-%H%M%S)${label:+-$label}"
    d="$BACKUP_ROOT/$name"
    (umask 077; mkdir "$d" 2>/dev/null) && break
    i=$((i + 1)); [ $i -lt 4 ] || { say "  cannot create a backup directory in $BACKUP_ROOT"; return 1; }
    sleep 1
  done
  chmod 700 "$BACKUP_ROOT" "$d"
  if [ "$(db_mode)" = docker ]; then
    compose exec -T db pg_dump -U postgres -Fc apex_dev > "$d/apex_dev.dump"
  else
    pg_dump -Fc -f "$d/apex_dev.dump" "$(db_url)"
  fi
  if [ $? -ne 0 ] || [ ! -s "$d/apex_dev.dump" ]; then say "  database dump failed"; rm -rf "$d"; return 1; fi
  files="apex_dev.dump backend.env MANIFEST"
  sd="$(env_get STORAGE_LOCAL_DIR)"
  if [ -n "$sd" ] && [ -d "$sd" ]; then
    tar -C "$(dirname "$sd")" -czf "$d/documents.tgz" "$(basename "$sd")" || { say "  document store archive failed"; rm -rf "$d"; return 1; }
    files="$files documents.tgz"
  fi
  cp "$ENV_FILE" "$d/backend.env"
  {
    echo "$BACKUP_MARK"
    echo "created: $(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "label: ${label:-manual}"
    echo "migration: $(venv_run -m alembic current 2>/dev/null | tail -n1)"
    echo "git_commit: $(git -C "$ROOT" rev-parse HEAD 2>/dev/null)"
    echo "document_store: ${sd:-none}"
  } > "$d/MANIFEST"
  (cd "$d" && sha256 $files > SHA256SUMS) || { say "  checksum failed"; rm -rf "$d"; return 1; }
  chmod 600 "$d"/*
  LAST_BACKUP="$d"
  say "  backup written: $d ($(du -sh "$d" 2>/dev/null | cut -f1))"
  [ "${2:-}" = noprune ] || prune_backups
}

cmd_backup() {
  case "${1:-}" in *[!A-Za-z0-9_-]*) die "a backup label may only contain letters, digits, - and _" ;; esac
  do_backup "${1:-}" || die "backup failed"
}

cmd_backups() {
  local n
  [ -n "$(backup_names)" ] || { say "No backups in $BACKUP_ROOT"; return 0; }
  say "Backups in $BACKUP_ROOT (newest first, keeping $BACKUP_KEEP):"
  for n in $(backup_names); do say "  $n  ($(du -sh "$BACKUP_ROOT/$n" 2>/dev/null | cut -f1))"; done
}

app_running() { pid_alive api || pid_alive worker || pid_alive web; }

cmd_restore() {
  local name="${1:-}" d dbname maint sd parent tmp src ans
  [ -n "$name" ] || { cmd_backups; die "usage: scripts/apex_local.sh restore NAME (one of the backups above)"; }
  case "$name" in /*) d="$name" ;; *) d="$BACKUP_ROOT/$name" ;; esac
  [ -f "$d/MANIFEST" ] && grep -q "^$BACKUP_MARK" "$d/MANIFEST" && [ -f "$d/apex_dev.dump" ] \
    || die "$d is not a backup written by this script"
  app_running && die "Apex is running: stop it first (scripts/apex_local.sh down)"
  (cd "$d" && sha256 -c SHA256SUMS >/dev/null 2>&1) || die "checksum mismatch in $d: the backup is damaged; nothing was changed"
  say "Backup $(basename "$d") verified"
  ensure_db_server
  if [ "${APEX_YES:-}" != 1 ]; then
    printf 'This replaces the current Apex database and document store with backup %s.\nThe current state is backed up first. Type RESTORE to continue: ' "$(basename "$d")"
    read -r ans; [ "$ans" = RESTORE ] || die "cancelled; nothing was changed"
  fi
  if db_has_tables; then
    say "Saving the current state first"
    # not pruned here: pruning could delete the very backup being restored
    do_backup pre-restore noprune || die "could not back up the current state; nothing was changed"
  fi
  say "Restoring the database"
  if [ "$(db_mode)" = docker ]; then
    compose exec -T db dropdb -U postgres --if-exists apex_dev && compose exec -T db createdb -U postgres apex_dev \
      && compose exec -T db pg_restore -U postgres --no-owner --exit-on-error -d apex_dev < "$d/apex_dev.dump" \
      || die "database restore failed${LAST_BACKUP:+; the previous state is in $LAST_BACKUP}"
  else
    dbname="$(venv_run -c 'import sys;from sqlalchemy.engine import make_url;print(make_url(sys.argv[1]).database)' "$(db_url)")"
    maint="$(venv_run -c 'import sys;from sqlalchemy.engine import make_url;print(make_url(sys.argv[1]).set(database="postgres").render_as_string(hide_password=False))' "$(db_url)")"
    [ -n "$dbname" ] || die "cannot read the database name from DATABASE_URL"
    psql "$maint" -q -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$dbname\"" -c "CREATE DATABASE \"$dbname\"" \
      || die "could not recreate database $dbname (is something else connected to it?)${LAST_BACKUP:+; the previous state is in $LAST_BACKUP}"
    pg_restore --no-owner --exit-on-error -d "$(db_url)" "$d/apex_dev.dump" \
      || die "database restore failed${LAST_BACKUP:+; the previous state is in $LAST_BACKUP}"
  fi
  sd="$(env_get STORAGE_LOCAL_DIR)"
  if [ -f "$d/documents.tgz" ] && [ -n "$sd" ]; then
    say "Restoring the document store to $sd"
    parent="$(dirname "$sd")"; mkdir -p "$parent"
    tmp="$(mktemp -d "$parent/.apex-restore.XXXXXX")" || die "cannot create a temporary directory in $parent"
    tar -C "$tmp" -xzf "$d/documents.tgz" || { rm -rf "$tmp"; die "document store restore failed${LAST_BACKUP:+; the previous state is in $LAST_BACKUP}"; }
    src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n1)"
    [ -n "$src" ] || { rm -rf "$tmp"; die "the backup's document archive is empty"; }
    rm -rf "$sd" && mv "$src" "$sd" && rm -rf "$tmp" && chmod 700 "$sd"
  fi
  say "Restored $(basename "$d"). backend/.env was not changed (the backup's copy is $d/backend.env)."
  CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
  case "$CUR" in
    *"(head)"*) say "Database at the latest migration. Start Apex with: scripts/apex_local.sh up" ;;
    *) say "The backup is from an older version ($CUR): 'scripts/apex_local.sh up' backs it up again and migrates it" ;;
  esac
}

# ------------------------------------------------------------------ processes
pid_alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

kill_tree() {   # pid: children first (portable: pgrep -P exists on macOS and Linux)
  local p c
  p="$1"
  for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c"; done
  kill "$p" 2>/dev/null
}

tree_pids() { local c; echo "$1"; for c in $(pgrep -P "$1" 2>/dev/null); do tree_pids "$c"; done; }

stop_one() {    # name: graceful stop (up to 15 s), then force
  local n="$1" pids p i alive
  if pid_alive "$n"; then
    pids="$(tree_pids "$(cat "$RUN/$n.pid")")"
    kill_tree "$(cat "$RUN/$n.pid")"
    i=0
    while :; do
      alive=""; for p in $pids; do kill -0 "$p" 2>/dev/null && alive="$alive $p"; done
      [ -z "$alive" ] && break
      i=$((i + 1)); if [ $i -gt 15 ]; then kill -9 $alive 2>/dev/null; break; fi
      sleep 1
    done
    say "  stopped $n"
  fi
  rm -f "$RUN/$n.pid"
}

port_in_use() { # port: something answers on 127.0.0.1:port (curl exit 7 = nothing listening)
  curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$1/" >/dev/null 2>&1
  [ $? -ne 7 ]
}

other_workers() {   # worker processes not started by this script (a second worker must never run)
  local mine p out=""
  mine="$( pid_alive worker && tree_pids "$(cat "$RUN/worker.pid")" )"
  for p in $(pgrep -f "python[0-9.]* -m (agent_runtime[.]worker|scripts[.]local_mock_worker)" 2>/dev/null); do
    # only a Python process counts, not a shell or editor whose command line merely mentions the worker
    case "$(ps -o comm= -p "$p" 2>/dev/null)" in *[Pp]ython*) ;; *) continue ;; esac
    case " $(echo $mine) " in *" $p "*) ;; *) out="$out $p" ;; esac
  done
  echo $out
}

launch() {      # name dir command...
  local name="$1" dir="$2"; shift 2
  if pid_alive "$name"; then say "  $name already running (pid $(cat "$RUN/$name.pid"))"; return 0; fi
  # cd first, then background the command itself: $! is the server process, and no wrapper keeps the
  # caller's stdout open (so `start | tail` returns)
  (cd "$dir" || exit 1; nohup "$@" > "$RUN/$name.log" 2>&1 < /dev/null & echo $! > "$RUN/$name.pid")
  STARTED="$STARTED $name"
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

start_failed() {    # message: stop whatever this run started, so nothing is left half-running
  local n
  say "  startup failed: $1"
  for n in web worker api; do
    case " $STARTED " in *" $n "*) stop_one "$n" ;; esac
  done
  trap - INT TERM
  say "Nothing started by this attempt is left running. See the logs in .apex-local/ (scripts/apex_local.sh logs api|worker|web)."
  return 1
}

cmd_start() {
  mkdir -p "$RUN"
  [ -x "$VENV_PY" ] || die "run setup first"
  [ -f "$ENV_FILE" ] || die "backend/.env missing; run setup"
  CUR="$(venv_run -m alembic current 2>&1 | tail -n1)"
  case "$CUR" in *"(head)"*) ;; *) die "database not at the latest migration (${CUR:-unreachable}); run: scripts/apex_local.sh up" ;; esac
  # refuse to start next to something that is not ours: a port taken by another program, or a second worker
  pid_alive api || ! port_in_use "$API_PORT" || die "port $API_PORT is in use by another program; stop it first"
  pid_alive web || ! port_in_use "$WEB_PORT" || die "port $WEB_PORT is in use by another program; stop it first"
  [ -z "$(other_workers)" ] || die "another Apex worker is already running (pid $(other_workers)); only one may run: stop it first"
  trap 'start_failed "interrupted"; exit 130' INT TERM
  say "Starting Apex (worker: $WORKER_KIND, web: $WEB_KIND)"
  launch api "$BACKEND" "$VENV_PY" -m uvicorn main:app --host 127.0.0.1 --port "$API_PORT"
  if [ "$WORKER_KIND" = live ]; then
    launch worker "$BACKEND" "$VENV_PY" -m agent_runtime.worker
  else
    launch worker "$BACKEND" "$VENV_PY" -m scripts.local_mock_worker
  fi
  if [ "$WEB_KIND" = prod ]; then
    if ! pid_alive web; then
      say "  building the web app (next build)"
      (cd "$FRONTEND" && NEXT_PUBLIC_API_URL="http://127.0.0.1:$API_PORT" NEXT_TELEMETRY_DISABLED=1 npm run build > "$RUN/web-build.log" 2>&1) \
        || { start_failed "frontend build failed; see .apex-local/web-build.log"; return 1; }
    fi
    launch web "$FRONTEND" env NEXT_TELEMETRY_DISABLED=1 npx next start -H 127.0.0.1 -p "$WEB_PORT"
  else
    launch web "$FRONTEND" env NEXT_TELEMETRY_DISABLED=1 npx next dev -H 127.0.0.1 -p "$WEB_PORT"
  fi
  wait_http "http://127.0.0.1:$API_PORT/api/v1/health/readiness" 60 "API" || { start_failed "the API did not become healthy"; return 1; }
  sleep 2
  if pid_alive worker; then say "  worker running"
  else tail -n 5 "$RUN/worker.log" 2>/dev/null; start_failed "the worker exited; see .apex-local/worker.log"; return 1; fi
  wait_http "http://localhost:$WEB_PORT" 180 "web app" || { start_failed "the web app did not respond"; return 1; }
  trap - INT TERM
  say "Apex is running: open http://localhost:$WEB_PORT (stop with: scripts/apex_local.sh down)"
}

cmd_up() {
  [ -x "$VENV_PY" ] && [ -f "$ENV_FILE" ] && [ -d "$FRONTEND/node_modules" ] \
    || die "first-time setup is needed (needs internet once): scripts/apex_local.sh setup"
  mkdir -p "$RUN"
  say "[1/4] Database"
  ensure_db_server
  ensure_databases
  say "[2/4] Migrations"
  cmd_migrate
  say "[3/4] Checks"
  cmd_preflight > "$RUN/preflight.log" 2>&1 || { cat "$RUN/preflight.log"; die "preflight failed: fix the problems above, then run up again"; }
  say "  preflight passed"
  say "[4/4] Application"
  cmd_start || exit 1
  if [ -z "${APEX_NO_BROWSER:-}" ] && [ "$(uname -s)" = Darwin ]; then open "http://localhost:$WEB_PORT"; fi
}

cmd_stop() {
  local n
  for n in web worker api; do stop_one "$n"; done
  if [ "${1:-}" = "--db" ]; then
    if [ "$(db_mode)" = docker ]; then
      compose stop db && say "  stopped database (data kept in the apex_pgdata volume)"
    elif command -v brew >/dev/null 2>&1; then
      brew services stop "$BREW_PG" >/dev/null 2>&1 && say "  stopped PostgreSQL ($BREW_PG); data kept" \
        || say "  could not stop $BREW_PG (check: brew services list)"
    else
      say "  PostgreSQL was not started by Homebrew here; stop it yourself if needed"
    fi
  fi
  say "Apex is stopped."
}

cmd_status() {
  for n in api worker web; do
    if pid_alive "$n"; then say "  $n: running (pid $(cat "$RUN/$n.pid"))"; else say "  $n: stopped"; fi
  done
  if [ "$(db_mode)" = native ]; then
    pg_ready && say "  PostgreSQL: running on $DB_HOST:$DB_PORT" || say "  PostgreSQL: not running"
  fi
  R="$(curl -s --max-time 2 "http://127.0.0.1:$API_PORT/api/v1/health/readiness" 2>/dev/null)"; say "  API readiness: ${R:-unreachable}"
  curl -sf --max-time 3 -o /dev/null "http://localhost:$WEB_PORT" && say "  web app: http://localhost:$WEB_PORT" || say "  web app: unreachable"
  B="$(backup_names | head -n1)"; say "  latest backup: ${B:-none} ($BACKUP_ROOT)"
}

cmd_logs() { tail -n "${2:-60}" "$RUN/${1:-api}.log"; }

case "${1:-}" in
  up) cmd_up ;;
  down) shift; cmd_stop "${1:-}" ;;
  preflight) cmd_preflight ;;
  setup) cmd_setup ;;
  db-up) cmd_db_up ;;
  migrate) cmd_migrate ;;
  start) cmd_start ;;
  stop) shift; cmd_stop "${1:-}" ;;
  status) cmd_status ;;
  backup) shift; cmd_backup "${1:-}" ;;
  backups) cmd_backups ;;
  restore) shift; cmd_restore "${1:-}" ;;
  logs) shift; cmd_logs "$@" ;;
  *) sed -n '2,39p' "$0"; exit 2 ;;
esac
