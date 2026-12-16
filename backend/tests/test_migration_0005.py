"""Migration 0005 backfills finished attempts/participants onto the composite scale."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from flask_migrate import upgrade

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
OLD_REVISION = "0004_profile_and_private_defaults"
NEW_REVISION = "0005_composite_score"
NOW = "2026-01-01 00:00:00"


def _insert_legacy_rows(conn):
    conn.execute(
        sa.text(
            "INSERT INTO users (id, uuid, username, password_hash, nickname, branch, role, "
            "is_active, session_version, show_error_hints, created_at, updated_at, "
            "allow_answer_revision) VALUES (1, 'user1', 'alice', 'x', 'Alice', '支行', "
            "'user', 1, 0, 1, :now, :now, 1)"
        ),
        {"now": NOW},
    )
    conn.execute(
        sa.text(
            "INSERT INTO competitions (id, uuid, title, description, creator_id, bank_id, "
            "bank_name, columns, status, join_code, min_speed_cpm, min_accuracy, "
            "created_at, updated_at, visibility) VALUES (1, 'comp1', '旧比赛', '', 1, NULL, "
            "'旧题库', '[\"c\"]', 'finished', 'ABC123', 100, 0.0, :now, :now, 'public')"
        ),
        {"now": NOW},
    )

    session_sql = sa.text(
        "INSERT INTO practice_sessions (id, uuid, user_id, bank_id, bank_name, columns, "
        "competition_id, min_speed_cpm, min_accuracy, total_count, answered_count, "
        "correct_count, wrong_count, score, raw_score, accuracy, speed_cpm, total_chars, "
        "threshold_met, duration_ms, status, started_at, finished_at, created_at) VALUES "
        "(:id, :uuid, 1, NULL, '旧题库', '[\"c\"]', :competition_id, :min_speed, "
        ":min_accuracy, :total_count, 0, 0, 0, :legacy_score, :legacy_score, 0.0, 0, 0, 1, "
        ":duration_ms, :status, :now, :finished_at, :now)"
    )
    sessions = (
        # practice: 3 in-scope cells, 2 correct, typed 27 chars / 181 weighted units in 60s
        dict(
            id=1, uuid="sess1", competition_id=None, min_speed=None, min_accuracy=None,
            total_count=3, legacy_score=-2.7, duration_ms=60000, status="finished",
            finished_at=NOW,
        ),
        # competition attempt below the 100 chars/min threshold
        dict(
            id=2, uuid="sess2", competition_id=1, min_speed=100, min_accuracy=0.0,
            total_count=3, legacy_score=5.5, duration_ms=60000, status="finished",
            finished_at=NOW,
        ),
        # still in progress: must stay untouched
        dict(
            id=3, uuid="sess3", competition_id=None, min_speed=None, min_accuracy=None,
            total_count=1, legacy_score=0.0, duration_ms=0, status="in_progress",
            finished_at=None,
        ),
        # practice with a trailing unsubmitted row excluded from accuracy
        dict(
            id=4, uuid="sess4", competition_id=None, min_speed=None, min_accuracy=None,
            total_count=2, legacy_score=-1.1, duration_ms=30000, status="finished",
            finished_at=NOW,
        ),
    )
    for session in sessions:
        params = dict(session, now=NOW)
        params["uuid"] = params["uuid"].ljust(32, "0")
        conn.execute(session_sql, params)

    answer_sql = sa.text(
        "INSERT INTO practice_answers (session_id, seq, target_values, input_values, "
        "created_at) VALUES (:session_id, :seq, :targets, :inputs, :now)"
    )
    for session_id in (1, 2):
        for seq, targets, inputs in (
            (1, '["11010119900307651X"]', '["11010119900307651X"]'),
            (2, '["张三"]', '["张二"]'),
            (3, '["1250.50"]', '["1250.50"]'),
        ):
            conn.execute(
                answer_sql,
                {
                    "session_id": session_id,
                    "seq": seq,
                    "targets": targets,
                    "inputs": inputs,
                    "now": NOW,
                },
            )
    # Session 3 has an untouched row (not submitted yet).
    conn.execute(
        answer_sql,
        {"session_id": 3, "seq": 1, "targets": '["123"]', "inputs": None, "now": NOW},
    )
    # Session 4: one answered cell followed by an unanswered row.
    conn.execute(
        answer_sql,
        {"session_id": 4, "seq": 1, "targets": '["123"]', "inputs": '["123"]', "now": NOW},
    )
    conn.execute(
        answer_sql,
        {"session_id": 4, "seq": 2, "targets": '["456"]', "inputs": None, "now": NOW},
    )

    conn.execute(
        sa.text(
            "INSERT INTO competition_participants (id, competition_id, user_id, session_id, "
            "status, score, raw_score, speed_cpm, accuracy, duration_ms, answered_count, "
            "correct_count, total_count, joined_at, finished_at) VALUES (1, 1, 1, 2, "
            "'finished', 5.5, 5.5, 16, 0.5, 60000, 3, 2, 3, :now, :now)"
        ),
        {"now": NOW},
    )


def _session_row(conn, session_id):
    return conn.execute(
        sa.text("SELECT * FROM practice_sessions WHERE id = :id"), {"id": session_id}
    ).mappings().one()


def test_upgrade_recomputes_finished_attempts_and_participants(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'legacy.db'}",
        }
    )
    with app.app_context():
        upgrade(directory=str(MIGRATIONS_DIR), revision=OLD_REVISION)
        with db.engine.begin() as conn:
            _insert_legacy_rows(conn)

        upgrade(directory=str(MIGRATIONS_DIR), revision=NEW_REVISION)

        with db.engine.connect() as conn:
            practice = _session_row(conn, 1)
            assert practice["accuracy"] == 0.6667
            assert practice["answered_count"] == 3
            assert practice["correct_count"] == 2
            assert practice["wrong_count"] == 1
            assert practice["speed_cpm"] == 27
            assert practice["total_chars"] == 27
            assert practice["weighted_speed_cpm"] == 181.0
            assert practice["speed_factor"] == 0.2025
            assert practice["accuracy_factor"] == 0.1667
            assert practice["raw_score"] == 3.4
            assert practice["score"] == 3.4
            assert bool(practice["threshold_met"]) is True

            gated = _session_row(conn, 2)
            # Below the 100 chars/min gate: raw composite kept, effective zeroed.
            assert gated["accuracy"] == 0.6667
            assert gated["speed_cpm"] == 27
            assert gated["weighted_speed_cpm"] == 181.0
            assert gated["speed_factor"] == 0.2025
            assert gated["accuracy_factor"] == 0.1667
            assert gated["raw_score"] == 3.4
            assert gated["score"] == 0.0
            assert bool(gated["threshold_met"]) is False

            in_progress = _session_row(conn, 3)
            assert in_progress["score"] == 0.0
            assert in_progress["raw_score"] == 0.0
            assert in_progress["weighted_speed_cpm"] == 0.0
            assert in_progress["speed_factor"] == 0.0
            assert in_progress["accuracy_factor"] == 0.0
            assert in_progress["answered_count"] == 0

            trailing = _session_row(conn, 4)
            # Only the first row is in scope; the blank trailing row is not wrong.
            assert trailing["answered_count"] == 1
            assert trailing["correct_count"] == 1
            assert trailing["wrong_count"] == 0
            assert trailing["accuracy"] == 1.0
            assert trailing["speed_cpm"] == 6
            assert trailing["weighted_speed_cpm"] == 36.0
            assert trailing["speed_factor"] == 0.044
            assert trailing["accuracy_factor"] == 1.0
            assert trailing["raw_score"] == 4.4
            assert trailing["score"] == 4.4

            participant = conn.execute(
                sa.text("SELECT * FROM competition_participants WHERE id = 1")
            ).mappings().one()
            assert participant["score"] == 0.0
            assert participant["raw_score"] == 3.4
            assert participant["accuracy"] == 0.6667
            assert participant["speed_cpm"] == 27
            assert participant["weighted_speed_cpm"] == 181.0
            assert participant["speed_factor"] == 0.2025
            assert participant["accuracy_factor"] == 0.1667
            assert participant["duration_ms"] == 60000
            assert participant["answered_count"] == 3
            assert participant["correct_count"] == 2
            assert participant["total_count"] == 3
