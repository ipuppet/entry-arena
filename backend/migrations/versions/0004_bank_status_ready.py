"""Rename the bank initial status from draft to ready.

Revision ID: 0004_bank_status_ready
Revises: 0003_drop_accuracy_factor
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_bank_status_ready"
down_revision = "0003_drop_accuracy_factor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE question_banks SET status = 'ready' WHERE status = 'draft'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE question_banks SET status = 'draft' WHERE status = 'ready'"
        )
    )
