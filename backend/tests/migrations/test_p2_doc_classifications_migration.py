"""p2c3d4e5f6a7 (document classifications): additive upgrade; the downgrade refuses to drop classifications."""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration
REV, DOWN = "p2c3d4e5f6a7", "o1b2c3d4e5f6"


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


def test_downgrade_refuses_to_drop_classifications(at_previous):
    testdb.run_alembic(at_previous, "upgrade", REV)
    with Session(at_previous) as s:
        t = make_tenant(s, "p2")
        doc = m.DocDocument(public_id="00000000-0000-0000-0000-00000000p2d1", workspace_id=t.ws,
                            decision_id=t.decision, filename="x.pdf", created_at=datetime(2026, 12, 7),
                            updated_at=datetime(2026, 12, 7))
        s.add(doc)
        s.flush()
        s.add(m.DocClassification(public_id="00000000-0000-0000-0000-00000000p2c1", workspace_id=t.ws,
                                  decision_id=t.decision, document_id=doc.id, doc_type="other", method="analyst",
                                  detail={"reason": "test"}, created_at=datetime(2026, 12, 7, 12, 0)))
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing to downgrade p2c3d4e5f6a7"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM doc_classifications")).scalar() == 1
