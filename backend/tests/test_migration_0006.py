"""Migration 0006 adds server timing columns and the checkpoint ledger."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from flask_migrate import downgrade, upgrade

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
OLD_REVISION = "0005_composite_score"
NEW_REVISION = "0006_server_timing_checkpoints"


def test_upgrade_and_downgrade_0006(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'legacy.db'}",
        }
    )
    with app.app_context():
        upgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        before = {column["name"] for column in sa.inspect(db.engine).get_columns("practice_sessions")}
        assert "timing_started_at" not in before
        assert "practice_checkpoints" not in sa.inspect(db.engine).get_table_names()

        upgrade(directory=str(MIGRATIONS_DIR), revision=NEW_REVISION)
        inspector = sa.inspect(db.engine)
        columns = {column["name"] for column in inspector.get_columns("practice_sessions")}
        assert {"timing_started_at", "checkpoint_seq", "checkpoint_hash"} <= columns
        assert "practice_checkpoints" in inspector.get_table_names()
        ledger_columns = {
            column["name"]
            for column in inspector.get_columns("practice_checkpoints")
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
        indexes = {index["name"] for index in inspector.get_indexes("practice_checkpoints")}
        assert "ix_practice_checkpoints_session_id" in indexes
        assert "ix_practice_checkpoints_session_received" in indexes
        unique = inspector.get_unique_constraints("practice_checkpoints")
        assert {tuple(item["column_names"]) for item in unique} == {("session_id", "seq")}

        downgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        inspector = sa.inspect(db.engine)
        assert "practice_checkpoints" not in inspector.get_table_names()
        after = {column["name"] for column in inspector.get_columns("practice_sessions")}
        assert not {"timing_started_at", "checkpoint_seq", "checkpoint_hash"} & after
