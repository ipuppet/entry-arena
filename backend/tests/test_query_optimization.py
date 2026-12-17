"""Query-shape regressions for list/detail endpoints.

Locks in the performance fixes from the schema review:

* list endpoints stop hydrating whole collections (questions / participants)
  just to read a count, via correlated COUNT column properties;
* participant scoring fields are mirrored through one helper;
* list/detail endpoints do not emit per-row SELECTs for creator/owner/user
  relationships (batched selectin loading instead).
"""

from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import event

from app.extensions import db
from tests.conftest import create_bank, login_as, register


@contextmanager
def record_queries():
    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", _capture)
    try:
        yield statements
    finally:
        event.remove(db.engine, "before_cursor_execute", _capture)


def _approved_set(app, make_user):
    make_user("alice")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bank = create_bank(alice, columns=[{"header": "姓名"}], rows=[["张三"]])
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    ).status_code == 200
    assert admin.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": True},
    ).status_code == 200
    return alice, bank


def _publish(alice, bank, title):
    response = alice.post(
        "/api/competitions", json={"title": title, "bank_uuid": bank["uuid"]}
    )
    assert response.status_code == 201, response.get_json()
    comp_uuid = response.get_json()["competition"]["uuid"]
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    return comp_uuid


def test_bank_list_counts_without_hydrating_questions(app, make_user):
    make_user("alice")
    alice = login_as(app, "alice")
    bank = create_bank(
        alice,
        columns=[{"header": "姓名"}, {"header": "金额"}],
        rows=[["张三", "10"], ["李四", "20"], ["王五", "30"]],
        name="计数题库",
    )
    assert bank["question_count"] == 3

    with app.app_context():
        with record_queries() as statements:
            response = alice.get("/api/banks?scope=all")
        assert response.status_code == 200
        assert response.get_json()["items"][0]["question_count"] == 3

    # The list response may embed a correlated COUNT subquery, but must not
    # load question rows (id/seq/values columns) as an entity or selectin.
    assert not any("questions.values" in sql for sql in statements)
    assert not any("questions.seq" in sql for sql in statements)

    # Replacing questions refreshes the count without a stale cached property.
    updated = alice.put(
        f"/api/banks/{bank['uuid']}/questions",
        json={
            "columns": bank["columns"],
            "questions": [{"values": ["新题", "99"]}],
        },
    )
    assert updated.status_code == 200, updated.get_json()
    assert updated.get_json()["bank"]["question_count"] == 1

    # The detail endpoint still loads the full question rows.
    detail = alice.get(f"/api/banks/{bank['uuid']}")
    assert detail.status_code == 200
    assert detail.get_json()["bank"]["questions"][0]["values"] == ["新题", "99"]


def test_competition_list_query_count_is_flat(app, make_user):
    alice, bank = _approved_set(app, make_user)
    bob = app.test_client()
    register(bob, "bob")

    first = _publish(alice, bank, "比赛-1")
    assert bob.post(f"/api/competitions/{first}/join").status_code == 200

    with app.app_context():
        with record_queries() as single:
            response = bob.get("/api/competitions?scope=all")
        assert response.status_code == 200
        assert response.get_json()["pagination"]["total"] == 1
        item = response.get_json()["items"][0]
        assert item["participant_count"] == 1
        assert item["my_participant"]["status"] == "joined"
        assert item["creator"]["username"] == "alice"

    for index in range(2, 6):
        comp_uuid = _publish(alice, bank, f"比赛-{index}")
        assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200

    with app.app_context():
        with record_queries() as several:
            response = bob.get("/api/competitions?scope=all")
        assert response.status_code == 200
        result = response.get_json()
        assert result["pagination"]["total"] == 5
        assert all(row["my_participant"] for row in result["items"])
        assert all(row["participant_count"] == 1 for row in result["items"])

    # Page-size-independent query count: no per-competition participant or
    # creator SELECTs.
    assert len(several) <= len(single) + 2


def _started_competition(app, make_user, alice, bank, title, names):
    """Publish a competition, join ``alice`` plus ``names``, start attempts."""
    comp_uuid = _publish(alice, bank, title)
    assert alice.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    clients = [alice]
    for name in names:
        make_user(name)
        client = login_as(app, name)
        assert client.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
        clients.append(client)
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    for client in clients:
        response = client.post(f"/api/competitions/{comp_uuid}/sessions")
        assert response.status_code == 201, response.get_json()
    return comp_uuid


def test_leaderboard_detail_query_count_is_flat(app, make_user):
    alice, bank = _approved_set(app, make_user)
    small = _started_competition(
        app, make_user, alice, bank, "排行榜小", ["p001", "p002"]
    )
    large = _started_competition(
        app, make_user, alice, bank, "排行榜大", ["q001", "q002", "q003", "q004"]
    )

    with app.app_context():
        with record_queries() as few:
            response = alice.get(f"/api/competitions/{small}")
        assert response.status_code == 200
        assert len(response.get_json()["competition"]["leaderboard"]) == 3

    with app.app_context():
        with record_queries() as many:
            response = alice.get(f"/api/competitions/{large}")
        assert response.status_code == 200
        leaderboard = response.get_json()["competition"]["leaderboard"]
        assert len(leaderboard) == 5
        assert all(row["user"]["uuid"] for row in leaderboard)
        # Participants that started an attempt have a non-null session_id; the
        # leaderboard must not hydrate those sessions one query at a time.
        assert all(row["session_uuid"] for row in leaderboard)

    # Two extra participants must not add per-participant user/session SELECTs.
    assert len(many) <= len(few) + 2


def test_copy_scoring_from_session_mirrors_every_scoring_field(app, make_user):
    make_user("alice")
    with app.app_context():
        from app.models.competition import (
            PARTICIPANT_SCORING_FIELDS,
            CompetitionParticipant,
        )
        from app.models.practice import AnswerSession

        session = AnswerSession()
        expected = {
            "score": 12.5,
            "raw_score": 14.1,
            "speed_cpm": 15,
            "accuracy": 0.75,
            "weighted_speed_cpm": 122.0,
            "speed_factor": 0.1414,
            "accuracy_factor": 0.335,
            "duration_ms": 60000,
            "counted_cells": 4,
            "completed_cells": 4,
            "correct_cells": 3,
            "total_cells": 4,
            "completion_rate": 1.0,
        }
        assert set(expected) == set(PARTICIPANT_SCORING_FIELDS)
        for name, value in expected.items():
            setattr(session, name, value)
        session.finished_at = None

        participant = CompetitionParticipant()
        participant.copy_scoring_from_session(session)
        for name, value in expected.items():
            assert getattr(participant, name) == value
