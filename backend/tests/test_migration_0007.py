"""Migration 0007 adds the countdown and server-side snapshot fields."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from flask_migrate import downgrade, upgrade

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
OLD_REVISION = "0006_server_timing_checkpoints"
NEW_REVISION = "0007_competition_countdown"


def test_upgrade_and_downgrade_0007(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'countdown.db'}",
        }
    )
    with app.app_context():
        upgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = sa.inspect(db.engine)
        assert "countdown_seconds" not in {
            c["name"] for c in inspector.get_columns("competitions")
        }
        sessions_before = {
            c["name"] for c in inspector.get_columns("practice_sessions")
        }
        assert not {"latest_snapshot", "auto_submitted"} & sessions_before

        upgrade(directory=str(MIGRATIONS_DIR), revision=NEW_REVISION)
        inspector = sa.inspect(db.engine)
        competition_columns = {
            c["name"] for c in inspector.get_columns("competitions")
        }
        session_columns = {
            c["name"] for c in inspector.get_columns("practice_sessions")
        }
        assert "countdown_seconds" in competition_columns
        assert {"latest_snapshot", "auto_submitted"} <= session_columns
        # The checkpoint ledger schema stays unchanged.
        ledger_columns = {
            c["name"] for c in inspector.get_columns("practice_checkpoints")
        }
        assert ledger_columns == {
            "id",
            "session_id",
            "seq",
            "received_at",
            "content_hash",
            "char_count",
            "row_count",
        }

        downgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = sa.inspect(db.engine)
        assert "countdown_seconds" not in {
            c["name"] for c in inspector.get_columns("competitions")
        }
        session_columns = {
            c["name"] for c in inspector.get_columns("practice_sessions")
        }
        assert not {"latest_snapshot", "auto_submitted"} & session_columns
