"""Postgres test-database harness (Phase 1, Stage 1.0a).

Two connection identities are used, mirroring the target deployment
(Phase 1 plan §A):

* **owner** (``TEST_DATABASE_URL``): owns the schema. Used only to rebuild the
  schema with Alembic, apply the runtime grants and reset data between test
  modules. Never handed to the application.
* **app** (``apex_app``): the role the application and the tests connect as.
  It has DML on application tables and nothing else: no DDL, no CREATE on any
  schema, no writes to ``alembic_version``. Running the whole suite as this role
  proves the code base does not need owner privileges (Stage 1.0a acceptance).

All data is synthetic and the database is rebuilt on every test session.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool

from core.config import normalize_database_url

BACKEND_DIR = Path(__file__).resolve().parents[2]

APP_ROLE = os.environ.get("TEST_APP_ROLE", "apex_app")
# Synthetic, local-only credential for a role that exists only in throwaway test
# databases. It is not used by any deployed environment.
APP_ROLE_PASSWORD = os.environ.get("TEST_APP_ROLE_PASSWORD", "apex_app_local_test_only")

# Tables the runtime role may read but never write.
READ_ONLY_TABLES = ("alembic_version",)


def is_postgres_url(url: str | None) -> bool:
    return bool(url) and url.startswith(("postgres://", "postgresql://", "postgresql+"))


def owner_url() -> str:
    return normalize_database_url(os.environ["TEST_DATABASE_URL"])


def app_url(base_owner_url: str) -> str:
    url = make_url(base_owner_url).set(username=APP_ROLE, password=APP_ROLE_PASSWORD)
    return url.render_as_string(hide_password=False)


def owner_engine() -> Engine:
    return create_engine(owner_url(), poolclass=NullPool)


# --------------------------------------------------------------------------- roles & grants
def runtime_grant_statements(database_name: str) -> list[str]:
    """Grants for the runtime role, as planned for Stage 1.0b (§J row 1.0b).

    Stage 1.0a applies them in the test harness only; Stage 1.0b moves them into
    a migration. Kept as a single list so the expected-grants catalog test
    (tests/migrations/test_expected_grants.py) and this harness cannot diverge.
    """
    role = APP_ROLE
    stmts = [
        f'REVOKE ALL ON SCHEMA public FROM PUBLIC',
        f'GRANT CONNECT ON DATABASE "{database_name}" TO {role}',
        f'GRANT USAGE ON SCHEMA public TO {role}',
        f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}',
        f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}',
    ]
    for table in READ_ONLY_TABLES:
        stmts.append(f'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {table} FROM {role}')
    return stmts


def ensure_app_role(conn) -> None:
    exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}).scalar()
    verb = "ALTER" if exists else "CREATE"
    # Identifier and password are quoted by format(%I / %L), not string-built.
    stmt = conn.execute(text(
        "SELECT format('%s ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOREPLICATION NOBYPASSRLS PASSWORD %L', CAST(:verb AS text), CAST(:role AS text), CAST(:pw AS text))"
    ), {"verb": verb, "role": APP_ROLE, "pw": APP_ROLE_PASSWORD}).scalar()
    conn.execute(text(stmt))


def apply_runtime_grants(conn) -> None:
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    for stmt in runtime_grant_statements(db_name):
        conn.execute(text(stmt))


# --------------------------------------------------------------------------- schema
def alembic_config():
    from alembic.config import Config

    # No ini file: env.py would otherwise call logging.fileConfig() and disable
    # loggers that tests inspect.
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


def run_alembic(engine: Engine, command_name: str, revision: str) -> None:
    from alembic import command

    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, command_name)(cfg, revision)


def reset_public_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


def rebuild_schema(engine: Engine, revision: str = "head") -> None:
    """Empty the test database and rebuild it from migrations, then grant."""
    reset_public_schema(engine)
    with engine.begin() as conn:
        ensure_app_role(conn)
    run_alembic(engine, "upgrade", revision)
    with engine.begin() as conn:
        apply_runtime_grants(conn)
    _snapshot_reference_data(engine)


# Rows written by migrations themselves (reference data such as the
# `venture_capital` domain pack). Captured right after the rebuild and restored
# after every truncation, so each module sees exactly a freshly migrated database.
_REFERENCE_ROWS: dict[str, list[dict]] = {}


def _snapshot_reference_data(engine: Engine) -> None:
    _REFERENCE_ROWS.clear()
    with engine.connect() as conn:
        for table in application_tables(conn):
            rows = conn.execute(text(f'SELECT * FROM "{table}"')).mappings().all()
            if rows:
                _REFERENCE_ROWS[table] = [dict(r) for r in rows]


def _restore_reference_data(conn) -> None:
    from sqlalchemy import MetaData, Table

    md = MetaData()
    for table, rows in _REFERENCE_ROWS.items():
        conn.execute(Table(table, md, autoload_with=conn).insert(), rows)
        # TRUNCATE ... RESTART IDENTITY reset the sequences; move any serial
        # column's sequence past the restored rows, as in a freshly migrated DB.
        for (col,) in conn.execute(text(
            "SELECT a.attname FROM pg_attribute a "
            "WHERE a.attrelid = CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped "
            "AND pg_get_serial_sequence(:t, a.attname) IS NOT NULL"
        ), {"t": f'public."{table}"'}):
            conn.execute(text(
                f'SELECT setval(pg_get_serial_sequence(:t, :c), (SELECT max("{col}") FROM "{table}"))'
            ), {"t": f'public."{table}"', "c": col})


def application_tables(conn) -> list[str]:
    rows = conn.execute(text(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    )).scalars().all()
    return [t for t in rows if t not in READ_ONLY_TABLES]


def truncate_all(engine: Engine) -> None:
    """Reset to a freshly migrated database (owner role): empty every application
    table, then restore the reference rows the migrations themselves wrote."""
    with engine.begin() as conn:
        tables: Iterable[str] = application_tables(conn)
        if tables:
            joined = ", ".join(f'"{t}"' for t in tables)
            conn.execute(text(f"TRUNCATE {joined} RESTART IDENTITY CASCADE"))
        _restore_reference_data(conn)


# --------------------------------------------------------------------------- CLI (CI provisioning)
def _cli(argv: list[str]) -> int:
    """Provision a throwaway database for CI end-to-end jobs.

    ``python -m tests.support.database provision`` rebuilds the database named by
    TEST_DATABASE_URL (owner credentials; its name must contain "test") from
    migrations, creates the runtime role with its grants, and prints the runtime
    role's URL for the API to use. Synthetic CI databases only.
    """
    if argv[1:] != ["provision"]:
        print("usage: python -m tests.support.database provision", file=sys.stderr)
        return 2
    url = os.environ.get("TEST_DATABASE_URL", "")
    name = make_url(url).database if is_postgres_url(url) else ""
    if not name or "test" not in name:
        print("TEST_DATABASE_URL must be a Postgres URL whose database name contains 'test'", file=sys.stderr)
        return 2
    engine = owner_engine()
    rebuild_schema(engine)
    engine.dispose()
    print(app_url(owner_url()))
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
