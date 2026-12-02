"""Tenant budgets: workspace_budgets (limits) and workspace_usage (reservations) (Phase 2b)

Runtime role: SELECT only on workspace_budgets (limits are operator-set);
SELECT/INSERT/UPDATE on workspace_usage (no DELETE).

Classification: additive
Data at risk: none (two new, empty tables).
Forward-fix: adjust in a new migration via the approved db-migrate workflow.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-02 00:00:04.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"


def upgrade() -> None:
    op.create_table(
        'workspace_budgets',
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('monthly_token_limit', sa.BigInteger(), nullable=True),
        sa.Column('monthly_cost_limit_usd', sa.Float(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('workspace_id'),
        sa.CheckConstraint('monthly_token_limit IS NULL OR monthly_token_limit >= 0', name='ck_budget_tokens_nonneg'),
        sa.CheckConstraint('monthly_cost_limit_usd IS NULL OR monthly_cost_limit_usd >= 0', name='ck_budget_cost_nonneg'),
    )
    op.create_table(
        'workspace_usage',
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('period_start', sa.Date(), nullable=False),
        sa.Column('tokens_reserved', sa.BigInteger(), nullable=False),
        sa.Column('tokens_used', sa.BigInteger(), nullable=False),
        sa.Column('cost_reserved_usd', sa.Float(), nullable=False),
        sa.Column('cost_used_usd', sa.Float(), nullable=False),
        sa.Column('unpriced_tokens_used', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('workspace_id', 'period_start'),
        sa.CheckConstraint('tokens_reserved >= 0 AND cost_reserved_usd >= 0', name='ck_usage_reserved_nonneg'),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON workspace_budgets FROM apex_app")
        op.execute("REVOKE DELETE, TRUNCATE ON workspace_usage FROM apex_app")


def downgrade() -> None:
    op.drop_table('workspace_usage')
    op.drop_table('workspace_budgets')
