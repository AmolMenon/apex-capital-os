"""Consumer collection: single-use approval reservations and distinct job outcomes

Adds ci_approval_reservations (append-only for the runtime role; a unique approval_ref makes every
collection-specific approval usable by exactly one live collection, also under concurrent requests), and widens
ck_ci_collection_jobs_status with blocked_policy, not_found, inaccessible and unsupported so that a source
blocked by the collection policy is no longer recorded with the same status as a missing or unsupported one.
'unavailable' stays valid for rows written before this migration.

Classification: additive
Data at risk: none on upgrade (new table; the wider constraint accepts every existing status). Downgrade is
refused while any approval reservation or any job with one of the new statuses exists: dropping reservations
would let a used approval be presented again after a re-upgrade, and folding the new statuses into
'unavailable' would erase whether a source was blocked by policy, not found, inaccessible or unsupported.
Only a database without such rows (e.g. a test database) can be downgraded; otherwise forward-fix.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: m9b0c1d2e3f4
Revises: l8a9b0c1d2e3
Create Date: 2026-12-07 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'm9b0c1d2e3f4'
down_revision: Union[str, Sequence[str], None] = 'l8a9b0c1d2e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"
OLD_STATUSES = ('planned', 'running', 'succeeded', 'partial', 'failed', 'unavailable', 'skipped', 'blocked_budget',
                'cancelled')
NEW_STATUSES = OLD_STATUSES + ('blocked_policy', 'not_found', 'inaccessible', 'unsupported')


def _status_check(values) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('ci_approval_reservations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('approval_ref', sa.String(length=100), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('workspace_id', sa.Integer(), nullable=False),
    sa.Column('brand', sa.String(length=200), nullable=False),
    sa.Column('source_kind', sa.String(length=40), nullable=False),
    sa.Column('actor_id', sa.String(length=200), nullable=False),
    sa.Column('approval', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('reserved_by', sa.Integer(), nullable=True),
    sa.Column('reserved_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['reserved_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['run_id'], ['ci_discovery_runs.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('ci_approval_reservations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ci_approval_reservations_approval_ref'), ['approval_ref'], unique=True)
        batch_op.create_index(batch_op.f('ix_ci_approval_reservations_run_id'), ['run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_ci_approval_reservations_workspace_id'), ['workspace_id'], unique=False)
    with op.batch_alter_table('ci_collection_jobs', schema=None) as batch_op:
        batch_op.drop_constraint('ck_ci_collection_jobs_status', type_='check')
        batch_op.create_check_constraint('ck_ci_collection_jobs_status', _status_check(NEW_STATUSES))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE TRIGGER ci_approval_reservations_append_only BEFORE UPDATE OR DELETE ON "
                   "ci_approval_reservations FOR EACH ROW EXECUTE FUNCTION public.ci_append_only()")
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON ci_approval_reservations FROM apex_app")


def _refuse_lossy_downgrade() -> None:
    bind = op.get_bind()
    reservations = bind.execute(sa.text("SELECT count(*) FROM ci_approval_reservations")).scalar()
    outcomes = bind.execute(sa.text(
        "SELECT count(*) FROM ci_collection_jobs WHERE status IN ("
        + ", ".join(f"'{v}'" for v in NEW_STATUSES[len(OLD_STATUSES):]) + ")")).scalar()
    if reservations or outcomes:
        raise RuntimeError(
            f"Refusing to downgrade m9b0c1d2e3f4: {reservations} approval reservation(s) and {outcomes} job(s) with "
            "a distinct outcome status would be lost or reclassified. Use a forward-fix migration instead.")


def downgrade() -> None:
    """Downgrade schema."""
    _refuse_lossy_downgrade()
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER ci_approval_reservations_append_only ON ci_approval_reservations")
    with op.batch_alter_table('ci_collection_jobs', schema=None) as batch_op:
        batch_op.drop_constraint('ck_ci_collection_jobs_status', type_='check')
        batch_op.create_check_constraint('ck_ci_collection_jobs_status', _status_check(OLD_STATUSES))
    with op.batch_alter_table('ci_approval_reservations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ci_approval_reservations_workspace_id'))
        batch_op.drop_index(batch_op.f('ix_ci_approval_reservations_run_id'))
        batch_op.drop_index(batch_op.f('ix_ci_approval_reservations_approval_ref'))
    op.drop_table('ci_approval_reservations')
