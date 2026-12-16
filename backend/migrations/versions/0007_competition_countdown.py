"""Competition countdown and server-side force-submit snapshot.

Revision ID: 0007_competition_countdown
Revises: 0006_server_timing_checkpoints

Adds the per-competition countdown (seconds, 0 = untimed), keeps the latest
checkpoint snapshot on the session so the deadline worker can finalize an
unfinished attempt, and records whether a session was auto-submitted.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0007_competition_countdown'
down_revision = '0006_server_timing_checkpoints'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'competitions',
        sa.Column(
            'countdown_seconds',
            sa.Integer(),
            nullable=False,
            server_default='0',
        ),
    )
    op.add_column(
        'practice_sessions',
        sa.Column('latest_snapshot', sa.JSON(), nullable=True),
    )
    op.add_column(
        'practice_sessions',
        sa.Column(
            'auto_submitted',
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column('practice_sessions', 'auto_submitted')
    op.drop_column('practice_sessions', 'latest_snapshot')
    op.drop_column('competitions', 'countdown_seconds')
