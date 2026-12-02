"""Helpers for the Alembic migration harness (tests/migrations).

Migration tests run in their own scratch database (``<test db>_migrations``) so
upgrading and downgrading never disturbs the schema the rest of the suite uses.
"""
from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool

from tests.support import database as testdb

# Head of the migration chain when Phase 0 merged (main @ e19d756). Everything
# after it is Phase 1 and must carry a classification (test_migration_classification).
P0_HEAD = "b4b2d545a4e0"


def scratch_url() -> str:
    url = make_url(testdb.owner_url())
    return url.set(database=f"{url.database}_migrations").render_as_string(hide_password=False)


def scratch_engine() -> Engine:
    url = scratch_url()
    name = make_url(url).database
    admin = create_engine(testdb.owner_url(), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return create_engine(url, poolclass=NullPool)


def script_directory():
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(testdb.alembic_config())


def revisions_after(base: str) -> list[str]:
    """Revision ids after ``base`` up to head, oldest first."""
    script = script_directory()
    out = []
    for rev in script.walk_revisions():
        if rev.revision == base:
            break
        out.append(rev.revision)
    return list(reversed(out))


def current_revision(engine: Engine):
    from alembic.runtime.migration import MigrationContext

    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def model_drift(engine: Engine) -> list:
    """Differences between the migrated schema and db.models (``alembic check``)."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from db.database import Base
    import db.models  # noqa: F401  (register every model)

    with engine.connect() as conn:
        mc = MigrationContext.configure(conn, opts={"compare_type": True})
        return compare_metadata(mc, Base.metadata)


def schema_fingerprint(engine: Engine) -> dict:
    """Tables, columns, constraints and indexes of the public schema."""
    with engine.connect() as conn:
        columns = conn.execute(text(
            "SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '') "
            "FROM information_schema.columns WHERE table_schema = 'public' "
            "ORDER BY table_name, column_name"
        )).all()
        constraints = conn.execute(text(
            "SELECT c.conrelid::regclass::text, c.contype, pg_get_constraintdef(c.oid) "
            "FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
            "WHERE n.nspname = 'public' ORDER BY 1, 2, 3"
        )).all()
        indexes = conn.execute(text(
            "SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2"
        )).all()
    return {
        "columns": [tuple(r) for r in columns],
        "constraints": [tuple(r) for r in constraints],
        "indexes": [tuple(r) for r in indexes],
    }


def data_fingerprint(engine: Engine, tables: list[str] | None = None) -> dict:
    """Row count and content hash per table (order-independent)."""
    out = {}
    with engine.connect() as conn:
        names = tables if tables is not None else testdb.application_tables(conn)
        for t in names:
            count, digest = conn.execute(text(
                f'SELECT count(*), coalesce(md5(string_agg(x::text, \'|\' ORDER BY x::text)), \'\') FROM "{t}" x'
            )).one()
            out[t] = (count, digest)
    return out


def table_names(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        )).scalars())


# --------------------------------------------------------------------------- P0 snapshot
# Representative, synthetic data shaped like a database that ran the Phase 0
# application: multiple workspaces, a subject shared across workspaces, a legacy
# decision without a workspace, documents/chunks/claims, a revised IC decision,
# domain events, and the domain pack the dev seed script used to create.
P0_SNAPSHOT_SQL = [
    "INSERT INTO domain_packs (id, name, description, config_json, created_at) VALUES "
    "('venture_capital', 'Venture Capital (seed script)', 'Pre-existing row from db/seed_demo_data.py', '{}', '2026-11-01 09:00:00')",
    "INSERT INTO users (id, email, name, hashed_password, role, is_active, created_at, updated_at) VALUES "
    "(101, 'analyst.one@example.test', 'Analyst One', 'x', 'Analyst', true, '2026-11-01 09:00:00', '2026-11-01 09:00:00'), "
    "(102, 'partner.two@example.test', 'Partner Two', 'x', 'Partner', true, '2026-11-01 09:00:00', '2026-11-01 09:00:00'), "
    "(103, 'founder.three@example.test', 'Founder Three', 'x', 'Founder', false, '2026-11-01 09:00:00', '2026-11-01 09:00:00')",
    "INSERT INTO workspaces (id, name, created_at) VALUES "
    "(201, 'Fund Alpha (synthetic)', '2026-11-01 09:00:00'), (202, 'Fund Beta (synthetic)', '2026-11-01 09:00:00')",
    "INSERT INTO workspace_memberships (id, workspace_id, user_id, role, created_at) VALUES "
    "(301, 201, 101, 'Admin', '2026-11-01 09:00:00'), (302, 202, 102, 'Admin', '2026-11-01 09:00:00'), "
    "(303, 201, 103, 'Member', '2026-11-01 09:00:00')",
    "INSERT INTO decision_subjects (id, name, description, metadata_json, created_at, updated_at) VALUES "
    "(401, 'Shared Robotics Co', 'Subject referenced by both workspaces', '{}', '2026-11-01 09:00:00', '2026-11-01 09:00:00'), "
    "(402, 'Orphan Legacy Co', 'Subject of a decision without a workspace', NULL, '2026-11-01 09:00:00', '2026-11-01 09:00:00')",
    "INSERT INTO decisions (id, workspace_id, subject_id, domain_pack_id, title, description, status, created_at, updated_at) VALUES "
    "(501, 201, 401, 'venture_capital', 'Alpha: Seed in Shared Robotics', '', 'Framing', '2026-11-02 09:00:00', '2026-11-02 09:00:00'), "
    "(502, 202, 401, 'venture_capital', 'Beta: Series A in Shared Robotics', '', 'Diligence', '2026-11-02 09:00:00', '2026-11-02 09:00:00'), "
    "(503, NULL, 402, NULL, 'Legacy decision without workspace', '', 'Completed', '2026-11-02 09:00:00', '2026-11-02 09:00:00')",
    "INSERT INTO documents (id, decision_id, filename, file_type, content_hash, metadata_json, created_at) VALUES "
    "(601, 501, 'deck.txt', 'text/plain', 'abc123', '{}', '2026-11-03 09:00:00')",
    "INSERT INTO chunks (id, document_id, chunk_index, content, canonical_content, page_number, metadata_json) VALUES "
    "(701, 601, 0, 'ARR is 2M dollars.', 'arr is 2m dollars.', 1, '{}'), "
    "(702, 601, 1, 'NRR is 140 percent.', 'nrr is 140 percent.', 2, '{}')",
    "INSERT INTO claims (id, decision_id, statement, provenance_type, source_chunk_id, quoted_evidence_span, confidence, verification_status, created_at) VALUES "
    "(801, 501, 'ARR is 2M dollars', 'Hard Evidence', 701, 'ARR is 2M dollars', 90, 'Verified', '2026-11-03 09:00:00')",
    "INSERT INTO human_decision_records (id, decision_id, human_final_decision, human_rationale, created_at) VALUES "
    "(901, 501, 'INVEST', 'Revised after partner meeting', '2026-11-04 09:00:00')",
    "INSERT INTO domain_events (id, decision_id, event_type, entity_type, entity_id, actor, metadata_json, created_at) VALUES "
    "(1001, 501, 'HumanDecisionRevised', 'HumanDecisionRecord', 901, '101', '{\"previous\": \"PASS\"}', '2026-11-04 09:00:00')",
]


def seed_p0_snapshot(engine: Engine) -> None:
    with engine.begin() as conn:
        for stmt in P0_SNAPSHOT_SQL:
            conn.execute(text(stmt))
