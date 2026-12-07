"""Document-type classification: rule results per processed version and analyst overrides

Adds doc_classifications. A row is written by the deterministic classifier each time a document version is
processed (method "rules") and by an analyst override (method "analyst"; the latest wins). Append-only by trigger.
CSV documents need no schema change (doc_versions.format is unconstrained text).

Classification: additive
Data at risk: none on upgrade (new table only). Downgrade is refused while the table holds a row.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: p2c3d4e5f6a7
Revises: o1b2c3d4e5f6
Create Date: 2026-12-07 15:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'p2c3d4e5f6a7'
down_revision: Union[str, Sequence[str], None] = 'o1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"
TYPES = ("audited_financials", "management_accounts", "financial_model", "cap_table", "pitch_deck",
         "legal_agreement", "customer_data", "bank_statement", "tax_compliance", "market_research",
         "operations", "team_hr", "other")


def _in(col, vals):
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in vals) + ")"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('doc_classifications',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('public_id', sa.String(length=36), nullable=False),
    sa.Column('workspace_id', sa.Integer(), nullable=False),
    sa.Column('decision_id', sa.Integer(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=True),
    sa.Column('doc_type', sa.String(length=40), nullable=False),
    sa.Column('method', sa.String(length=10), nullable=False),
    sa.Column('confidence', sa.String(length=10), nullable=True),
    sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint(_in("doc_type", TYPES), name='ck_doc_classifications_type'),
    sa.CheckConstraint(_in("method", ("rules", "analyst")), name='ck_doc_classifications_method'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['document_id'], ['doc_documents.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['version_id'], ['doc_versions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('public_id')
    )
    with op.batch_alter_table('doc_classifications', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_doc_classifications_decision_id'), ['decision_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_doc_classifications_document_id'), ['document_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_doc_classifications_version_id'), ['version_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_doc_classifications_workspace_id'), ['workspace_id'], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE TRIGGER doc_classifications_append_only BEFORE UPDATE OR DELETE ON doc_classifications "
                   "FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON doc_classifications FROM apex_app")


def downgrade() -> None:
    """Downgrade schema."""
    n = op.get_bind().execute(sa.text("SELECT count(*) FROM doc_classifications")).scalar()
    if n:
        raise RuntimeError(f"Refusing to downgrade p2c3d4e5f6a7: doc_classifications holds {n} row(s). "
                           "Forward-fix instead.")
    with op.batch_alter_table('doc_classifications', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_doc_classifications_workspace_id'))
        batch_op.drop_index(batch_op.f('ix_doc_classifications_version_id'))
        batch_op.drop_index(batch_op.f('ix_doc_classifications_document_id'))
        batch_op.drop_index(batch_op.f('ix_doc_classifications_decision_id'))
    op.drop_table('doc_classifications')
