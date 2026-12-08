"""Governed research (M5): research runs, research sources, source reviews and document exclusions

External research enters a deal through governed connectors. A research run records its connector, scope, budget,
cost and log; each collected source records its URL, publisher, retrieval time, content hash, provenance, quality,
staleness threshold and the data-room document it became. Analyst reviews of sources and analyst exclusions of
data-room documents are insert-only tables whose latest row is the current state; an excluded document is no longer
searched, scanned or cited by later diligence runs.

Classification: additive
Data at risk: none on upgrade (four new tables). Downgrade refuses while any of the four tables holds rows (it would
lose research metadata, reviews and exclusions, and make excluded documents searchable again); on empty tables it
drops them.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: v8c9d0e1f2a3
Revises: u7b8c9d0e1f2
Create Date: 2026-12-08 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'v8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'u7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "research_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("connector", sa.String(length=40), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.Column("query", JSONB, nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("max_items", sa.Integer(), nullable=False),
        sa.Column("budget_usd", sa.Numeric(10, 4), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False),
        sa.Column("counts", JSONB, nullable=False),
        sa.Column("log", JSONB, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'partial', 'failed', 'refused')",
                           name="ck_research_runs_status"),
        sa.CheckConstraint("mode IN ('offline', 'live')", name="ck_research_runs_mode"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decision_id"], ["decisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_runs_public_id"), "research_runs", ["public_id"], unique=True)
    op.create_index("ix_research_runs_scope", "research_runs", ["workspace_id", "decision_id"], unique=False)

    op.create_table(
        "research_sources",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=True),
        sa.Column("duplicate_of_id", sa.Integer(), nullable=True),
        sa.Column("connector", sa.String(length=40), nullable=False),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("canonical_url", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("publisher", sa.String(length=200), nullable=True),
        sa.Column("author", sa.String(length=200), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("provenance", sa.String(length=30), nullable=False),
        sa.Column("quality", sa.String(length=10), nullable=False),
        sa.Column("quality_basis", sa.Text(), nullable=False),
        sa.Column("stale_after_days", sa.Integer(), nullable=False),
        sa.Column("data_status", sa.String(length=20), nullable=False),
        sa.Column("licence", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attributes", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('stored', 'duplicate', 'failed')", name="ck_research_sources_status"),
        sa.CheckConstraint("quality IN ('high', 'medium', 'low')", name="ck_research_sources_quality"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decision_id"], ["decisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["doc_documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["duplicate_of_id"], ["research_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_sources_public_id"), "research_sources", ["public_id"], unique=True)
    op.create_index(op.f("ix_research_sources_run_id"), "research_sources", ["run_id"], unique=False)
    op.create_index("ix_research_sources_scope", "research_sources", ["workspace_id", "decision_id"], unique=False)
    op.create_index("ix_research_sources_dedupe", "research_sources", ["decision_id", "content_sha256"], unique=False)

    op.create_table(
        "research_source_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("action IN ('accepted', 'rejected', 'reopened')", name="ck_research_source_reviews_action"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["research_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_source_reviews_workspace_id"), "research_source_reviews", ["workspace_id"],
                    unique=False)
    op.create_index(op.f("ix_research_source_reviews_source_id"), "research_source_reviews", ["source_id"],
                    unique=False)

    op.create_table(
        "doc_exclusions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("action IN ('exclude', 'include')", name="ck_doc_exclusions_action"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["doc_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_doc_exclusions_workspace_id"), "doc_exclusions", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_doc_exclusions_document_id"), "doc_exclusions", ["document_id"], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        # runs and sources are never deleted by the application; reviews and exclusions are append-only
        op.execute("REVOKE DELETE, TRUNCATE ON research_runs FROM apex_app")
        op.execute("REVOKE DELETE, TRUNCATE ON research_sources FROM apex_app")
        for t in ("research_source_reviews", "doc_exclusions"):
            op.execute(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                       "FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
            op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM apex_app")


TABLES = ("research_runs", "research_sources", "research_source_reviews", "doc_exclusions")


def downgrade() -> None:
    """Downgrade schema. Refuses when any research data or exclusion exists (forward-fix instead)."""
    bind = op.get_bind()
    counts = {t: bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar() for t in TABLES}
    if any(counts.values()):
        raise RuntimeError(f"Refusing to downgrade v8c9d0e1f2a3: {counts}. Forward-fix instead.")
    if bind.dialect.name == "postgresql":
        for t in ("research_source_reviews", "doc_exclusions"):
            op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
    op.drop_index(op.f("ix_doc_exclusions_document_id"), table_name="doc_exclusions")
    op.drop_index(op.f("ix_doc_exclusions_workspace_id"), table_name="doc_exclusions")
    op.drop_table("doc_exclusions")
    op.drop_index(op.f("ix_research_source_reviews_source_id"), table_name="research_source_reviews")
    op.drop_index(op.f("ix_research_source_reviews_workspace_id"), table_name="research_source_reviews")
    op.drop_table("research_source_reviews")
    op.drop_index("ix_research_sources_dedupe", table_name="research_sources")
    op.drop_index("ix_research_sources_scope", table_name="research_sources")
    op.drop_index(op.f("ix_research_sources_run_id"), table_name="research_sources")
    op.drop_index(op.f("ix_research_sources_public_id"), table_name="research_sources")
    op.drop_table("research_sources")
    op.drop_index("ix_research_runs_scope", table_name="research_runs")
    op.drop_index(op.f("ix_research_runs_public_id"), table_name="research_runs")
    op.drop_table("research_runs")
