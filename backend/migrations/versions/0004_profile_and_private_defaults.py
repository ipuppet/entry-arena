"""Profile defaults: bank visibility private, answer revision allowed.

Revision ID: 0004_profile_and_private_defaults
Revises: 0003_competition_visibility

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0004_profile_and_private_defaults'
down_revision = '0003_competition_visibility'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        # SQLite batch alterations rebuild tables; pause FK enforcement while
        # referencing tables keep rows pointing at the rebuilt table.
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=OFF")

    # New users may revise already-committed practice rows by default.  Apply
    # the new default to existing rows as well, since the previous default was
    # only an initial value, not an explicit user choice.
    with op.batch_alter_table('users') as batch_op:
        batch_op.alter_column(
            'allow_answer_revision',
            existing_type=sa.Boolean(),
            server_default='1',
            existing_nullable=False,
        )
    op.execute("UPDATE users SET allow_answer_revision = 1")

    # Question banks are private unless the owner explicitly makes them
    # public (which requires admin review).
    with op.batch_alter_table('question_banks') as batch_op:
        batch_op.alter_column(
            'visibility',
            existing_type=sa.String(length=16),
            server_default='private',
            existing_nullable=False,
        )

    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=ON")


def downgrade():
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=OFF")

    with op.batch_alter_table('question_banks') as batch_op:
        batch_op.alter_column(
            'visibility',
            existing_type=sa.String(length=16),
            server_default=None,
            existing_nullable=False,
        )
    with op.batch_alter_table('users') as batch_op:
        batch_op.alter_column(
            'allow_answer_revision',
            existing_type=sa.Boolean(),
            server_default='0',
            existing_nullable=False,
        )
    op.execute("UPDATE users SET allow_answer_revision = 0")
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=ON")
