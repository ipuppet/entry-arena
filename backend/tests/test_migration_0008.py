"""Migration 0008 adds the history/composite and answer question_id indexes."""

from __future__ import annotations

from pathlib import Path

from flask_migrate import downgrade, upgrade
from sqlalchemy import inspect

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
OLD_REVISION = "0007_competition_countdown"
NEW_REVISION = "0008_query_optimization_indexes"


def _index_names(inspector, table):
    return {index["name"] for index in inspector.get_indexes(table)}


def test_upgrade_and_downgrade_0008(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'indexes.db'}",
        }
    )
    with app.app_context():
        upgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = inspect(db.engine)
        assert "ix_practice_sessions_user_status_started" not in _index_names(
            inspector, "practice_sessions"
        )
        assert "ix_practice_answers_question_id" not in _index_names(
            inspector, "practice_answers"
        )

        upgrade(directory=str(MIGRATIONS_DIR), revision=NEW_REVISION)
        inspector = inspect(db.engine)
        session_indexes = inspector.get_indexes("practice_sessions")
        assert "ix_practice_sessions_user_status_started" in {
            index["name"] for index in session_indexes
        }
        composite = next(
            index
            for index in session_indexes
            if index["name"] == "ix_practice_sessions_user_status_started"
        )
        assert composite["column_names"] == ["user_id", "status", "started_at"]
        assert "ix_practice_answers_question_id" in _index_names(
            inspector, "practice_answers"
        )

        downgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = inspect(db.engine)
        assert "ix_practice_sessions_user_status_started" not in _index_names(
            inspector, "practice_sessions"
        )
        assert "ix_practice_answers_question_id" not in _index_names(
            inspector, "practice_answers"
        )
