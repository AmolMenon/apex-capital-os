"""Seed the `venture_capital` domain pack reference row

``POST /api/v1/decisions`` stores ``domain_pack_id = "venture_capital"`` on every
new deal (routes/decisions.py), and ``decisions.domain_pack_id`` is a foreign key
to ``domain_packs.id``. No migration ever created that row: it only came from the
destructive dev script ``db/seed_demo_data.py``. SQLite does not enforce foreign
keys by default, so this went unnoticed; on PostgreSQL every deal creation fails
with a foreign-key violation (found by the Stage 1.0a Postgres test harness).

This inserts only the reference row (no reasoning agents, prompts or framework),
so reasoning endpoints keep returning their existing "not configured" 409 until
agents are configured. The insert is idempotent: environments that already have
the row (e.g. from the seed script) are left untouched.

Classification: additive
Data at risk: none (one reference row, inserted only if absent).
Forward-fix: correct the row in a new migration. The downgrade removes the row
only when no decision references it.

Revision ID: d2b1e3f4a5c6
Revises: c1a0d2f3e4b5
Create Date: 2026-12-02 00:00:01.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2b1e3f4a5c6'
down_revision: Union[str, Sequence[str], None] = 'c1a0d2f3e4b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"

PACK_ID = "venture_capital"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO domain_packs (id, name, description, config_json, created_at) "
            "SELECT :id, :name, :description, :config, CURRENT_TIMESTAMP "
            "WHERE NOT EXISTS (SELECT 1 FROM domain_packs WHERE id = :id)"
        ),
        {
            "id": PACK_ID,
            "name": "Venture Capital",
            "description": "Venture capital investment decisions.",
            "config": "{}",
        },
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "DELETE FROM domain_packs WHERE id = :id "
            "AND NOT EXISTS (SELECT 1 FROM decisions WHERE domain_pack_id = :id)"
        ),
        {"id": PACK_ID},
    )
