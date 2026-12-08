"""Financial model inputs: keep the order in which assumptions were entered

PostgreSQL JSONB normalises object key order, so a saved model's assumptions came back in storage order
(by key length) rather than the order the analyst entered them. Adds fin_models.inputs_ordered, a plain JSON copy
of the same inputs (plain JSON keeps the original text and so the key order). fin_models.inputs (JSONB) stays the
source used by the engine and for the inputs hash; inputs_ordered is used only for display. Older rows have NULL
and are shown in JSONB order.

Classification: additive
Data at risk: none on upgrade (one nullable column). Downgrade drops only the display order; the inputs themselves
remain in fin_models.inputs.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: s5f6a7b8c9d0
Revises: r4e5f6a7b8c9
Create Date: 2026-12-08 05:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 's5f6a7b8c9d0'
down_revision: Union[str, Sequence[str], None] = 'r4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("fin_models", sa.Column("inputs_ordered", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("fin_models", "inputs_ordered")
