"""Drop the unused accuracy_factor columns.

Revision ID: 0003_drop_accuracy_factor
Revises: 0002_min_completion
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0003_drop_accuracy_factor"
down_revision = "0002_min_completion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("competition_participants", "accuracy_factor")
    op.drop_column("answer_sessions", "accuracy_factor")


def downgrade() -> None:
    op.add_column(
        "answer_sessions",
        sa.Column(
            "accuracy_factor",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.alter_column("answer_sessions", "accuracy_factor", server_default=None)
    op.add_column(
        "competition_participants",
        sa.Column("accuracy_factor", sa.Float(), nullable=True),
    )
