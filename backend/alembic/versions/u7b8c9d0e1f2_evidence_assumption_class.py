"""Evidence store: an eighth statement class, "assumption" (M3)

An input the analyst chose rather than observed (an obtainable market share, a growth rate in a model) was stored
only inside model inputs. It is now a statement of its own class, so the evidence register shows every assumption
a calculation rests on. Widens ck_ev_statement_versions_class to admit 'assumption'.

Classification: additive
Data at risk: none on upgrade (a CHECK constraint is widened). Downgrade is refused while assumption statements
exist.
Forward-fix: correct in a new migration via the approved db-migrate workflow.

Revision ID: u7b8c9d0e1f2
Revises: t6a7b8c9d0e1
Create Date: 2026-12-08 10:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'u7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 't6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

classification: str = "additive"
OLD = ("verified_fact", "management_claim", "third_party_claim", "analyst_calculation", "analyst_interpretation",
       "hypothesis", "unavailable")
NEW = OLD + ("assumption",)
_in = lambda col, vals: f"{col} IN (" + ", ".join(f"'{v}'" for v in vals) + ")"   # noqa: E731


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint('ck_ev_statement_versions_class', 'ev_statement_versions', type_='check')
    op.create_check_constraint('ck_ev_statement_versions_class', 'ev_statement_versions', _in("classification", NEW))


def downgrade() -> None:
    """Downgrade schema."""
    n = op.get_bind().execute(sa.text("SELECT count(*) FROM ev_statement_versions "
                                      "WHERE classification = 'assumption'")).scalar()
    if n:
        raise RuntimeError(f"Refusing to downgrade u7b8c9d0e1f2: {n} assumption statement versions exist. "
                           "Forward-fix instead.")
    op.drop_constraint('ck_ev_statement_versions_class', 'ev_statement_versions', type_='check')
    op.create_check_constraint('ck_ev_statement_versions_class', 'ev_statement_versions', _in("classification", OLD))
