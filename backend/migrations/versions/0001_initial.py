"""Initial PostgreSQL schema baseline.

Revision ID: 0001_initial
Revises: none

This is the only baseline for PostgreSQL deployments and is generated from the
current model metadata.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(length=32), nullable=False),
        sa.Column('username', sa.String(length=32), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('nickname', sa.String(length=32), nullable=False),
        sa.Column('branch', sa.String(length=64), nullable=False),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('session_version', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('show_error_hints', sa.Boolean(), nullable=False),
        sa.Column('allow_answer_revision', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uuid'),
    )
    op.create_index('ix_users_username', 'users', ['username'], unique=True)

    op.create_table(
        'audit_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=True),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('target_type', sa.String(length=32), nullable=False),
        sa.Column('target_uuid', sa.String(length=64), nullable=True),
        sa.Column('detail', sa.JSON(), nullable=True),
        sa.Column('ip', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='SET NULL'),
    )
    op.create_index('ix_audit_logs_action_created', 'audit_logs', ['action', 'created_at'])
    op.create_index('ix_audit_logs_actor_id', 'audit_logs', ['actor_id'])

    op.create_table(
        'question_banks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=False),
        sa.Column('columns', sa.JSON(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('visibility', sa.String(length=16), server_default=sa.text("'private'"), nullable=False),
        sa.Column('is_competition_set', sa.Boolean(), nullable=False),
        sa.Column('reject_reason', sa.Text(), nullable=True),
        sa.Column('reviewed_by', sa.Integer(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uuid'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id']),
        sa.ForeignKeyConstraint(['reviewed_by'], ['users.id']),
    )
    op.create_index('ix_question_banks_owner_id', 'question_banks', ['owner_id'])
    op.create_index('ix_question_banks_status_visibility', 'question_banks', ['status', 'visibility'])

    op.create_table(
        'competitions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(length=32), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=False),
        sa.Column('creator_id', sa.Integer(), nullable=False),
        sa.Column('bank_id', sa.Integer(), nullable=True),
        sa.Column('bank_name', sa.String(length=64), nullable=False),
        sa.Column('columns', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('visibility', sa.String(length=16), nullable=False),
        sa.Column('join_code', sa.String(length=12), nullable=False),
        sa.Column('min_speed_cpm', sa.Integer(), nullable=False),
        sa.Column('min_accuracy', sa.Float(), nullable=False),
        sa.Column('show_error_hints', sa.Boolean(), nullable=True),
        sa.Column('allow_answer_revision', sa.Boolean(), nullable=True),
        sa.Column('countdown_seconds', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['creator_id'], ['users.id']),
        sa.ForeignKeyConstraint(['bank_id'], ['question_banks.id'], ondelete='SET NULL'),
        sa.UniqueConstraint('uuid'),
    )
    op.create_index('ix_competitions_bank_id', 'competitions', ['bank_id'])
    op.create_index('ix_competitions_creator_id', 'competitions', ['creator_id'])
    op.create_index('ix_competitions_join_code', 'competitions', ['join_code'], unique=True)
    op.create_index('ix_competitions_status_created', 'competitions', ['status', 'created_at'])

    op.create_table(
        'questions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bank_id', sa.Integer(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('values', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['bank_id'], ['question_banks.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('bank_id', 'seq', name='uq_questions_bank_seq'),
    )
    op.create_index('ix_questions_bank_id', 'questions', ['bank_id'])

    op.create_table(
        'answer_sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(length=32), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('bank_id', sa.Integer(), nullable=True),
        sa.Column('bank_name', sa.String(length=64), nullable=False),
        sa.Column('columns', sa.JSON(), nullable=False),
        sa.Column('competition_id', sa.Integer(), nullable=True),
        sa.Column('min_speed_cpm', sa.Integer(), nullable=True),
        sa.Column('min_accuracy', sa.Float(), nullable=True),
        sa.Column('total_cells', sa.Integer(), nullable=False),
        sa.Column('counted_cells', sa.Integer(), nullable=False),
        sa.Column('correct_cells', sa.Integer(), nullable=False),
        sa.Column('wrong_cells', sa.Integer(), nullable=False),
        sa.Column('score', sa.Float(), nullable=False),
        sa.Column('raw_score', sa.Float(), nullable=False),
        sa.Column('accuracy', sa.Float(), nullable=False),
        sa.Column('speed_cpm', sa.Integer(), nullable=False),
        sa.Column('total_chars', sa.Integer(), nullable=False),
        sa.Column('weighted_speed_cpm', sa.Float(), nullable=False),
        sa.Column('speed_factor', sa.Float(), nullable=False),
        sa.Column('accuracy_factor', sa.Float(), nullable=False),
        sa.Column('thresholds_met', sa.Boolean(), nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('timing_started_at', sa.DateTime(), nullable=True),
        sa.Column('checkpoint_seq', sa.Integer(), nullable=False),
        sa.Column('checkpoint_hash', sa.String(length=64), nullable=False),
        sa.Column('latest_snapshot', sa.JSON(), nullable=True),
        sa.Column('auto_submitted', sa.Boolean(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['competition_id'], ['competitions.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['bank_id'], ['question_banks.id'], ondelete='SET NULL'),
        sa.UniqueConstraint('uuid'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
    )
    op.create_index('ix_answer_sessions_bank_id', 'answer_sessions', ['bank_id'])
    op.create_index('ix_answer_sessions_competition_id', 'answer_sessions', ['competition_id'])
    op.create_index('ix_answer_sessions_user_id', 'answer_sessions', ['user_id'])
    op.create_index('ix_answer_sessions_user_started', 'answer_sessions', ['user_id', 'started_at'])
    op.create_index('ix_answer_sessions_user_status_started', 'answer_sessions', ['user_id', 'status', 'started_at'])

    op.create_table(
        'competition_participants',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('competition_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('score', sa.Float(), nullable=True),
        sa.Column('raw_score', sa.Float(), nullable=True),
        sa.Column('speed_cpm', sa.Integer(), nullable=True),
        sa.Column('accuracy', sa.Float(), nullable=True),
        sa.Column('weighted_speed_cpm', sa.Float(), nullable=True),
        sa.Column('speed_factor', sa.Float(), nullable=True),
        sa.Column('accuracy_factor', sa.Float(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('counted_cells', sa.Integer(), nullable=True),
        sa.Column('correct_cells', sa.Integer(), nullable=True),
        sa.Column('total_cells', sa.Integer(), nullable=True),
        sa.Column('joined_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['competition_id'], ['competitions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('competition_id', 'user_id', name='uq_competition_participants_user'),
        sa.UniqueConstraint('session_id', name='uq_competition_participants_session'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['session_id'], ['answer_sessions.id'], ondelete='SET NULL'),
    )
    op.create_index('ix_competition_participants_competition_id', 'competition_participants', ['competition_id'])
    op.create_index('ix_competition_participants_user_id', 'competition_participants', ['user_id'])

    op.create_table(
        'session_checkpoints',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('received_at', sa.DateTime(), nullable=False),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('char_count', sa.Integer(), nullable=False),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['session_id'], ['answer_sessions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('session_id', 'seq', name='uq_session_checkpoints_session_seq'),
    )
    op.create_index('ix_session_checkpoints_session_id', 'session_checkpoints', ['session_id'])
    op.create_index('ix_session_checkpoints_session_received', 'session_checkpoints', ['session_id', 'received_at'])

    op.create_table(
        'session_questions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=False),
        sa.Column('question_id', sa.Integer(), nullable=True),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('target_values', sa.JSON(), nullable=False),
        sa.Column('input_values', sa.JSON(), nullable=True),
        sa.Column('elapsed_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['question_id'], ['questions.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['session_id'], ['answer_sessions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('session_id', 'seq', name='uq_session_questions_session_seq'),
    )
    op.create_index('ix_session_questions_question_id', 'session_questions', ['question_id'])
    op.create_index('ix_session_questions_session_id', 'session_questions', ['session_id'])


def downgrade() -> None:
    op.drop_index('ix_session_questions_question_id', table_name='session_questions')
    op.drop_index('ix_session_questions_session_id', table_name='session_questions')
    op.drop_table('session_questions')
    op.drop_index('ix_session_checkpoints_session_id', table_name='session_checkpoints')
    op.drop_index('ix_session_checkpoints_session_received', table_name='session_checkpoints')
    op.drop_table('session_checkpoints')
    op.drop_index('ix_competition_participants_competition_id', table_name='competition_participants')
    op.drop_index('ix_competition_participants_user_id', table_name='competition_participants')
    op.drop_table('competition_participants')
    op.drop_index('ix_answer_sessions_bank_id', table_name='answer_sessions')
    op.drop_index('ix_answer_sessions_competition_id', table_name='answer_sessions')
    op.drop_index('ix_answer_sessions_user_id', table_name='answer_sessions')
    op.drop_index('ix_answer_sessions_user_started', table_name='answer_sessions')
    op.drop_index('ix_answer_sessions_user_status_started', table_name='answer_sessions')
    op.drop_table('answer_sessions')
    op.drop_index('ix_questions_bank_id', table_name='questions')
    op.drop_table('questions')
    op.drop_index('ix_competitions_bank_id', table_name='competitions')
    op.drop_index('ix_competitions_creator_id', table_name='competitions')
    op.drop_index('ix_competitions_join_code', table_name='competitions')
    op.drop_index('ix_competitions_status_created', table_name='competitions')
    op.drop_table('competitions')
    op.drop_index('ix_question_banks_owner_id', table_name='question_banks')
    op.drop_index('ix_question_banks_status_visibility', table_name='question_banks')
    op.drop_table('question_banks')
    op.drop_index('ix_audit_logs_action_created', table_name='audit_logs')
    op.drop_index('ix_audit_logs_actor_id', table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_index('ix_users_username', table_name='users')
    op.drop_table('users')
