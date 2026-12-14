"""One-decimal score scale and answer-revision preferences.

Revision ID: 0002_score_scale_and_revision
Revises: 0001_initial

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0002_score_scale_and_revision'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch_op:
        batch_op.add_column(
            sa.Column(
                'allow_answer_revision',
                sa.Boolean(),
                nullable=False,
                server_default='0',
            )
        )
    with op.batch_alter_table('competitions') as batch_op:
        batch_op.add_column(sa.Column('allow_answer_revision', sa.Boolean(), nullable=True))

    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.alter_column(
            'score', existing_type=sa.Integer(), type_=sa.Float(), existing_nullable=False
        )
        batch_op.alter_column(
            'raw_score', existing_type=sa.Integer(), type_=sa.Float(), existing_nullable=False
        )
    with op.batch_alter_table('competition_participants') as batch_op:
        batch_op.alter_column(
            'score', existing_type=sa.Integer(), type_=sa.Float(), existing_nullable=True
        )
        batch_op.alter_column(
            'raw_score', existing_type=sa.Integer(), type_=sa.Float(), existing_nullable=True
        )

    # Old rows were stored in the previous integer scale (10 units = 1 new
    # point).  Rescale them so history and the leaderboard use one unit.
    op.execute(
        "UPDATE practice_sessions "
        "SET score = score / 10.0, raw_score = raw_score / 10.0"
    )
    op.execute(
        "UPDATE competition_participants "
        "SET score = score / 10.0, raw_score = raw_score / 10.0"
    )


def downgrade():
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        # SQLite cannot DROP a table referenced by rows in other tables while
        # foreign key enforcement is on; pause it for the batch rebuilds.
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=OFF")

    op.execute(
        "UPDATE practice_sessions "
        "SET score = ROUND(score * 10), raw_score = ROUND(raw_score * 10)"
    )
    op.execute(
        "UPDATE competition_participants "
        "SET score = ROUND(score * 10), raw_score = ROUND(raw_score * 10)"
    )

    with op.batch_alter_table('competition_participants') as batch_op:
        batch_op.alter_column(
            'score', existing_type=sa.Float(), type_=sa.Integer(), existing_nullable=True
        )
        batch_op.alter_column(
            'raw_score', existing_type=sa.Float(), type_=sa.Integer(), existing_nullable=True
        )
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.alter_column(
            'score', existing_type=sa.Float(), type_=sa.Integer(), existing_nullable=False
        )
        batch_op.alter_column(
            'raw_score', existing_type=sa.Float(), type_=sa.Integer(), existing_nullable=False
        )
    with op.batch_alter_table('competitions') as batch_op:
        batch_op.drop_column('allow_answer_revision')
    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_column('allow_answer_revision')

    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=ON")
