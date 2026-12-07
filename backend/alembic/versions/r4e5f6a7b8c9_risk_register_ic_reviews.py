"""Risk register and IC report review trail

Adds deal_risks (per-deal risk register: analyst risks and risks adopted from deterministic rules; edited with
optimistic locking and recorded in deal_activity; closed with a reason, never deleted) and ic_report_reviews
(append-only review trail of an IC report version: submission, review outcome, and the recorded investment decision
with rationale, conditions and any override of the rules-based recommendation).

Classification: additive
Data at risk: none on upgrade (two new tables). Downgrade is refused while either table has rows.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: r4e5f6a7b8c9
Revises: q3d4e5f6a7b8
Create Date: 2026-12-07 17:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'r4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'q3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"
RISK_CATEGORIES = ("financial", "unit_economics", "market", "competition", "consumer", "product", "team",
                   "governance", "legal_regulatory", "operations", "valuation", "other")
RISK_LEVELS = ("low", "medium", "high")
RISK_IMPACTS = ("low", "medium", "high", "critical")
RISK_STATUS = ("open", "mitigating", "accepted", "closed")
RISK_ORIGINS = ("analyst", "diligence", "engine_rule", "consumer_rule")
IC_REVIEW_ACTIONS = ("submitted", "changes_requested", "approved", "rejected", "decision_recorded", "comment")
IC_DECISIONS = ("invest", "invest_with_conditions", "further_diligence", "pass")


def _in(col, vals):
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in vals) + ")"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('deal_risks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('public_id', sa.String(length=36), nullable=False),
    sa.Column('workspace_id', sa.Integer(), nullable=False),
    sa.Column('decision_id', sa.Integer(), nullable=False),
    sa.Column('risk_key', sa.String(length=120), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('category', sa.String(length=30), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('likelihood', sa.String(length=10), nullable=False),
    sa.Column('impact', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=15), nullable=False),
    sa.Column('mitigation', sa.Text(), nullable=True),
    sa.Column('owner_user_id', sa.Integer(), nullable=True),
    sa.Column('origin', sa.String(length=20), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status_reason', sa.Text(), nullable=True),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint(_in("category", RISK_CATEGORIES), name='ck_deal_risks_category'),
    sa.CheckConstraint(_in("likelihood", RISK_LEVELS), name='ck_deal_risks_likelihood'),
    sa.CheckConstraint(_in("impact", RISK_IMPACTS), name='ck_deal_risks_impact'),
    sa.CheckConstraint(_in("status", RISK_STATUS), name='ck_deal_risks_status'),
    sa.CheckConstraint(_in("origin", RISK_ORIGINS), name='ck_deal_risks_origin'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('decision_id', 'risk_key', name='uq_deal_risks_key'),
    sa.UniqueConstraint('public_id')
    )
    with op.batch_alter_table('deal_risks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_deal_risks_decision_id'), ['decision_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_deal_risks_workspace_id'), ['workspace_id'], unique=False)
    op.create_table('ic_report_reviews',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('public_id', sa.String(length=36), nullable=False),
    sa.Column('workspace_id', sa.Integer(), nullable=False),
    sa.Column('decision_id', sa.Integer(), nullable=False),
    sa.Column('report_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('decision', sa.String(length=30), nullable=True),
    sa.Column('rationale', sa.Text(), nullable=True),
    sa.Column('conditions', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('overrides_recommendation', sa.Boolean(), nullable=False),
    sa.Column('actor_id', sa.Integer(), nullable=True),
    sa.Column('actor_role', sa.String(length=30), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint(_in("action", IC_REVIEW_ACTIONS), name='ck_ic_report_reviews_action'),
    sa.CheckConstraint("decision IS NULL OR " + _in("decision", IC_DECISIONS), name='ck_ic_report_reviews_decision'),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['report_id'], ['ic_reports.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('public_id')
    )
    with op.batch_alter_table('ic_report_reviews', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ic_report_reviews_decision_id'), ['decision_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ic_report_reviews_report_id'), ['report_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ic_report_reviews_workspace_id'), ['workspace_id'], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE DELETE, TRUNCATE ON deal_risks FROM apex_app")
        op.execute("CREATE TRIGGER ic_report_reviews_append_only BEFORE UPDATE OR DELETE ON ic_report_reviews "
                   "FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON ic_report_reviews FROM apex_app")


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    risks = bind.execute(sa.text("SELECT count(*) FROM deal_risks")).scalar()
    reviews = bind.execute(sa.text("SELECT count(*) FROM ic_report_reviews")).scalar()
    if risks or reviews:
        raise RuntimeError(f"Refusing to downgrade r4e5f6a7b8c9: deal_risks={risks}, ic_report_reviews={reviews}. "
                           "Forward-fix instead.")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS ic_report_reviews_append_only ON ic_report_reviews")
    with op.batch_alter_table('ic_report_reviews', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ic_report_reviews_workspace_id'))
        batch_op.drop_index(batch_op.f('ix_ic_report_reviews_report_id'))
        batch_op.drop_index(batch_op.f('ix_ic_report_reviews_decision_id'))
    op.drop_table('ic_report_reviews')
    with op.batch_alter_table('deal_risks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_deal_risks_workspace_id'))
        batch_op.drop_index(batch_op.f('ix_deal_risks_decision_id'))
    op.drop_table('deal_risks')
