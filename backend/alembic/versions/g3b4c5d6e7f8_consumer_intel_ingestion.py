"""Consumer intelligence ingestion: portfolio companies, terms, subscriptions, allowlist,
batches, items, source health, politeness state and audit events (Phase 4C)

Additive: nine new tables. Tenant tables use composite (workspace_id, id) keys so a
child row cannot reference another workspace's parent (Phase 1 §B; RLS-ready).
Runtime role grants: collected items, batches and configuration are never deleted
by the application (no DELETE); health observations and audit events are
append-only (SELECT, INSERT; UPDATE/DELETE also refused by trigger).

Classification: additive
Data at risk: none (new, empty tables).
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: g3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-12-05 00:00:02.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'g3b4c5d6e7f8'
down_revision: Union[str, Sequence[str], None] = 'f2a3b4c5d6e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

APPEND_ONLY = ("ci_source_health", "ci_events")
NO_DELETE = ("ci_companies", "ci_terms", "ci_subscriptions", "ci_allowlist", "ci_batches", "ci_items",
             "ci_rate_state")
GUARD = r"""
CREATE FUNCTION public.ci_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END $$;
"""


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    J = postgresql.JSONB() if pg else sa.JSON()
    op.create_table(
        'ci_companies',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('slug', sa.String(length=80), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'slug', name='uq_ci_companies_ws_slug'),
        sa.UniqueConstraint('workspace_id', 'id', name='uq_ci_companies_ws_id'),
    )
    op.create_index('ix_ci_companies_public_id', 'ci_companies', ['public_id'], unique=True)
    op.create_index('ix_ci_companies_workspace_id', 'ci_companies', ['workspace_id'])

    op.create_table(
        'ci_terms',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('value', sa.String(length=200), nullable=False),
        sa.Column('normalized', sa.String(length=200), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('brand', 'alias', 'product', 'competitor', 'keyword', 'misspelling', "
                           "'campaign', 'hashtag', 'exclude')", name='ck_ci_terms_kind'),
        sa.ForeignKeyConstraint(['workspace_id', 'company_id'], ['ci_companies.workspace_id', 'ci_companies.id'],
                                ondelete='CASCADE', name='fk_ci_terms_company'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'kind', 'normalized', name='uq_ci_terms_company_kind_norm'),
    )
    op.create_index('ix_ci_terms_workspace_id', 'ci_terms', ['workspace_id'])
    op.create_index('ix_ci_terms_company_id', 'ci_terms', ['company_id'])

    op.create_table(
        'ci_subscriptions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('source_id', sa.String(length=60), nullable=False),
        sa.Column('label', sa.String(length=200), nullable=False),
        sa.Column('mode', sa.String(length=20), nullable=False),
        sa.Column('config', J, nullable=False),
        sa.Column('secret_ref', sa.String(length=100), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('legal_basis', sa.Text(), nullable=True),
        sa.Column('approved_by', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('interval_minutes', sa.Integer(), nullable=True),
        sa.Column('next_run_at', sa.DateTime(), nullable=True),
        sa.Column('last_run_at', sa.DateTime(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('inactive', 'pending_approval', 'approved', 'active', 'paused', 'blocked')",
                           name='ck_ci_subscriptions_status'),
        sa.CheckConstraint("mode IN ('automated', 'manual')", name='ck_ci_subscriptions_mode'),
        sa.ForeignKeyConstraint(['approved_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id', 'company_id'], ['ci_companies.workspace_id', 'ci_companies.id'],
                                ondelete='CASCADE', name='fk_ci_subscriptions_company'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'id', name='uq_ci_subscriptions_ws_id'),
    )
    op.create_index('ix_ci_subscriptions_public_id', 'ci_subscriptions', ['public_id'], unique=True)
    op.create_index('ix_ci_subscriptions_workspace_id', 'ci_subscriptions', ['workspace_id'])
    op.create_index('ix_ci_subscriptions_company_id', 'ci_subscriptions', ['company_id'])

    op.create_table(
        'ci_allowlist',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('domain', sa.String(length=255), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('terms_url', sa.String(length=500), nullable=True),
        sa.Column('terms_reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('terms_reviewer', sa.String(length=200), nullable=True),
        sa.Column('robots_reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('review_notes', sa.Text(), nullable=True),
        sa.Column('extraction', J, nullable=False),
        sa.Column('render_js', sa.Boolean(), nullable=False),
        sa.Column('crawl_delay_s', sa.Float(), nullable=False),
        sa.Column('max_pages', sa.Integer(), nullable=False),
        sa.Column('approved_by', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'approved', 'revoked')", name='ck_ci_allowlist_status'),
        sa.ForeignKeyConstraint(['approved_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'domain', name='uq_ci_allowlist_ws_domain'),
    )
    op.create_index('ix_ci_allowlist_public_id', 'ci_allowlist', ['public_id'], unique=True)
    op.create_index('ix_ci_allowlist_workspace_id', 'ci_allowlist', ['workspace_id'])

    op.create_table(
        'ci_batches',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('subscription_id', sa.Integer(), nullable=True),
        sa.Column('source_id', sa.String(length=60), nullable=False),
        sa.Column('method', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('discovered', sa.Integer(), nullable=False),
        sa.Column('collected', sa.Integer(), nullable=False),
        sa.Column('duplicates', sa.Integer(), nullable=False),
        sa.Column('unmatched', sa.Integer(), nullable=False),
        sa.Column('rejected', sa.Integer(), nullable=False),
        sa.Column('failed', sa.Integer(), nullable=False),
        sa.Column('error_codes', J, nullable=True),
        sa.Column('source_sha256', sa.String(length=64), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'partial', 'failed', 'blocked')",
                           name='ck_ci_batches_status'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['subscription_id'], ['ci_subscriptions.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id', 'company_id'], ['ci_companies.workspace_id', 'ci_companies.id'],
                                ondelete='CASCADE', name='fk_ci_batches_company'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'id', name='uq_ci_batches_ws_id'),
    )
    op.create_index('ix_ci_batches_public_id', 'ci_batches', ['public_id'], unique=True)
    op.create_index('ix_ci_batches_workspace_id', 'ci_batches', ['workspace_id'])
    op.create_index('ix_ci_batches_company_id', 'ci_batches', ['company_id'])

    op.create_table(
        'ci_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('batch_id', sa.Integer(), nullable=False),
        sa.Column('source_id', sa.String(length=60), nullable=False),
        sa.Column('platform', sa.String(length=40), nullable=False),
        sa.Column('discovered_via', sa.String(length=60), nullable=False),
        sa.Column('item_type', sa.String(length=20), nullable=False),
        sa.Column('external_id', sa.String(length=300), nullable=False),
        sa.Column('url', sa.String(length=2000), nullable=True),
        sa.Column('title', sa.String(length=500), nullable=True),
        sa.Column('text', sa.Text(), nullable=True),
        sa.Column('author_key', sa.String(length=64), nullable=True),
        sa.Column('published_at', sa.DateTime(), nullable=True),
        sa.Column('collected_at', sa.DateTime(), nullable=False),
        sa.Column('parent_external_id', sa.String(length=300), nullable=True),
        sa.Column('thread_external_id', sa.String(length=300), nullable=True),
        sa.Column('content_sha256', sa.String(length=64), nullable=False),
        sa.Column('matched_terms', J, nullable=False),
        sa.Column('relevance', sa.String(length=20), nullable=False),
        sa.Column('engagement', J, nullable=True),
        sa.Column('duplicate_of_id', sa.Integer(), nullable=True),
        sa.Column('processing_status', sa.String(length=20), nullable=False),
        sa.Column('deleted_at_source', sa.DateTime(), nullable=True),
        sa.CheckConstraint("processing_status IN ('pending', 'processed', 'failed', 'skipped')",
                           name='ck_ci_items_processing'),
        sa.ForeignKeyConstraint(['duplicate_of_id'], ['ci_items.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['workspace_id', 'company_id'], ['ci_companies.workspace_id', 'ci_companies.id'],
                                ondelete='CASCADE', name='fk_ci_items_company'),
        sa.ForeignKeyConstraint(['workspace_id', 'batch_id'], ['ci_batches.workspace_id', 'ci_batches.id'],
                                ondelete='CASCADE', name='fk_ci_items_batch'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'source_id', 'external_id', name='uq_ci_items_company_source_ext'),
        sa.UniqueConstraint('workspace_id', 'id', name='uq_ci_items_ws_id'),
    )
    op.create_index('ix_ci_items_batch_id', 'ci_items', ['batch_id'])
    op.create_index('ix_ci_items_company_published', 'ci_items', ['company_id', 'published_at'])
    op.create_index('ix_ci_items_company_hash', 'ci_items', ['company_id', 'content_sha256'])

    op.create_table(
        'ci_source_health',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('subscription_id', sa.Integer(), nullable=False),
        sa.Column('check_kind', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('detail', J, nullable=True),
        sa.Column('checked_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('healthy', 'degraded', 'broken', 'blocked_policy', 'blocked_access', "
                           "'inactive', 'unknown')", name='ck_ci_source_health_status'),
        sa.ForeignKeyConstraint(['workspace_id', 'subscription_id'],
                                ['ci_subscriptions.workspace_id', 'ci_subscriptions.id'],
                                ondelete='CASCADE', name='fk_ci_source_health_subscription'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_ci_source_health_workspace_id', 'ci_source_health', ['workspace_id'])
    op.create_index('ix_ci_source_health_subscription_id', 'ci_source_health', ['subscription_id'])

    op.create_table(
        'ci_rate_state',
        sa.Column('host', sa.String(length=255), nullable=False),
        sa.Column('tokens', sa.Float(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('consecutive_failures', sa.Integer(), nullable=False),
        sa.Column('open_until', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('host'),
    )

    op.create_table(
        'ci_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=True),
        sa.Column('actor', sa.String(length=80), nullable=False),
        sa.Column('action', sa.String(length=60), nullable=False),
        sa.Column('detail', J, nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_ci_events_workspace_id', 'ci_events', ['workspace_id'])

    if pg:
        op.execute(GUARD)
        for t in APPEND_ONLY:
            op.execute(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                       "FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
            op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM apex_app")
        for t in NO_DELETE:
            op.execute(f"REVOKE DELETE, TRUNCATE ON {t} FROM apex_app")


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        for t in APPEND_ONLY:
            op.execute(f"DROP TRIGGER {t}_append_only ON {t}")
        op.execute("DROP FUNCTION public.ci_append_only()")
    op.drop_index('ix_ci_events_workspace_id', table_name='ci_events')
    op.drop_table('ci_events')
    op.drop_table('ci_rate_state')
    op.drop_index('ix_ci_source_health_subscription_id', table_name='ci_source_health')
    op.drop_index('ix_ci_source_health_workspace_id', table_name='ci_source_health')
    op.drop_table('ci_source_health')
    op.drop_index('ix_ci_items_company_hash', table_name='ci_items')
    op.drop_index('ix_ci_items_company_published', table_name='ci_items')
    op.drop_index('ix_ci_items_batch_id', table_name='ci_items')
    op.drop_table('ci_items')
    for ix in ('ix_ci_batches_company_id', 'ix_ci_batches_workspace_id', 'ix_ci_batches_public_id'):
        op.drop_index(ix, table_name='ci_batches')
    op.drop_table('ci_batches')
    op.drop_index('ix_ci_allowlist_workspace_id', table_name='ci_allowlist')
    op.drop_index('ix_ci_allowlist_public_id', table_name='ci_allowlist')
    op.drop_table('ci_allowlist')
    for ix in ('ix_ci_subscriptions_company_id', 'ix_ci_subscriptions_workspace_id', 'ix_ci_subscriptions_public_id'):
        op.drop_index(ix, table_name='ci_subscriptions')
    op.drop_table('ci_subscriptions')
    op.drop_index('ix_ci_terms_company_id', table_name='ci_terms')
    op.drop_index('ix_ci_terms_workspace_id', table_name='ci_terms')
    op.drop_table('ci_terms')
    op.drop_index('ix_ci_companies_workspace_id', table_name='ci_companies')
    op.drop_index('ix_ci_companies_public_id', table_name='ci_companies')
    op.drop_table('ci_companies')
