"""w9d0e1f2a3b4 (specialist review actions): one additive, append-only table; downgrade restores the schema."""
import pytest
from sqlalchemy import text

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration
REV, DOWN = "w9d0e1f2a3b4", "v8c9d0e1f2a3"


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


def test_upgrade_adds_the_table_and_downgrade_restores_the_schema(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    before = mig.schema_fingerprint(engine)
    testdb.run_alembic(engine, "upgrade", REV)
    with engine.connect() as c:
        assert c.execute(text("SELECT to_regclass('public.specialist_review_actions')")).scalar()
        assert c.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = "
                              "'specialist_review_actions_append_only'")).scalar() == 1
    testdb.run_alembic(engine, "downgrade", DOWN)
    assert mig.schema_fingerprint(engine) == before
