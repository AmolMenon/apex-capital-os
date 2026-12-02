"""Alembic migration harness (Phase 1 plan, Stage 1.0a).

Runs in a separate scratch database as the schema owner. Covers:

* empty database -> head, single linear head, no model/migration drift;
* a P0-shaped snapshot upgraded to head with its data unchanged, then a *test*
  downgrade back to the P0 head restoring schema and data exactly;
* a "post-upgrade with new writes" fixture, documenting what a downgrade would
  destroy (the reason production uses forward-fix, plan §C);
* every Phase 1 migration round-trips (up -> down -> up) to an identical schema.

Test downgrades prove the code is reversible; they are not a production
rollback procedure (plan §C).

Known limitation: the legacy chain cannot be downgraded below revision
7adc77359479 on PostgreSQL (its downgrade drops an unnamed foreign key). Phase 1
never downgrades below the P0 head, so that is recorded, not fixed here.
"""
import pytest
from sqlalchemy import text

from tests.support import database as testdb
from tests.support import migrations as mig

pytestmark = pytest.mark.migration


@pytest.fixture(scope="module")
def engine():
    eng = mig.scratch_engine()
    yield eng
    eng.dispose()


@pytest.fixture
def empty(engine):
    testdb.reset_public_schema(engine)
    return engine


def _head():
    return mig.script_directory().get_current_head()


def test_single_linear_head():
    script = mig.script_directory()
    assert len(script.get_heads()) == 1, script.get_heads()
    for rev in script.walk_revisions():
        assert not rev.is_merge_point, f"unexpected merge revision {rev.revision}"


def test_empty_database_upgrades_to_head_without_drift(empty):
    testdb.run_alembic(empty, "upgrade", "head")
    assert mig.current_revision(empty) == _head()
    drift = mig.model_drift(empty)
    assert drift == [], f"models and migrations disagree: {drift}"


def test_p0_snapshot_upgrade_preserves_data_and_test_downgrade_restores_it(empty):
    testdb.run_alembic(empty, "upgrade", mig.P0_HEAD)
    mig.seed_p0_snapshot(empty)
    p0_tables = sorted(mig.table_names(empty) - {"alembic_version"})
    schema_before = mig.schema_fingerprint(empty)
    data_before = mig.data_fingerprint(empty, p0_tables)

    testdb.run_alembic(empty, "upgrade", "head")
    assert mig.current_revision(empty) == _head()
    # Phase 1 migrations so far are additive: no pre-existing row may change.
    # (The seeded domain pack already existed, so the idempotent insert is a no-op.)
    assert mig.data_fingerprint(empty, p0_tables) == data_before
    with empty.connect() as conn:
        name = conn.execute(text("SELECT name FROM domain_packs WHERE id = 'venture_capital'")).scalar()
    assert name == "Venture Capital (seed script)"

    testdb.run_alembic(empty, "downgrade", mig.P0_HEAD)
    assert mig.current_revision(empty) == mig.P0_HEAD
    assert mig.schema_fingerprint(empty) == schema_before
    assert mig.data_fingerprint(empty, p0_tables) == data_before


def test_new_writes_then_test_downgrade_documents_data_loss(empty):
    """After go-live writes, a downgrade is destructive -> production uses forward-fix."""
    testdb.run_alembic(empty, "upgrade", "head")
    with empty.begin() as conn:
        conn.execute(text(
            "INSERT INTO decision_subjects (id, name) VALUES (1, 'Synthetic Co')"))
        conn.execute(text(
            "INSERT INTO decisions (id, subject_id, domain_pack_id, title) "
            "VALUES (1, 1, 'venture_capital', 'Synthetic deal')"))
        conn.execute(text(
            "INSERT INTO investor_meetings (id, decision_id, investor_name) VALUES (1, 1, 'Synthetic LP')"))
        conn.execute(text(
            "INSERT INTO investor_questions (id, meeting_id, decision_id, question_text) "
            "VALUES (1, 1, 1, 'Synthetic question?')"))

    testdb.run_alembic(empty, "downgrade", mig.P0_HEAD)
    tables = mig.table_names(empty)
    # The drift tables, and anything written to them, are gone.
    assert "investor_meetings" not in tables and "investor_questions" not in tables
    with empty.connect() as conn:
        # The domain pack is still referenced by a decision, so it is kept.
        assert conn.execute(text("SELECT count(*) FROM domain_packs WHERE id = 'venture_capital'")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM decisions")).scalar() == 1

    # Without referencing decisions the seed row is removed on downgrade.
    testdb.run_alembic(empty, "upgrade", "head")
    with empty.begin() as conn:
        conn.execute(text("DELETE FROM decisions"))
    testdb.run_alembic(empty, "downgrade", mig.P0_HEAD)
    with empty.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM domain_packs")).scalar() == 0


@pytest.mark.parametrize("revision", mig.revisions_after(mig.P0_HEAD))
def test_phase1_migration_round_trips(empty, revision):
    script = mig.script_directory()
    down_rev = script.get_revision(revision).down_revision
    testdb.run_alembic(empty, "upgrade", down_rev)
    before = mig.schema_fingerprint(empty)
    testdb.run_alembic(empty, "upgrade", revision)
    after = mig.schema_fingerprint(empty)
    testdb.run_alembic(empty, "downgrade", down_rev)
    assert mig.schema_fingerprint(empty) == before, f"downgrade of {revision} is not exact"
    testdb.run_alembic(empty, "upgrade", revision)
    assert mig.schema_fingerprint(empty) == after, f"re-upgrade of {revision} differs"
