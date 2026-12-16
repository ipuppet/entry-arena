"""Add indexes for history, quota and answer lookups.

Revision ID: 0008_query_optimization_indexes
Revises: 0007_competition_countdown

``practice_sessions`` is queried by ``user_id + status`` ordered by
``started_at`` for history, stats and quota checks; the original
``(user_id, started_at)`` index cannot use ``status``.  ``practice_answers``
has an unindexed ``question_id`` foreign key.  Both indexes are additive and
leave existing data untouched.
"""
from __future__ import annotations

from alembic import op


revision = '0008_query_optimization_indexes'
down_revision = '0007_competition_countdown'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        'ix_practice_sessions_user_status_started',
        'practice_sessions',
        ['user_id', 'status', 'started_at'],
        unique=False,
    )
    op.create_index(
        'ix_practice_answers_question_id',
        'practice_answers',
        ['question_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_practice_answers_question_id', table_name='practice_answers')
    op.drop_index(
        'ix_practice_sessions_user_status_started',
        table_name='practice_sessions',
    )
