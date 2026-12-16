"""Migration 0009 renames attempt models and cell-count columns."""

from __future__ import annotations

from pathlib import Path

from flask_migrate import downgrade, upgrade
from sqlalchemy import inspect

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
OLD_REVISION = "0008_query_optimization_indexes"
NEW_REVISION = "0009_rename_attempt_models"


def test_upgrade_and_downgrade_0009(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'rename.db'}",
        }
    )
    with app.app_context():
        upgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = inspect(db.engine)
        assert set(inspector.get_table_names()) >= {
            "practice_sessions",
            "practice_answers",
            "practice_checkpoints",
        }

        upgrade(directory=str(MIGRATIONS_DIR), revision=NEW_REVISION)
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        assert {"answer_sessions", "session_questions", "session_checkpoints"} <= tables
        assert not {
            "practice_sessions",
            "practice_answers",
            "practice_checkpoints",
        } & tables

        session_columns = {
            column["name"] for column in inspector.get_columns("answer_sessions")
        }
        assert {"total_cells", "counted_cells", "correct_cells", "wrong_cells", "thresholds_met"} <= session_columns
        participant_columns = {
            column["name"] for column in inspector.get_columns("competition_participants")
        }
        assert {"total_cells", "counted_cells", "correct_cells"} <= participant_columns
        assert "total_count" not in participant_columns

        session_indexes = {
            index["name"] for index in inspector.get_indexes("answer_sessions")
        }
        assert "ix_answer_sessions_user_status_started" in session_indexes
        assert "ix_practice_sessions_user_status_started" not in session_indexes
        fk_targets = {
            fk["referred_table"]
            for fk in inspector.get_foreign_keys("session_questions")
            if fk["referred_table"] != "questions"
        }
        assert fk_targets == {"answer_sessions"}

        # SQLite can only rename a UNIQUE constraint by rebuilding the table;
        # upgraded databases must end up with the same names as fresh models.
        question_constraints = {
            c["name"] for c in inspector.get_unique_constraints("session_questions")
        }
        assert "uq_session_questions_session_seq" in question_constraints
        assert "uq_practice_answers_session_seq" not in question_constraints
        checkpoint_constraints = {
            c["name"] for c in inspector.get_unique_constraints("session_checkpoints")
        }
        assert "uq_session_checkpoints_session_seq" in checkpoint_constraints
        assert "uq_practice_checkpoints_session_seq" not in checkpoint_constraints

        downgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = inspect(db.engine)
        assert {"practice_sessions", "practice_answers", "practice_checkpoints"} <= set(
            inspector.get_table_names()
        )
        old_session_columns = {
            column["name"] for column in inspector.get_columns("practice_sessions")
        }
        assert "total_count" in old_session_columns
        assert "total_cells" not in old_session_columns
        old_indexes = {
            index["name"] for index in inspector.get_indexes("practice_sessions")
        }
        assert "ix_practice_sessions_user_status_started" in old_indexes
        old_question_constraints = {
            c["name"] for c in inspector.get_unique_constraints("practice_answers")
        }
        assert "uq_practice_answers_session_seq" in old_question_constraints
        assert "uq_session_questions_session_seq" not in old_question_constraints
        old_checkpoint_constraints = {
            c["name"] for c in inspector.get_unique_constraints("practice_checkpoints")
        }
        assert "uq_practice_checkpoints_session_seq" in old_checkpoint_constraints
