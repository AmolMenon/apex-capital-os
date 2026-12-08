"""Specialist review actions (M6): analyst resolutions of specialist review points, append-only

Classification: additive
Data at risk: none on upgrade (one new table). Downgrade refuses while the table holds rows.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: w9d0e1f2a3b4
Revises: v8c9d0e1f2a3
Create Date: 2026-12-08 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'w9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'v8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"


def upgrade() -> None:
    op.create_table(
        "specialist_review_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("specialist", sa.String(length=20), nullable=False),
        sa.Column("point_key", sa.String(length=200), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("action IN ('resolved', 'accepted', 'reopened')",
                           name="ck_specialist_review_actions_action"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decision_id"], ["decisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["diligence_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_specialist_review_actions_workspace_id"), "specialist_review_actions", ["workspace_id"],
                    unique=False)
    op.create_index("ix_specialist_review_actions_point", "specialist_review_actions",
                    ["run_id", "specialist", "point_key"], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE TRIGGER specialist_review_actions_append_only BEFORE UPDATE OR DELETE ON "
                   "specialist_review_actions FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON specialist_review_actions FROM apex_app")


def downgrade() -> None:
    bind = op.get_bind()
    n = bind.execute(sa.text("SELECT count(*) FROM specialist_review_actions")).scalar()
    if n:
        raise RuntimeError(f"Refusing to downgrade w9d0e1f2a3b4: specialist_review_actions={n}. Forward-fix instead.")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS specialist_review_actions_append_only ON specialist_review_actions")
    op.drop_index("ix_specialist_review_actions_point", table_name="specialist_review_actions")
    op.drop_index(op.f("ix_specialist_review_actions_workspace_id"), table_name="specialist_review_actions")
    op.drop_table("specialist_review_actions")
