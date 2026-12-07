"""Market and competitive intelligence: competitor register and market-sizing models

Adds market_competitors (per-deal competitor register with basis and sources; edited with optimistic locking and
recorded in deal_activity; rows are deactivated, never deleted) and widens ck_fin_models_kind to admit
"market_sizing" (bottom-up TAM/SAM/SOM stored as versioned financial models).

Classification: additive
Data at risk: none on upgrade (new table; a CHECK constraint is widened). Downgrade is refused while competitors or
market-sizing models exist.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: q3d4e5f6a7b8
Revises: p2c3d4e5f6a7
Create Date: 2026-12-07 15:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'q3d4e5f6a7b8'
down_revision: Union[str, Sequence[str], None] = 'p2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"
OLD_KINDS = ("cap_table_round", "exit_returns", "scenarios", "cohorts", "inventory_ageing", "fx", "analysis_config")
NEW_KINDS = OLD_KINDS + ("market_sizing",)


def _in(col, vals):
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in vals) + ")"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('market_competitors',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('public_id', sa.String(length=36), nullable=False),
    sa.Column('workspace_id', sa.Integer(), nullable=False),
    sa.Column('decision_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('name_key', sa.String(length=200), nullable=False),
    sa.Column('website', sa.String(length=300), nullable=True),
    sa.Column('category', sa.String(length=120), nullable=True),
    sa.Column('business_model', sa.String(length=40), nullable=True),
    sa.Column('hq_country', sa.String(length=80), nullable=True),
    sa.Column('founded_year', sa.Integer(), nullable=True),
    sa.Column('stage', sa.String(length=60), nullable=True),
    sa.Column('total_funding', sa.Numeric(), nullable=True),
    sa.Column('revenue', sa.Numeric(), nullable=True),
    sa.Column('revenue_period', sa.String(length=40), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('price_tier', sa.String(length=10), nullable=True),
    sa.Column('channels', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('positioning', sa.Text(), nullable=True),
    sa.Column('strengths', sa.Text(), nullable=True),
    sa.Column('weaknesses', sa.Text(), nullable=True),
    sa.Column('is_direct', sa.Boolean(), nullable=False),
    sa.Column('basis', sa.String(length=20), nullable=False),
    sa.Column('sources', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('diligence_ref', sa.String(length=120), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint(_in("basis", ("analyst_input", "management_claim", "third_party", "public_record", "verified")),
                       name='ck_market_competitors_basis'),
    sa.CheckConstraint("price_tier IS NULL OR " + _in("price_tier", ("premium", "mid", "mass", "value")),
                       name='ck_market_competitors_price_tier'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('decision_id', 'name_key', name='uq_market_competitors_name'),
    sa.UniqueConstraint('public_id')
    )
    with op.batch_alter_table('market_competitors', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_market_competitors_decision_id'), ['decision_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_market_competitors_workspace_id'), ['workspace_id'], unique=False)
    op.drop_constraint('ck_fin_models_kind', 'fin_models', type_='check')
    op.create_check_constraint('ck_fin_models_kind', 'fin_models', _in("kind", NEW_KINDS))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE DELETE, TRUNCATE ON market_competitors FROM apex_app")


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    comps = bind.execute(sa.text("SELECT count(*) FROM market_competitors")).scalar()
    sizing = bind.execute(sa.text("SELECT count(*) FROM fin_models WHERE kind = 'market_sizing'")).scalar()
    if comps or sizing:
        raise RuntimeError(f"Refusing to downgrade q3d4e5f6a7b8: market_competitors={comps}, "
                           f"market_sizing models={sizing}. Forward-fix instead.")
    op.drop_constraint('ck_fin_models_kind', 'fin_models', type_='check')
    op.create_check_constraint('ck_fin_models_kind', 'fin_models', _in("kind", OLD_KINDS))
    with op.batch_alter_table('market_competitors', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_market_competitors_workspace_id'))
        batch_op.drop_index(batch_op.f('ix_market_competitors_decision_id'))
    op.drop_table('market_competitors')
