"""Agent runtime: agent_jobs, agent_job_events, llm_calls (Phase 2)

Durable, tenant-scoped (workspace) agent jobs; an append-only job event log
(audit trail); and an append-only LLM call ledger (tokens, cost, latency; no
content). The runtime role gets full DML on agent_jobs (via the default
privileges from e3f4a5b6c7d8) and SELECT/INSERT only on the two logs.

Classification: additive
Data at risk: none (three new, empty tables).
Forward-fix: correct the tables in a new migration via the approved db-migrate
workflow. The test downgrade drops the tables (and any job history in them).

Revision ID: a7b8c9d0e1f2
Revises: e3f4a5b6c7d8
Create Date: 2026-12-02 00:00:03.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'e3f4a5b6c7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

APPEND_ONLY = ("agent_job_events", "llm_calls")


def upgrade() -> None:
    op.create_table(
        'agent_jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('decision_id', sa.Integer(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('agent_name', sa.String(length=100), nullable=False),
        sa.Column('agent_version', sa.String(length=40), nullable=False),
        sa.Column('input_json', sa.Text(), nullable=False),
        sa.Column('input_hash', sa.String(length=64), nullable=False),
        sa.Column('idempotency_key', sa.String(length=200), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('max_attempts', sa.Integer(), nullable=False),
        sa.Column('run_after', sa.DateTime(), nullable=False),
        sa.Column('lease_owner', sa.String(length=100), nullable=True),
        sa.Column('lease_expires_at', sa.DateTime(), nullable=True),
        sa.Column('cancel_requested_at', sa.DateTime(), nullable=True),
        sa.Column('result_json', sa.Text(), nullable=True),
        sa.Column('error_code', sa.String(length=60), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=False),
        sa.Column('output_tokens', sa.Integer(), nullable=False),
        sa.Column('cost_usd', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'idempotency_key', name='uq_agent_jobs_workspace_idempotency'),
    )
    op.create_index('ix_agent_jobs_claim', 'agent_jobs', ['status', 'run_after'], unique=False)
    op.create_index('ix_agent_jobs_decision_id', 'agent_jobs', ['decision_id'], unique=False)
    op.create_index('ix_agent_jobs_public_id', 'agent_jobs', ['public_id'], unique=True)
    op.create_index('ix_agent_jobs_status', 'agent_jobs', ['status'], unique=False)
    op.create_index('ix_agent_jobs_workspace_id', 'agent_jobs', ['workspace_id'], unique=False)

    op.create_table(
        'agent_job_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(length=60), nullable=False),
        sa.Column('actor', sa.String(length=120), nullable=True),
        sa.Column('detail_json', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['agent_jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_job_events_job_id', 'agent_job_events', ['job_id'], unique=False)
    op.create_index('ix_agent_job_events_workspace_id', 'agent_job_events', ['workspace_id'], unique=False)

    op.create_table(
        'llm_calls',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=True),
        sa.Column('provider', sa.String(length=40), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=False),
        sa.Column('purpose', sa.String(length=40), nullable=False),
        sa.Column('attempt', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=60), nullable=False),
        sa.Column('input_tokens', sa.Integer(), nullable=False),
        sa.Column('output_tokens', sa.Integer(), nullable=False),
        sa.Column('cost_usd', sa.Float(), nullable=True),
        sa.Column('latency_ms', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['agent_jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_llm_calls_job_id', 'llm_calls', ['job_id'], unique=False)
    op.create_index('ix_llm_calls_workspace_id', 'llm_calls', ['workspace_id'], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        for table in APPEND_ONLY:
            op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM apex_app")


def downgrade() -> None:
    op.drop_index('ix_llm_calls_workspace_id', table_name='llm_calls')
    op.drop_index('ix_llm_calls_job_id', table_name='llm_calls')
    op.drop_table('llm_calls')
    op.drop_index('ix_agent_job_events_workspace_id', table_name='agent_job_events')
    op.drop_index('ix_agent_job_events_job_id', table_name='agent_job_events')
    op.drop_table('agent_job_events')
    op.drop_index('ix_agent_jobs_workspace_id', table_name='agent_jobs')
    op.drop_index('ix_agent_jobs_status', table_name='agent_jobs')
    op.drop_index('ix_agent_jobs_public_id', table_name='agent_jobs')
    op.drop_index('ix_agent_jobs_decision_id', table_name='agent_jobs')
    op.drop_index('ix_agent_jobs_claim', table_name='agent_jobs')
    op.drop_table('agent_jobs')
