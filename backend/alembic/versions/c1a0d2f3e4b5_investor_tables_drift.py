"""Create investor_meetings / investor_questions (resolve model drift)

Both tables have been declared in db/models.py since before Phase 0 but no
migration ever created them (SYSTEM_AUDIT.md §3.3, "Drift"). They existed only in
databases built with ``Base.metadata.create_all``. Nothing in the application
reads or writes them today; this migration only makes the migrated schema match
the models so ``alembic check`` can be enforced in CI.

Classification: additive
Data at risk: none (two new, empty tables).
Forward-fix: if the definition is wrong, correct it in a new migration. The
tables are unused, so a production downgrade is also safe while they are empty.

Revision ID: c1a0d2f3e4b5
Revises: b4b2d545a4e0
Create Date: 2026-12-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1a0d2f3e4b5'
down_revision: Union[str, Sequence[str], None] = 'b4b2d545a4e0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Migration classification (IMPLEMENTATION_ROADMAP / Phase 1 plan §C).
# One of: "additive", "transformative", "destructive". Enforced by
# tests/migrations/test_migration_classification.py.
classification: str = "additive"


def upgrade() -> None:
    op.create_table(
        'investor_meetings',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('decision_id', sa.Integer(), nullable=True),
        sa.Column('investor_name', sa.String(), nullable=True),
        sa.Column('fund_name', sa.String(), nullable=True),
        sa.Column('stage', sa.String(), nullable=True),
        sa.Column('meeting_date', sa.DateTime(), nullable=True),
        sa.Column('founder_notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_investor_meetings_decision_id', 'investor_meetings', ['decision_id'], unique=False)

    op.create_table(
        'investor_questions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('meeting_id', sa.Integer(), nullable=True),
        sa.Column('decision_id', sa.Integer(), nullable=True),
        sa.Column('question_text', sa.Text(), nullable=True),
        sa.Column('category', sa.String(), nullable=True),
        sa.Column('frequency', sa.Integer(), nullable=True),
        sa.Column('related_assumption_ids_json', sa.Text(), nullable=True),
        sa.Column('related_claim_ids_json', sa.Text(), nullable=True),
        sa.Column('related_evidence_ids_json', sa.Text(), nullable=True),
        sa.Column('related_risks_json', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['decision_id'], ['decisions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['meeting_id'], ['investor_meetings.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_investor_questions_decision_id', 'investor_questions', ['decision_id'], unique=False)
    op.create_index('ix_investor_questions_meeting_id', 'investor_questions', ['meeting_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_investor_questions_meeting_id', table_name='investor_questions')
    op.drop_index('ix_investor_questions_decision_id', table_name='investor_questions')
    op.drop_table('investor_questions')
    op.drop_index('ix_investor_meetings_decision_id', table_name='investor_meetings')
    op.drop_table('investor_meetings')
