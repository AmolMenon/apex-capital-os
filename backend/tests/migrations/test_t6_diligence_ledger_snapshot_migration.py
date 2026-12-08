"""t6a7b8c9d0e1 (diligence ledger snapshots): additive table; upgrade and downgrade restore the schema."""
import pytest
from sqlalchemy import text

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration
REV, DOWN = "t6a7b8c9d0e1", "s5f6a7b8c9d0"


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


def test_upgrade_adds_the_snapshot_table_and_downgrade_restores_the_schema(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    before = mig.schema_fingerprint(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    with engine.connect() as c:
        cols = dict(c.execute(text("SELECT column_name, is_nullable FROM information_schema.columns "
                                   "WHERE table_name = 'diligence_ledger_snapshots'")).all())
        unique = c.execute(text("SELECT count(*) FROM information_schema.table_constraints WHERE "
                                "table_name = 'diligence_ledger_snapshots' AND constraint_type = 'UNIQUE'")).scalar()
    assert cols == {"id": "NO", "run_id": "NO", "workspace_id": "NO", "snapshot": "NO", "created_at": "NO"}
    assert unique == 1          # one snapshot per run
    testdb.run_alembic(engine, "downgrade", DOWN)
    assert mig.schema_fingerprint(engine) == before
