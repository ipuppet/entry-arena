"""Competition public/private visibility.

Revision ID: 0003_competition_visibility
Revises: 0002_score_scale_and_revision

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0003_competition_visibility'
down_revision = '0002_score_scale_and_revision'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('competitions') as batch_op:
        batch_op.add_column(
            sa.Column(
                'visibility',
                sa.String(length=16),
                nullable=False,
                server_default='public',
            )
        )


def downgrade():
    with op.batch_alter_table('competitions') as batch_op:
        batch_op.drop_column('visibility')
