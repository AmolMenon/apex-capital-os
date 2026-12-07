"""o1b2c3d4e5f6 (financial engine): additive upgrade; the downgrade refuses to drop stored models and calculations."""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration
REV, DOWN = "o1b2c3d4e5f6", "n0a1b2c3d4e5"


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


def test_downgrade_refuses_to_drop_financial_models(at_previous):
    testdb.run_alembic(at_previous, "upgrade", REV)
    with Session(at_previous) as s:
        t = make_tenant(s, "o1")
        s.add(m.FinModel(public_id="00000000-0000-0000-0000-0000000000o1"[:36], workspace_id=t.ws,
                         decision_id=t.decision, kind="fx", name="default", version_no=1, inputs={},
                         inputs_sha256="0" * 64, created_at=datetime(2026, 12, 7, 12, 0)))
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing to downgrade o1b2c3d4e5f6"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM fin_models")).scalar() == 1
