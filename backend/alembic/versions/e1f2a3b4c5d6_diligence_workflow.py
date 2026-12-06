"""Diligence workflow: diligence_runs and diligence_stage_results (Phase 4)

Additive: two new tables. Stage results are the audit record of the analysis:
the runtime role may insert and read them but never update or delete them
(grant + trigger). Runs are never deleted by the application.

Classification: additive
Data at risk: none (two new, empty tables).
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-03 00:00:01.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'e1f2a3b4c5d6'
down_revision: Union[str, Sequence[str], None] = 'd0e1f2a3b4c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

GUARD = r"""
CREATE FUNCTION public.diligence_stage_results_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'diligence stage results are immutable' USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER diligence_stage_results_immutable BEFORE UPDATE ON public.diligence_stage_results
    FOR EACH ROW EXECUTE FUNCTION public.diligence_stage_results_immutable();
"""


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    op.create_table(
        'diligence_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('decision_id', sa.Integer(), nullable=False),
        sa.Column('playbook_id', sa.String(length=40), nullable=False),
        sa.Column('playbook_version', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('current_stage', sa.String(length=40), nullable=True),
        sa.Column('job_id', sa.Integer(), nullable=True),
        sa.Column('company_name', sa.String(length=200), nullable=True),
        sa.Column('recommendation', sa.String(length=40), nullable=True),
        sa.Column('error_code', sa.String(length=60), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
                           name='ck_diligence_runs_status'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['agent_jobs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_diligence_runs_public_id', 'diligence_runs', ['public_id'], unique=True)
    op.create_index('ix_diligence_runs_scope', 'diligence_runs', ['workspace_id', 'decision_id'])
    op.create_table(
        'diligence_stage_results',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('stage', sa.String(length=40), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('output', postgresql.JSONB() if pg else sa.JSON(), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['diligence_runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_id', 'stage', name='uq_diligence_stage_results_run_stage'),
    )
    op.create_index('ix_diligence_stage_results_run_id', 'diligence_stage_results', ['run_id'])
    if pg:
        op.execute(GUARD)
        op.execute("REVOKE DELETE, TRUNCATE ON diligence_runs FROM apex_app")
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON diligence_stage_results FROM apex_app")


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        op.execute("DROP TRIGGER diligence_stage_results_immutable ON diligence_stage_results")
        op.execute("DROP FUNCTION public.diligence_stage_results_immutable()")
    op.drop_index('ix_diligence_stage_results_run_id', table_name='diligence_stage_results')
    op.drop_table('diligence_stage_results')
    op.drop_index('ix_diligence_runs_scope', table_name='diligence_runs')
    op.drop_index('ix_diligence_runs_public_id', table_name='diligence_runs')
    op.drop_table('diligence_runs')
