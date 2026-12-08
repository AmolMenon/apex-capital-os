"""u7b8c9d0e1f2 (evidence assumption class): the class CHECK is widened; downgrade restores the schema and is refused
while assumption statements exist."""
import pytest
from sqlalchemy import text

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration
REV, DOWN = "u7b8c9d0e1f2", "t6a7b8c9d0e1"


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


def _check(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                              "WHERE conname = 'ck_ev_statement_versions_class'")).scalar()


def test_upgrade_widens_the_class_check_and_downgrade_restores_the_schema(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    before = mig.schema_fingerprint(engine)
    assert "assumption" not in _check(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    assert "assumption" in _check(engine) and "unavailable" in _check(engine)
    testdb.run_alembic(engine, "downgrade", DOWN)
    assert mig.schema_fingerprint(engine) == before
