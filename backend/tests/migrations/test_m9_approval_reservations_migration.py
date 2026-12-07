"""m9b0c1d2e3f4 (approval reservations and distinct job outcomes) against existing data.

* Existing collection jobs, including legacy 'unavailable' rows, are unchanged by the upgrade.
* The reservations table is append-only and the runtime role cannot update, delete or truncate it.
* The downgrade refuses to run while it would drop reservations or fold the new statuses into
  'unavailable'; with no such rows it restores the previous constraint exactly.
"""
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import db.models as m
from tests.support import database as testdb
from tests.support import migrations as mig
from tests.test_diligence_workflow import make_tenant

pytestmark = pytest.mark.migration

REV, DOWN = "m9b0c1d2e3f4", "l8a9b0c1d2e3"
NOW = datetime(2026, 12, 7, 12, 0)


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


def _seed_jobs(engine, statuses) -> int:
    """A live collection with one job per status, written as the previous revision would have."""
    with Session(engine) as s:
        t = make_tenant(s, "mig")
        co = m.CICompany(public_id="co-mig-1", workspace_id=t.ws, decision_id=t.decision, name="Synthetic Oat Co",
                         slug="synthetic-oat-co", created_at=NOW, updated_at=NOW)
        s.add(co)
        s.flush()
        run = m.CIDiscoveryRun(public_id="run-mig-1", workspace_id=t.ws, decision_id=t.decision, company_id=co.id,
                               brand="Synthetic Oat Co", inputs={"brand": "Synthetic Oat Co"}, mode="live",
                               status="succeeded", limits={}, spend_cap_usd=1, spend_usd=0, created_by=t.user.id,
                               created_at=NOW, updated_at=NOW)
        s.add(run)
        s.flush()
        for i, st in enumerate(statuses):
            s.add(m.CICollectionJob(public_id=f"job-mig-{i}", workspace_id=t.ws, run_id=run.id, decision_id=t.decision,
                                    phase="collection", source_kind="reddit", platform="reddit",
                                    collection_mode="live", status=st, failure_reason=f"reason {i}", created_at=NOW))
        s.commit()
        return run.id


def _jobs(engine) -> list[tuple]:
    with engine.connect() as c:
        return [tuple(r) for r in c.execute(text(
            "SELECT public_id, status, failure_reason FROM ci_collection_jobs ORDER BY public_id"))]


def test_existing_jobs_are_unchanged_by_the_upgrade(at_previous):
    legacy = ["succeeded", "partial", "failed", "unavailable", "skipped", "blocked_budget", "cancelled"]
    _seed_jobs(at_previous, legacy)
    before = _jobs(at_previous)
    testdb.run_alembic(at_previous, "upgrade", REV)
    assert _jobs(at_previous) == before                       # 'unavailable' stays 'unavailable' (unclassified)
    with at_previous.begin() as c:                            # the new statuses are now accepted
        c.execute(text("UPDATE ci_collection_jobs SET status = 'blocked_policy' WHERE public_id = 'job-mig-0'"))


def test_reservations_are_append_only_and_unique(at_previous):
    run_id = _seed_jobs(at_previous, ["succeeded"])
    testdb.run_alembic(at_previous, "upgrade", REV)
    insert = text("INSERT INTO ci_approval_reservations (approval_ref, run_id, workspace_id, brand, source_kind, "
                  "actor_id, approval, reserved_at) SELECT :ref, id, workspace_id, brand, 'reddit', 'a~b', "
                  "'{}'::jsonb, now() FROM ci_discovery_runs WHERE id = :run")
    with at_previous.begin() as c:
        c.execute(insert, {"ref": "MIG-REF-1", "run": run_id})
    with pytest.raises(DBAPIError):                           # single use: the reference is unique
        with at_previous.begin() as c:
            c.execute(insert, {"ref": "MIG-REF-1", "run": run_id})
    for stmt in ("UPDATE ci_approval_reservations SET brand = 'x'", "DELETE FROM ci_approval_reservations"):
        with pytest.raises(DBAPIError):                       # the trigger applies to every role, the owner too
            with at_previous.begin() as c:
                c.execute(text(stmt))
    with at_previous.connect() as c:
        grants = {r[0] for r in c.execute(text(
            "SELECT privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name = 'ci_approval_reservations' AND grantee = 'apex_app'"))}
    assert grants == {"SELECT", "INSERT"}


@pytest.mark.parametrize("what", ["reservation", "outcome"])
def test_the_downgrade_refuses_to_lose_reservations_or_outcomes(at_previous, what):
    run_id = _seed_jobs(at_previous, ["succeeded"])
    testdb.run_alembic(at_previous, "upgrade", REV)
    with at_previous.begin() as c:
        if what == "reservation":
            c.execute(text("INSERT INTO ci_approval_reservations (approval_ref, run_id, workspace_id, brand, "
                           "source_kind, actor_id, approval, reserved_at) SELECT 'MIG-REF-2', id, workspace_id, brand, "
                           "'reddit', 'a~b', '{}'::jsonb, now() FROM ci_discovery_runs WHERE id = :run"), {"run": run_id})
        else:
            c.execute(text("UPDATE ci_collection_jobs SET status = 'not_found'"))
    before = _jobs(at_previous)
    with pytest.raises(RuntimeError, match="Refusing to downgrade m9b0c1d2e3f4"):
        testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.current_revision(at_previous) == REV           # nothing was changed
    assert _jobs(at_previous) == before
    with at_previous.connect() as c:
        assert c.execute(text("SELECT count(*) FROM ci_approval_reservations")).scalar() == (what == "reservation")


def test_the_downgrade_runs_when_nothing_would_be_lost(at_previous):
    _seed_jobs(at_previous, ["succeeded", "unavailable"])
    schema_before = mig.schema_fingerprint(at_previous)
    before = _jobs(at_previous)
    testdb.run_alembic(at_previous, "upgrade", REV)
    testdb.run_alembic(at_previous, "downgrade", DOWN)
    assert mig.schema_fingerprint(at_previous) == schema_before and _jobs(at_previous) == before
