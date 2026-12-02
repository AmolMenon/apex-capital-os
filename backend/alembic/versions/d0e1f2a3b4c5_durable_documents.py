"""Durable documents: stored originals, reprocessing, evidence-integrity guards (Phase 3B)

* doc_versions.storage_key (object-store key of the original bytes, write-once
  storage) and doc_versions.reprocess_of_id (a version re-derived from the same
  stored original).
* The (document_id, content_sha256) uniqueness now applies to uploads only
  (reprocess_of_id IS NULL), so reprocessed versions can share the bytes.
* Status check constraint (queued | processing | ready | failed | rejected).
* Evidence integrity, enforced by the database for every role but the owner:
  - doc_segments rows are immutable (UPDATE refused by trigger and revoked from
    apex_app), may only be inserted into a version that is 'processing', must
    match their version's workspace/document/decision, and must carry
    text_sha256 = sha256(text).
  - doc_versions: identity, hashes and storage key never change; a version that
    reached ready | failed | rejected is frozen; status transitions are limited
    to queued -> processing -> (queued | ready | failed | rejected) and
    queued -> failed; 'ready' requires segment_count = the stored segment count.
  - created_by may still become NULL (ON DELETE SET NULL of a deleted user).

Classification: transformative
Data at risk: none (columns are added; the replaced unique constraint is
re-created as an equivalent partial unique index before any reprocessed row can
exist; existing rows satisfy every trigger rule because they are never updated
by them).
Backup: take a verified backup / PITR point before running in any shared
environment (standard rule for transformative migrations, plan section C).
Forward-fix: correct trigger logic or constraints in a new migration via the
approved db-migrate workflow; never by disabling the triggers at runtime.

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-02 00:00:06.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'd0e1f2a3b4c5'
down_revision: Union[str, Sequence[str], None] = 'c9d0e1f2a3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "transformative"

STATUSES = "('queued', 'processing', 'ready', 'failed', 'rejected')"

SEGMENT_GUARD = r"""
CREATE FUNCTION public.doc_segments_integrity() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v record;
    dec integer;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'doc_segments are immutable evidence' USING ERRCODE = 'check_violation';
    END IF;
    SELECT status, workspace_id, document_id INTO v FROM public.doc_versions WHERE id = NEW.version_id FOR SHARE;
    IF NOT FOUND OR v.status <> 'processing' THEN
        RAISE EXCEPTION 'segments may only be added to a version that is processing' USING ERRCODE = 'check_violation';
    END IF;
    SELECT decision_id INTO dec FROM public.doc_documents WHERE id = NEW.document_id;
    IF NEW.workspace_id <> v.workspace_id OR NEW.document_id <> v.document_id OR NEW.decision_id <> dec THEN
        RAISE EXCEPTION 'segment scope does not match its version' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.text_sha256 <> encode(sha256(convert_to(NEW.text, 'UTF8')), 'hex') THEN
        RAISE EXCEPTION 'segment text_sha256 does not match its text' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER doc_segments_integrity BEFORE INSERT OR UPDATE ON public.doc_segments
    FOR EACH ROW EXECUTE FUNCTION public.doc_segments_integrity();
"""

VERSION_GUARD = r"""
CREATE FUNCTION public.doc_versions_integrity() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    n integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('queued', 'processing') THEN
            RAISE EXCEPTION 'a new version must start queued or processing' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.reprocess_of_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.doc_versions o WHERE o.id = NEW.reprocess_of_id AND o.document_id = NEW.document_id
              AND o.content_sha256 = NEW.content_sha256 AND o.workspace_id = NEW.workspace_id) THEN
            RAISE EXCEPTION 'a reprocessed version must reuse its source version''s original'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    -- created_by may only be cleared (ON DELETE SET NULL of a deleted user).
    IF NEW.created_by IS DISTINCT FROM OLD.created_by AND NEW.created_by IS NOT NULL THEN
        RAISE EXCEPTION 'doc_versions.created_by is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.id, NEW.public_id, NEW.document_id, NEW.workspace_id, NEW.version_no, NEW.content_sha256,
        NEW.size_bytes, NEW.storage_key, NEW.reprocess_of_id, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.public_id, OLD.document_id, OLD.workspace_id, OLD.version_no, OLD.content_sha256,
        OLD.size_bytes, OLD.storage_key, OLD.reprocess_of_id, OLD.created_at) THEN
        RAISE EXCEPTION 'version identity, hashes and storage key are immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status IN ('ready', 'failed', 'rejected') THEN
        IF (NEW.status, NEW.error_code, NEW.format, NEW.parser, NEW.unit_count, NEW.segment_count,
            NEW.details::text, NEW.embedding_model, NEW.processed_at)
           IS DISTINCT FROM
           (OLD.status, OLD.error_code, OLD.format, OLD.parser, OLD.unit_count, OLD.segment_count,
            OLD.details::text, OLD.embedding_model, OLD.processed_at) THEN
            RAISE EXCEPTION 'a % version is frozen', OLD.status USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'queued' AND NEW.status IN ('processing', 'failed')) OR
        (OLD.status = 'processing' AND NEW.status IN ('queued', 'ready', 'failed', 'rejected'))) THEN
        RAISE EXCEPTION 'invalid version status transition % -> %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status = 'ready' THEN
        SELECT count(*) INTO n FROM public.doc_segments WHERE version_id = NEW.id;
        IF n = 0 OR NEW.segment_count IS DISTINCT FROM n OR NEW.processed_at IS NULL THEN
            RAISE EXCEPTION 'a ready version must record its stored segment count' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER doc_versions_integrity BEFORE INSERT OR UPDATE ON public.doc_versions
    FOR EACH ROW EXECUTE FUNCTION public.doc_versions_integrity();
"""


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    op.add_column('doc_versions', sa.Column('storage_key', sa.String(length=300), nullable=True))
    op.add_column('doc_versions', sa.Column('reprocess_of_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_doc_versions_reprocess_of', 'doc_versions', 'doc_versions',
                          ['reprocess_of_id'], ['id'], ondelete='RESTRICT')
    op.create_index('uq_doc_versions_document_content_upload', 'doc_versions', ['document_id', 'content_sha256'],
                    unique=True, postgresql_where=sa.text('reprocess_of_id IS NULL'),
                    sqlite_where=sa.text('reprocess_of_id IS NULL'))
    op.drop_constraint('uq_doc_versions_document_content', 'doc_versions', type_='unique')
    op.create_check_constraint('ck_doc_versions_status', 'doc_versions', f"status IN {STATUSES}")
    if pg:
        op.execute(SEGMENT_GUARD)
        op.execute(VERSION_GUARD)
        op.execute("REVOKE UPDATE ON doc_segments FROM apex_app")


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        op.execute("GRANT UPDATE ON doc_segments TO apex_app")
        op.execute("DROP TRIGGER doc_versions_integrity ON doc_versions")
        op.execute("DROP FUNCTION public.doc_versions_integrity()")
        op.execute("DROP TRIGGER doc_segments_integrity ON doc_segments")
        op.execute("DROP FUNCTION public.doc_segments_integrity()")
    op.drop_constraint('ck_doc_versions_status', 'doc_versions', type_='check')
    op.create_unique_constraint('uq_doc_versions_document_content', 'doc_versions', ['document_id', 'content_sha256'])
    op.drop_index('uq_doc_versions_document_content_upload', table_name='doc_versions')
    op.drop_constraint('fk_doc_versions_reprocess_of', 'doc_versions', type_='foreignkey')
    op.drop_column('doc_versions', 'reprocess_of_id')
    op.drop_column('doc_versions', 'storage_key')
