"""Diligence run audit trail: diligence_run_events (Phase 4B)

Additive: one new insert-only table (runtime role: SELECT, INSERT; UPDATE and
DELETE refused by grant and by trigger).

Classification: additive
Data at risk: none (new, empty table).
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-05 00:00:01.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'f2a3b4c5d6e7'
down_revision: Union[str, Sequence[str], None] = 'e1f2a3b4c5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

GUARD = r"""
CREATE FUNCTION public.diligence_run_events_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'diligence run events are append-only' USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER diligence_run_events_immutable BEFORE UPDATE OR DELETE ON public.diligence_run_events
    FOR EACH ROW EXECUTE FUNCTION public.diligence_run_events_immutable();
"""


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    op.create_table(
        'diligence_run_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('actor', sa.String(length=80), nullable=False),
        sa.Column('action', sa.String(length=40), nullable=False),
        sa.Column('detail', postgresql.JSONB() if pg else sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['diligence_runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_diligence_run_events_run_id', 'diligence_run_events', ['run_id'])
    if pg:
        op.execute(GUARD)
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON diligence_run_events FROM apex_app")


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        op.execute("DROP TRIGGER diligence_run_events_immutable ON diligence_run_events")
        op.execute("DROP FUNCTION public.diligence_run_events_immutable()")
    op.drop_index('ix_diligence_run_events_run_id', table_name='diligence_run_events')
    op.drop_table('diligence_run_events')
