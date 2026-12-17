"""Add the competition minimum completion-rate threshold.

Revision ID: 0002_min_completion
Revises: 0001_initial
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0002_min_completion"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "competitions",
        sa.Column(
            "min_completion_rate",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.8"),
        ),
    )
    op.add_column(
        "answer_sessions",
        sa.Column("min_completion_rate", sa.Float(), nullable=True),
    )
    op.add_column(
        "answer_sessions",
        sa.Column(
            "completed_cells",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "answer_sessions",
        sa.Column(
            "completion_rate",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "competition_participants",
        sa.Column("completed_cells", sa.Integer(), nullable=True),
    )
    op.add_column(
        "competition_participants",
        sa.Column("completion_rate", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("competition_participants", "completion_rate")
    op.drop_column("competition_participants", "completed_cells")
    op.drop_column("answer_sessions", "completion_rate")
    op.drop_column("answer_sessions", "completed_cells")
    op.drop_column("answer_sessions", "min_completion_rate")
    op.drop_column("competitions", "min_completion_rate")
