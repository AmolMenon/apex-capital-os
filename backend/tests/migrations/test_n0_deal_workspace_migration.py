"""n0a1b2c3d4e5 (deal workspace): additive upgrade; the downgrade refuses to drop deal records and history."""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration
REV, DOWN = "n0a1b2c3d4e5", "m9b0c1d2e3f4"


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


@pytest.fixture
def at_previous(engine):
    testdb.reset_public_schema(engine)
    testdb.run_alembic(engine, "upgrade", DOWN)
    return engine


def test_downgrade_runs_on_empty_tables_and_restores_the_schema(at_previous):
    before = mig.schema_fingerprint(at_previous)
    testdb.run_alembic(at_previous, "upgrade", REV)
    testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.schema_fingerprint(at_previous) == before


def test_downgrade_refuses_to_drop_deal_data(at_previous):
    testdb.run_alembic(at_previous, "upgrade", REV)
    now = datetime(2026, 12, 7, 12, 0)
    with Session(at_previous) as s:
        t = make_tenant(s, "n0")
        s.add(m.DealActivity(workspace_id=t.ws, decision_id=t.decision, kind="deal_created", summary="x", created_at=now))
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing to downgrade n0a1b2c3d4e5"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM deal_activity")).scalar() == 1
