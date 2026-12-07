"""r4e5f6a7b8c9 (risk register, IC review trail): additive upgrade; the downgrade refuses to drop risks or reviews."""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration
REV, DOWN = "r4e5f6a7b8c9", "q3d4e5f6a7b8"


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


def test_downgrade_refuses_to_drop_risks(at_previous):
    testdb.run_alembic(at_previous, "upgrade", REV)
    with Session(at_previous) as s:
        t = make_tenant(s, "r4")
        now = datetime(2026, 12, 7, 12, 0)
        s.add(m.DealRisk(public_id="00000000-0000-0000-0000-0000000r4r01", workspace_id=t.ws, decision_id=t.decision,
                         risk_key="analyst:1", title="Runway", category="financial", likelihood="high",
                         impact="critical", status="open", origin="analyst", evidence=[], version_no=1,
                         created_at=now, updated_at=now))
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing to downgrade r4e5f6a7b8c9"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM deal_risks")).scalar() == 1
