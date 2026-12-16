"""Rename the attempt/session models and scoring-unit columns.

Revision ID: 0009_rename_attempt_models
Revises: 0008_query_optimization_indexes

A ``PracticeSession`` row is a single answering session used by both ordinary
practice and competition attempts, so the class/table are renamed to
``AnswerSession``/``answer_sessions``.  Its per-question snapshot rows are
``SessionQuestion``/``session_questions`` and its progress receipts are
``SessionCheckpoint``/``session_checkpoints``.

The scoring counters count **cells** (rows × selected columns), not question
rows, so ``total_count``/``answered_count``/``correct_count``/``wrong_count``
become ``total_cells``/``counted_cells``/``correct_cells``/``wrong_cells`` on
``answer_sessions`` (``competition_participants`` mirrors the first three);
the two-threshold gate flag becomes ``thresholds_met``.

SQLite cannot rename a named UNIQUE constraint in place, so the two
``uq_practice_*_session_seq`` constraints are renamed by rebuilding their
tables through Alembic batch mode (copy into a new table with the model's
``uq_session_*`` names).  Upgraded and freshly created databases therefore
end up with identical constraint names.  Indexes are renamed explicitly.
"""
from __future__ import annotations

from alembic import op

revision = "0009_rename_attempt_models"
down_revision = "0008_query_optimization_indexes"
branch_labels = None
depends_on = None

_TABLES = (
    ("practice_sessions", "answer_sessions"),
    ("practice_answers", "session_questions"),
    ("practice_checkpoints", "session_checkpoints"),
)

# (old index, new index, table after upgrade, columns)
_INDEXES = (
    ("ix_practice_sessions_bank_id", "ix_answer_sessions_bank_id", "answer_sessions", ("bank_id",)),
    ("ix_practice_sessions_competition_id", "ix_answer_sessions_competition_id", "answer_sessions", ("competition_id",)),
    ("ix_practice_sessions_user_id", "ix_answer_sessions_user_id", "answer_sessions", ("user_id",)),
    ("ix_practice_sessions_user_started", "ix_answer_sessions_user_started", "answer_sessions", ("user_id", "started_at")),
    (
        "ix_practice_sessions_user_status_started",
        "ix_answer_sessions_user_status_started",
        "answer_sessions",
        ("user_id", "status", "started_at"),
    ),
    ("ix_practice_answers_question_id", "ix_session_questions_question_id", "session_questions", ("question_id",)),
    ("ix_practice_answers_session_id", "ix_session_questions_session_id", "session_questions", ("session_id",)),
    ("ix_practice_checkpoints_session_id", "ix_session_checkpoints_session_id", "session_checkpoints", ("session_id",)),
    (
        "ix_practice_checkpoints_session_received",
        "ix_session_checkpoints_session_received",
        "session_checkpoints",
        ("session_id", "received_at"),
    ),
)

_COLUMN_RENAMES = (
    ("total_count", "total_cells"),
    ("answered_count", "counted_cells"),
    ("correct_count", "correct_cells"),
    ("wrong_count", "wrong_cells"),
    ("threshold_met", "thresholds_met"),
)
_PARTICIPANT_COLUMN_RENAMES = (
    ("total_count", "total_cells"),
    ("answered_count", "counted_cells"),
    ("correct_count", "correct_cells"),
)

# (table, old unique constraint name, new unique constraint name, columns)
_UNIQUE_CONSTRAINTS = (
    (
        "session_questions",
        "uq_practice_answers_session_seq",
        "uq_session_questions_session_seq",
        ("session_id", "seq"),
    ),
    (
        "session_checkpoints",
        "uq_practice_checkpoints_session_seq",
        "uq_session_checkpoints_session_seq",
        ("session_id", "seq"),
    ),
)


def _rename_unique_constraints(reverse: bool = False) -> None:
    pairs = reversed(_UNIQUE_CONSTRAINTS) if reverse else _UNIQUE_CONSTRAINTS
    for table, old_name, new_name, columns in pairs:
        if reverse:
            old_name, new_name = new_name, old_name
        # SQLite has no ALTER TABLE ... RENAME CONSTRAINT. Batch mode copies
        # the table into a new one carrying the renamed UNIQUE constraint.
        with op.batch_alter_table(table, recreate="always") as batch_op:
            batch_op.drop_constraint(old_name, type_="unique")
            batch_op.create_unique_constraint(new_name, list(columns))


def _rename_columns(tables, pairs, reverse=False):
    for table in tables:
        for old, new in pairs:
            if reverse:
                old, new = new, old
            op.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")


def upgrade() -> None:
    for old, new in _TABLES:
        op.rename_table(old, new)
    _rename_columns(("answer_sessions",), _COLUMN_RENAMES)
    _rename_columns(("competition_participants",), _PARTICIPANT_COLUMN_RENAMES)
    _rename_unique_constraints()
    for old, new, table, columns in _INDEXES:
        op.execute(f"DROP INDEX {old}")
        op.execute(f"CREATE INDEX {new} ON {table} ({', '.join(columns)})")


def downgrade() -> None:
    for old, new, table, columns in _INDEXES:
        op.execute(f"DROP INDEX {new}")
        # The table still carries its new name here; it is renamed back below.
        op.execute(f"CREATE INDEX {old} ON {table} ({', '.join(columns)})")
    _rename_columns(("competition_participants",), _PARTICIPANT_COLUMN_RENAMES, reverse=True)
    _rename_columns(("answer_sessions",), _COLUMN_RENAMES, reverse=True)
    _rename_unique_constraints(reverse=True)
    for old, new in _TABLES:
        op.rename_table(new, old)
