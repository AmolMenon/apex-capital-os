"""Expected-grants catalog tests (Phase 1 plan §J, Stage 1.0a).

The application and the test suite connect as the runtime role (``apex_app``).
These tests read the Postgres catalog and assert that role holds exactly the
privileges in tests/support/expected_grants.py: DML on application tables, no
DDL, no ownership, no CREATE on any schema, no special attributes. They also
exercise the denials directly.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from tests.support import database as testdb
from tests.support import expected_grants as spec

ROLE = testdb.APP_ROLE


def _rows(engine, sql, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).all()


def test_runtime_role_has_no_special_attributes(owner_engine):
    cols = ", ".join(spec.FORBIDDEN_ROLE_ATTRIBUTES)
    (row,) = _rows(owner_engine, f"SELECT {cols} FROM pg_roles WHERE rolname = :r", r=ROLE)
    assert dict(zip(spec.FORBIDDEN_ROLE_ATTRIBUTES, row)) == {a: False for a in spec.FORBIDDEN_ROLE_ATTRIBUTES}


def test_runtime_role_owns_nothing(owner_engine):
    owned = _rows(owner_engine,
        "SELECT c.relname FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname = :r", r=ROLE)
    owned += _rows(owner_engine,
        "SELECT n.nspname FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner WHERE r.rolname = :r", r=ROLE)
    owned += _rows(owner_engine,
        "SELECT p.proname FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner WHERE r.rolname = :r", r=ROLE)
    assert owned == []


def test_runtime_role_cannot_create_in_any_schema(owner_engine):
    rows = _rows(owner_engine,
        "SELECT nspname, has_schema_privilege(:r, oid, 'CREATE') FROM pg_namespace "
        "WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'", r=ROLE)
    assert rows and all(not can_create for _, can_create in rows), rows
    (usage,) = _rows(owner_engine, "SELECT has_schema_privilege(:r, 'public', 'USAGE')", r=ROLE)[0]
    assert usage is True


def test_table_privileges_match_specification(owner_engine):
    tables = [t for (t,) in _rows(owner_engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    granted = {}
    for table, priv in _rows(owner_engine,
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = :r AND table_schema = 'public'", r=ROLE):
        granted.setdefault(table, set()).add(priv)
    mismatches = {}
    for t in tables:
        expected = spec.TABLE_PRIVILEGES.get(t, spec.DEFAULT_TABLE_PRIVILEGES)
        actual = frozenset(granted.get(t, set()))
        if actual != expected or actual & spec.FORBIDDEN_TABLE_PRIVILEGES:
            mismatches[t] = {"expected": sorted(expected), "actual": sorted(actual)}
    assert mismatches == {}, mismatches
    assert len(tables) > 40  # sanity: the whole migrated schema was checked


def test_sequence_privileges_match_specification(owner_engine):
    seqs = [s for (s,) in _rows(owner_engine, "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'")]
    assert seqs
    for s in seqs:
        actual = {p for p in spec.SEQUENCE_PRIVILEGES | {"UPDATE"}
                  if _rows(owner_engine, "SELECT has_sequence_privilege(:r, :s, :p)",
                           r=ROLE, s=f"public.{s}", p=p)[0][0]}
        assert actual == set(spec.SEQUENCE_PRIVILEGES), (s, actual)


def test_spec_names_only_existing_tables(owner_engine):
    tables = {t for (t,) in _rows(owner_engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert set(spec.TABLE_PRIVILEGES) <= tables


def test_application_engine_connects_as_runtime_role(pg_session):
    assert pg_session.execute(text("SELECT current_user")).scalar() == ROLE


@pytest.mark.parametrize("statement", [
    "CREATE TABLE stage_1_0a_probe (id int)",
    "ALTER TABLE users ADD COLUMN stage_1_0a_probe int",
    "DROP TABLE investor_questions",
    "CREATE INDEX stage_1_0a_probe ON users (email)",
    "TRUNCATE users",
    "INSERT INTO alembic_version (version_num) VALUES ('stage_1_0a_probe')",
    "UPDATE alembic_version SET version_num = 'stage_1_0a_probe'",
    "CREATE SCHEMA stage_1_0a_probe",
    "CREATE ROLE stage_1_0a_probe",
])
def test_runtime_role_is_denied(statement):
    # A raw connection as apex_app, bypassing the application's own DDL hook, so
    # this tests the database's enforcement.
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    eng = create_engine(testdb.app_url(testdb.owner_url()), poolclass=NullPool)
    try:
        with eng.connect() as conn:
            with pytest.raises(ProgrammingError) as err:
                conn.execute(text(statement))
            conn.rollback()
        assert "permission denied" in str(err.value).lower() or "must be owner" in str(err.value).lower()
    finally:
        eng.dispose()
