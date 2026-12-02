"""Fixed-command privileged database runner (Phase 1 plan §M, Stage 1.0b).

Executed only by the approved ``db-migrate`` GitHub workflow (or a test). Never
imported by the API. Reads its owner credential from ``MIGRATION_DATABASE_URL``
and nothing else; never prints URLs or passwords.

Actions (the workflow offers exactly these as a fixed choice):

``verify``              read-only: report connected role, revision, ownership check.
``upgrade``             ``alembic upgrade head`` as the schema owner, logged to
                        ``ops.migration_log`` with git SHA, actor and approvers.
``set-role-passwords``  give LOGIN + a password to the runtime roles named by
                        APEX_APP_PASSWORD / APEX_OPS_PASSWORD /
                        APEX_AUDIT_READER_PASSWORD / APEX_OWNER_PASSWORD. Each is
                        sent as a client-computed SCRAM-SHA-256 verifier, so the
                        plaintext never reaches the server or its logs.
``bootstrap-owner``     one-time cutover step: create ``apex_owner`` and transfer
                        ownership of the application schema objects to it.

Usage: python -m migrate_runner <action>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import urllib.request
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from core.config import normalize_database_url

ACTIONS = ("verify", "upgrade", "set-role-passwords", "bootstrap-owner")
APPLICATION_NAME = "apex-migrate-gha"
OWNER_ROLE = "apex_owner"
RUNTIME_ROLES = ("apex_app", "apex_ops", "apex_audit_reader")
PASSWORD_ENV = {
    "APEX_APP_PASSWORD": "apex_app",
    "APEX_OPS_PASSWORD": "apex_ops",
    "APEX_AUDIT_READER_PASSWORD": "apex_audit_reader",
    "APEX_OWNER_PASSWORD": OWNER_ROLE,
}
MIN_PASSWORD_LENGTH = 32
PRIVILEGED_ATTRS = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")
SCRAM_ITERATIONS = 4096
BACKEND_DIR = Path(__file__).resolve().parent


class RunnerRefused(RuntimeError):
    """A precondition failed; nothing was changed."""


# --------------------------------------------------------------------------- helpers
def scram_sha256_verifier(password: str, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS) -> str:
    """PostgreSQL SCRAM-SHA-256 verifier (RFC 5802/7677), as stored in pg_authid."""
    salt = salt or secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def _engine(env):
    url = env.get("MIGRATION_DATABASE_URL", "").strip()
    if not url:
        raise RunnerRefused("MIGRATION_DATABASE_URL is not set")
    url = normalize_database_url(url)
    if not url.startswith("postgresql"):
        raise RunnerRefused("MIGRATION_DATABASE_URL must be a PostgreSQL URL")
    return create_engine(url, poolclass=NullPool, connect_args={"application_name": APPLICATION_NAME})


def _role(conn) -> str:
    return conn.execute(text("SELECT current_user")).scalar()


def _require_schema_owner(conn) -> None:
    """The connected role must own the migrated schema (or, before any migration,
    be able to create in it) and must not be a runtime role."""
    role = _role(conn)
    if role in RUNTIME_ROLES:
        raise RunnerRefused(f"connected as runtime role {role}; migrations require the schema owner")
    owns = conn.execute(text(
        "SELECT pg_has_role(current_user, c.relowner, 'USAGE') FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = 'alembic_version'")).scalar()
    if owns is None:
        owns = conn.execute(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")).scalar()
    if not owns:
        raise RunnerRefused(f"connected role {role} does not own the schema")


def _current_revision(conn):
    from alembic.runtime.migration import MigrationContext

    return MigrationContext.configure(conn).get_current_revision()


def _approvers(env) -> str:
    """Best effort: the approvers of this workflow run's deployment review."""
    token, run_id, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_RUN_ID"), env.get("GITHUB_REPOSITORY")
    if not (token and run_id and repo):
        return "unknown"
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/approvals",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
        return ",".join(sorted({a["user"]["login"] for a in data if a.get("state") == "approved"})) or "none"
    except Exception:
        return "unavailable"


def _log_table_exists(conn) -> bool:
    return bool(conn.execute(text("SELECT to_regclass('ops.migration_log') IS NOT NULL")).scalar())


def _log(engine, env, action, status, before=None, after=None, error_class=None, log_id=None):
    with engine.begin() as conn:
        if not _log_table_exists(conn):
            return None
        if log_id is None:
            return conn.execute(text(
                "INSERT INTO ops.migration_log (action, status, revision_before, git_sha, actor, approvers, run_id, "
                "finished_at) VALUES (:a, :s, :b, :sha, :actor, :appr, :run, "
                "CASE WHEN :s = 'started' THEN NULL ELSE now() END) RETURNING id"), {
                "a": action, "s": status, "b": before, "sha": env.get("GITHUB_SHA", "local"),
                "actor": env.get("GITHUB_ACTOR", "local"), "appr": _approvers(env),
                "run": env.get("GITHUB_RUN_ID", "local")}).scalar()
        conn.execute(text(
            "UPDATE ops.migration_log SET status = :s, revision_after = :after, error_class = :e, "
            "finished_at = now() WHERE id = :id"), {"s": status, "after": after, "e": error_class, "id": log_id})
        return log_id


# --------------------------------------------------------------------------- actions
def verify(env) -> int:
    engine = _engine(env)
    try:
        with engine.connect() as conn:
            role = _role(conn)
            rev = _current_revision(conn)
            try:
                _require_schema_owner(conn)
                owner = "yes"
            except RunnerRefused:
                owner = "no"
        print(f"connected role: {role}; revision: {rev}; schema owner: {owner}")
        return 0
    finally:
        engine.dispose()


def upgrade(env) -> int:
    from alembic import command
    from alembic.config import Config

    engine = _engine(env)
    try:
        with engine.connect() as conn:
            _require_schema_owner(conn)
            before = _current_revision(conn)
        log_id = _log(engine, env, "upgrade", "started", before=before)
        try:
            cfg = Config()
            cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
        except Exception as exc:
            _log(engine, env, "upgrade", "failed", error_class=type(exc).__name__, log_id=log_id)
            raise
        with engine.connect() as conn:
            after = _current_revision(conn)
        if log_id is None:  # ops.migration_log was created by this very upgrade
            log_id = _log(engine, env, "upgrade", "started", before=before)
        _log(engine, env, "upgrade", "succeeded", after=after, log_id=log_id)
        print(f"upgrade complete: {before} -> {after}")
        return 0
    finally:
        engine.dispose()


def set_role_passwords(env) -> int:
    requested = {role: env[var] for var, role in PASSWORD_ENV.items() if env.get(var)}
    if not requested:
        raise RunnerRefused("no APEX_*_PASSWORD variables provided")
    short = sorted(r for r, p in requested.items() if len(p) < MIN_PASSWORD_LENGTH)
    if short:
        raise RunnerRefused(f"passwords for {short} are shorter than {MIN_PASSWORD_LENGTH} characters")
    engine = _engine(env)
    try:
        with engine.begin() as conn:
            for role in requested:
                row = conn.execute(text(
                    f"SELECT {', '.join(PRIVILEGED_ATTRS)} FROM pg_roles WHERE rolname = :r"), {"r": role}).first()
                if row is None:
                    raise RunnerRefused(f"role {role} does not exist (run the migrations / bootstrap first)")
                if any(row):
                    raise RunnerRefused(f"role {role} has privileged attributes; refusing to enable LOGIN")
            for role, password in requested.items():
                stmt = conn.execute(text("SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', "
                                         "CAST(:r AS text), CAST(:v AS text))"),
                                    {"r": role, "v": scram_sha256_verifier(password)}).scalar()
                conn.exec_driver_sql(stmt)  # server-quoted; no client-side bind parsing
        _log(engine, env, f"set-role-passwords:{','.join(sorted(requested))}", "succeeded")
        print(f"LOGIN enabled and password set for: {', '.join(sorted(requested))}")
        return 0
    finally:
        engine.dispose()


def bootstrap_owner(env) -> int:
    """Create apex_owner and move ownership of the application schema objects to it.

    Run once, at cutover, connected as the database's current owner (e.g. Render's
    managed default user). The database itself and the public schema keep their
    owner; tables, sequences, views and the ops schema move to apex_owner, which
    also receives CREATE on public and the runtime default privileges.
    """
    password = env.get("APEX_OWNER_PASSWORD", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise RunnerRefused(f"APEX_OWNER_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters")
    engine = _engine(env)
    try:
        with engine.begin() as conn:
            _require_schema_owner(conn)
            me = _role(conn)
            if me == OWNER_ROLE:
                raise RunnerRefused("already connected as apex_owner; bootstrap is not needed")
            existing = conn.execute(text(
                f"SELECT {', '.join(PRIVILEGED_ATTRS)} FROM pg_roles WHERE rolname = :r"), {"r": OWNER_ROLE}).first()
            verifier = scram_sha256_verifier(password)
            if existing is None:
                template = ("SELECT format('CREATE ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                            "NOREPLICATION NOBYPASSRLS PASSWORD %L', CAST(:r AS text), CAST(:v AS text))")
            elif any(existing):
                raise RunnerRefused(f"{OWNER_ROLE} exists with privileged attributes; refusing to use it")
            else:
                # Attribute keywords on ALTER (even NOSUPERUSER) need superuser; set only LOGIN + password.
                template = "SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', CAST(:r AS text), CAST(:v AS text))"
            conn.exec_driver_sql(conn.execute(text(template), {"r": OWNER_ROLE, "v": verifier}).scalar())
            conn.execute(text(f"GRANT {OWNER_ROLE} TO CURRENT_USER"))
            # A new owner needs CREATE on the containing schema before ALTER ... OWNER.
            conn.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {OWNER_ROLE}"))
            conn.execute(text(f"ALTER SCHEMA ops OWNER TO {OWNER_ROLE}"))
            objects = conn.execute(text(
                "SELECT CASE c.relkind WHEN 'S' THEN 'SEQUENCE' WHEN 'v' THEN 'VIEW' "
                "WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'TABLE' END, "
                "quote_ident(n.nspname) || '.' || quote_ident(c.relname) "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname IN ('public', 'ops') AND c.relkind IN ('r', 'p', 'v', 'm', 'S') "
                "AND pg_has_role(current_user, c.relowner, 'USAGE') "
                "AND NOT (c.relkind = 'S' AND EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid "
                "AND d.deptype IN ('a', 'i')))")).all()
            for kind, name in objects:
                conn.execute(text(f"ALTER {kind} {name} OWNER TO {OWNER_ROLE}"))
            # Trigger/helper functions (e.g. evidence-integrity guards), not those of extensions.
            functions = conn.execute(text(
                "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname IN ('public', 'ops') AND pg_has_role(current_user, p.proowner, 'USAGE') "
                "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')")).scalars().all()
            for signature in functions:
                conn.execute(text(f"ALTER FUNCTION {signature} OWNER TO {OWNER_ROLE}"))
            objects = [*objects, *functions]
            # pgvector is optional (exact array scoring otherwise). It is not a trusted
            # extension; managed platforms may let only their default user create it,
            # and this step runs as that user. Best-effort, in a savepoint.
            vector = "already enabled"
            if not conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar():
                try:
                    with conn.begin_nested():
                        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                    vector = "enabled"
                except Exception:  # noqa: BLE001 - not permitted / not available: fallback scoring
                    vector = "not available (exact array scoring will be used)"
            conn.execute(text(f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public "
                              "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO apex_app"))
            conn.execute(text(f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public "
                              "GRANT USAGE, SELECT ON SEQUENCES TO apex_app"))
        _log(engine, env, "bootstrap-owner", "succeeded")
        print(f"bootstrap complete: {len(objects)} objects now owned by {OWNER_ROLE}; pgvector: {vector}")
        return 0
    finally:
        engine.dispose()


DISPATCH = {"verify": verify, "upgrade": upgrade, "set-role-passwords": set_role_passwords,
            "bootstrap-owner": bootstrap_owner}


def main(argv=None, env=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    if len(argv) != 1 or argv[0] not in ACTIONS:
        print(f"usage: python -m migrate_runner {{{'|'.join(ACTIONS)}}}", file=sys.stderr)
        return 2
    try:
        return DISPATCH[argv[0]](env)
    except RunnerRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
