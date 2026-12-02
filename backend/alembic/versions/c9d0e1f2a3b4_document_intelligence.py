"""Document intelligence: doc_documents, doc_versions, doc_segments (Phase 3A)

Additive. v1 documents/chunks are untouched. On PostgreSQL this also enables the
pgvector extension (semantic retrieval) and makes doc_segments.tsv a generated
full-text column with a GIN index. The runtime role gets the default DML grants
(from e3f4a5b6c7d8) except DELETE/TRUNCATE on doc_segments and doc_versions:
extracted evidence and version history are never deleted by the application.

Classification: additive
Data at risk: none (three new, empty tables; extension creation is idempotent).
Forward-fix: correct in a new migration via the approved db-migrate workflow.
Note: pgvector is not a trusted extension. A non-superuser owner can only use it
if the platform has enabled/allow-listed it for the database; otherwise this
migration stops with a clear message (Stage 1.0b spike item).

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-02 00:00:05.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"


def _ensure_vector_extension() -> None:
    """pgvector is not a trusted extension: a non-superuser owner cannot create it.
    Managed platforms enable it for the database; if it is neither present nor
    creatable, fail with a clear instruction (the whole migration run rolls back)."""
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar():
        return
    can_create = bind.execute(sa.text(
        "SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar()
    available = bind.execute(sa.text(
        "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar()
    if not available or not can_create:
        # Try anyway: some platforms allow-list extensions for non-superusers.
        try:
            with bind.begin_nested():
                bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
            return
        except Exception:
            raise RuntimeError(
                "The pgvector extension is required (Phase 3A). It is not installed and the migration "
                "role cannot create it: enable 'vector' for this database on the platform, then re-run."
            ) from None
    bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        _ensure_vector_extension()
    json_type = postgresql.JSONB() if pg else sa.JSON()

    op.create_table(
        'doc_documents',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('decision_id', sa.Integer(), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('decision_id', 'filename', name='uq_doc_documents_decision_filename'),
    )
    op.create_index('ix_doc_documents_decision_id', 'doc_documents', ['decision_id'])
    op.create_index('ix_doc_documents_public_id', 'doc_documents', ['public_id'], unique=True)
    op.create_index('ix_doc_documents_workspace_id', 'doc_documents', ['workspace_id'])

    op.create_table(
        'doc_versions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=36), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('content_sha256', sa.String(length=64), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('format', sa.String(length=10), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('error_code', sa.String(length=60), nullable=True),
        sa.Column('parser', sa.String(length=60), nullable=True),
        sa.Column('unit_count', sa.Integer(), nullable=True),
        sa.Column('segment_count', sa.Integer(), nullable=True),
        sa.Column('details', json_type, nullable=True),
        sa.Column('embedding_model', sa.String(length=80), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('processed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id'], ['doc_documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('document_id', 'content_sha256', name='uq_doc_versions_document_content'),
        sa.UniqueConstraint('document_id', 'version_no', name='uq_doc_versions_document_version'),
    )
    op.create_index('ix_doc_versions_document_id', 'doc_versions', ['document_id'])
    op.create_index('ix_doc_versions_public_id', 'doc_versions', ['public_id'], unique=True)
    op.create_index('ix_doc_versions_workspace_id', 'doc_versions', ['workspace_id'])

    tsv = (sa.Column('tsv', postgresql.TSVECTOR(),
                     sa.Computed("to_tsvector('english'::regconfig, text)", persisted=True), nullable=True)
           if pg else sa.Column('tsv', sa.Text(), nullable=True))
    op.create_table(
        'doc_segments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('workspace_id', sa.Integer(), nullable=False),
        sa.Column('decision_id', sa.Integer(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('anchor', json_type, nullable=False),
        sa.Column('anchor_label', sa.String(length=200), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('table_data', json_type, nullable=True),
        sa.Column('text_sha256', sa.String(length=64), nullable=False),
        tsv,
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_id'], ['doc_documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['version_id'], ['doc_versions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('version_id', 'seq', name='uq_doc_segments_version_seq'),
    )
    if pg:
        op.execute("ALTER TABLE doc_segments ADD COLUMN embedding vector")
    else:
        op.add_column('doc_segments', sa.Column('embedding', sa.LargeBinary(), nullable=True))
    op.create_index('ix_doc_segments_version_id', 'doc_segments', ['version_id'])
    op.create_index('ix_doc_segments_scope', 'doc_segments', ['workspace_id', 'decision_id'])
    op.create_index('ix_doc_segments_tsv', 'doc_segments', ['tsv'], postgresql_using='gin')

    if pg:
        op.execute("REVOKE DELETE, TRUNCATE ON doc_segments, doc_versions FROM apex_app")


def downgrade() -> None:
    op.drop_index('ix_doc_segments_tsv', table_name='doc_segments')
    op.drop_index('ix_doc_segments_scope', table_name='doc_segments')
    op.drop_index('ix_doc_segments_version_id', table_name='doc_segments')
    op.drop_table('doc_segments')
    op.drop_index('ix_doc_versions_workspace_id', table_name='doc_versions')
    op.drop_index('ix_doc_versions_public_id', table_name='doc_versions')
    op.drop_index('ix_doc_versions_document_id', table_name='doc_versions')
    op.drop_table('doc_versions')
    op.drop_index('ix_doc_documents_workspace_id', table_name='doc_documents')
    op.drop_index('ix_doc_documents_public_id', table_name='doc_documents')
    op.drop_index('ix_doc_documents_decision_id', table_name='doc_documents')
    op.drop_table('doc_documents')
    # The vector extension is left in place (other objects may depend on it).
