"""v8c9d0e1f2a3 (governed research): four additive tables; reviews and exclusions are append-only; downgrade restores
the schema and is refused while any research data or exclusion exists."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration
REV, DOWN = "v8c9d0e1f2a3", "u7b8c9d0e1f2"
TABLES = {"research_runs", "research_sources", "research_source_reviews", "doc_exclusions"}


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


def _tables(engine):
    with engine.connect() as c:
        return {t for (t,) in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))}


def test_upgrade_adds_the_tables_and_downgrade_restores_the_schema(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    before = mig.schema_fingerprint(engine)
    assert not TABLES & _tables(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    assert TABLES <= _tables(engine)
    testdb.run_alembic(engine, "downgrade", DOWN)
    assert mig.schema_fingerprint(engine) == before


def test_exclusions_are_append_only_and_block_the_downgrade(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    with engine.begin() as c:
        ws = c.execute(text("INSERT INTO workspaces (name, created_at) VALUES ('w', now()) RETURNING id")).scalar()
        dec = c.execute(text("INSERT INTO decisions (title, workspace_id) VALUES ('d', :w) RETURNING id"),
                        {"w": ws}).scalar()
        doc = c.execute(text("INSERT INTO doc_documents (public_id, workspace_id, decision_id, filename, "
                             "created_at, updated_at) VALUES ('00000000-0000-0000-0000-000000000001', :w, :d, 'f.docx', "
                             "now(), now()) RETURNING id"),
                        {"w": ws, "d": dec}).scalar()
        c.execute(text("INSERT INTO doc_exclusions (workspace_id, document_id, action, reason, created_at) "
                       "VALUES (:w, :doc, 'exclude', 'synthetic', now())"), {"w": ws, "doc": doc})
    with pytest.raises(DBAPIError):
        with engine.begin() as c:
            c.execute(text("UPDATE doc_exclusions SET action = 'include'"))
    with pytest.raises(Exception, match="Refusing to downgrade v8c9d0e1f2a3"):
        testdb.run_alembic(engine, "downgrade", DOWN)
