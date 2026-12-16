"""Server receipt timing and chained progress checkpoints.

Revision ID: 0006_server_timing_checkpoints
Revises: 0005_composite_score

Adds the authoritative timing origin (set by the `shown` receipt) and the
checkpoint ledger used for segmented progress confirmation.  Existing finished
attempts keep their recorded server duration and need no backfill; unfinished
attempts without a timing origin will establish one on their next `shown`
acknowledgement.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0006_server_timing_checkpoints'
down_revision = '0005_composite_score'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'practice_sessions',
        sa.Column('timing_started_at', sa.DateTime(), nullable=True),
    )
    op.add_column(
        'practice_sessions',
        sa.Column(
            'checkpoint_seq',
            sa.Integer(),
            nullable=False,
            server_default='0',
        ),
    )
    op.add_column(
        'practice_sessions',
        sa.Column(
            'checkpoint_hash',
            sa.String(length=64),
            nullable=False,
            server_default='',
        ),
    )
    op.create_table(
        'practice_checkpoints',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'session_id',
            sa.Integer(),
            sa.ForeignKey('practice_sessions.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('received_at', sa.DateTime(), nullable=False),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('char_count', sa.Integer(), nullable=False),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            'session_id', 'seq', name='uq_practice_checkpoints_session_seq'
        ),
    )
    op.create_index(
        'ix_practice_checkpoints_session_id',
        'practice_checkpoints',
        ['session_id'],
    )
    op.create_index(
        'ix_practice_checkpoints_session_received',
        'practice_checkpoints',
        ['session_id', 'received_at'],
    )


def downgrade() -> None:
    op.drop_index(
        'ix_practice_checkpoints_session_received',
        table_name='practice_checkpoints',
    )
    op.drop_index(
        'ix_practice_checkpoints_session_id',
        table_name='practice_checkpoints',
    )
    op.drop_table('practice_checkpoints')
    op.drop_column('practice_sessions', 'checkpoint_hash')
    op.drop_column('practice_sessions', 'checkpoint_seq')
    op.drop_column('practice_sessions', 'timing_started_at')
