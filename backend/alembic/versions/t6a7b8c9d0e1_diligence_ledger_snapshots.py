"""Diligence ledger snapshots: the normalised finance facts a diligence run uses (M2)

A diligence run now takes revenue, costs and customer counts from the deal's normalised finance facts (the same
facts the financial-analysis engine uses) instead of re-deriving them from model-extracted figures. The facts are
frozen when the run starts, like the consumer snapshot, so the run is reproducible. Adds one insert-only table.

Classification: additive
Data at risk: none on upgrade (new table). Downgrade drops the snapshots: runs started before the downgrade keep
their stage outputs (the figures were copied into them), only the frozen copy is lost.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: t6a7b8c9d0e1
Revises: s5f6a7b8c9d0
Create Date: 2026-12-08 09:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 't6a7b8c9d0e1'
down_revision: Union[str, Sequence[str], None] = 's5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "diligence_ledger_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["diligence_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index(op.f("ix_diligence_ledger_snapshots_workspace_id"), "diligence_ledger_snapshots",
                    ["workspace_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_diligence_ledger_snapshots_workspace_id"), table_name="diligence_ledger_snapshots")
    op.drop_table("diligence_ledger_snapshots")
