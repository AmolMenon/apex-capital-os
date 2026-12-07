"""q3d4e5f6a7b8 (market intelligence): additive upgrade; the downgrade refuses to drop competitors or sizing models."""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration
REV, DOWN = "q3d4e5f6a7b8", "p2c3d4e5f6a7"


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


def test_downgrade_refuses_to_drop_competitors(at_previous):
    testdb.run_alembic(at_previous, "upgrade", REV)
    with Session(at_previous) as s:
        t = make_tenant(s, "q3")
        now = datetime(2026, 12, 7, 12, 0)
        s.add(m.MarketCompetitor(public_id="00000000-0000-0000-0000-00000000q3c1", workspace_id=t.ws,
                                 decision_id=t.decision, name="Peer", name_key="peer", channels=[], is_direct=True,
                                 basis="analyst_input", sources=[], active=True, version_no=1, created_at=now,
                                 updated_at=now))
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing to downgrade q3d4e5f6a7b8"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM market_competitors")).scalar() == 1
