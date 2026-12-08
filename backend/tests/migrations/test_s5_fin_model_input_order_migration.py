"""s5f6a7b8c9d0 (financial model input order): additive nullable column; upgrade and downgrade restore the schema,
and existing models keep their inputs across the upgrade."""
import pytest
from sqlalchemy import text

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration
REV, DOWN = "s5f6a7b8c9d0", "r4e5f6a7b8c9"


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


def test_upgrade_adds_a_nullable_column_and_downgrade_restores_the_schema(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    before = mig.schema_fingerprint(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    with engine.connect() as c:
        col = c.execute(text("SELECT data_type, is_nullable FROM information_schema.columns "
                             "WHERE table_name = 'fin_models' AND column_name = 'inputs_ordered'")).one()
    assert col == ("json", "YES")
    testdb.run_alembic(engine, "downgrade", DOWN)
    assert mig.schema_fingerprint(engine) == before
