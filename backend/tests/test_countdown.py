"""Timed competitions: countdown settings, grace finish and force-submit."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.extensions import db
from app.models.competition import Competition
from app.models.practice import AnswerSession
from app.services import competition_service
from app.utils import utcnow

from tests.conftest import (
    create_bank,
    finish_practice,
    login_as,
    register,
    show_practice,
)


COLUMNS = [{"header": "姓名"}, {"header": "金额"}]
ROWS = [["张三", "1250.50"], ["李四", "0.99"]]


def _approved_bank(app, make_user):
    make_user("alice")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bank = create_bank(alice, columns=COLUMNS, rows=ROWS)
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    ).status_code == 200
    assert admin.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": True},
    ).status_code == 200
    return alice, bank


def _parse_iso(value):
    return datetime.fromisoformat(value.replace("Z", ""))


def test_countdown_setting_validation_and_deadline_metadata(app, make_user):
    alice, bank = _approved_bank(app, make_user)
    base = {"title": "限时赛", "bank_uuid": bank["uuid"]}

    for bad in (-1, 86401, "60", 1.5, True):
        response = alice.post(
            "/api/competitions", json={**base, "countdown_seconds": bad}
        )
        assert response.status_code == 400, (bad, response.get_json())
        assert response.get_json()["error"]["code"] == "VALIDATION_ERROR"

    response = alice.post(
        "/api/competitions", json={**base, "countdown_seconds": 120}
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert comp["countdown_seconds"] == 120
    # The countdown starts when the host starts the room, not at creation.
    assert comp["deadline_at"] is None

    response = alice.put(
        f"/api/competitions/{comp_uuid}", json={"countdown_seconds": 90}
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["competition"]["countdown_seconds"] == 90
    assert response.get_json()["competition"]["deadline_at"] is None

    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    started = alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert started["status"] == "running"
    assert started["deadline_at"] is not None
    assert (_parse_iso(started["deadline_at"]) - _parse_iso(started["started_at"])) == timedelta(seconds=90)

    # The countdown is locked once the room starts, like every other setting.
    locked = alice.put(
        f"/api/competitions/{comp_uuid}", json={"countdown_seconds": 10}
    )
    assert locked.status_code == 409

    response = alice.post(f"/api/competitions/{comp_uuid}/sessions")
    assert response.status_code == 201
    session = response.get_json()["session"]
    assert session["competition"]["countdown_seconds"] == 90
    assert session["competition"]["deadline_at"] == started["deadline_at"]

    # Untimed rooms keep the old manual-finish behavior and are ignored by the ticker.
    untimed = alice.post(
        "/api/competitions", json={"title": "不限时", "bank_uuid": bank["uuid"]}
    ).get_json()["competition"]
    assert untimed["countdown_seconds"] == 0
    assert untimed["deadline_at"] is None
    assert alice.post(f"/api/competitions/{untimed['uuid']}/publish").status_code == 200
    assert alice.post(f"/api/competitions/{untimed['uuid']}/join").status_code == 200
    assert alice.post(f"/api/competitions/{untimed['uuid']}/start").status_code == 200
    with app.app_context():
        ticked = competition_service.enforce_due_competitions(
            now=utcnow() + timedelta(days=30)
        )
    assert comp_uuid in ticked
    assert untimed["uuid"] not in ticked
    assert alice.get(f"/api/competitions/{untimed['uuid']}").get_json()["competition"]["status"] == "running"


def test_deadline_force_submits_latest_confirmed_progress(app, make_user):
    alice, bank = _approved_bank(app, make_user)
    bob = app.test_client()
    register(bob, "bob")
    comp = alice.post(
        "/api/competitions",
        json={"title": "十秒赛", "bank_uuid": bank["uuid"], "countdown_seconds": 10},
    ).get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    attempt = bob.post(f"/api/competitions/{comp_uuid}/sessions")
    assert attempt.status_code == 201, attempt.get_json()
    session_uuid = attempt.get_json()["session"]["uuid"]
    shown = show_practice(bob, session_uuid)

    # Row 1 is fully confirmed; row 2 is an in-progress draft that has only
    # reached the server through the progress checkpoint.
    checkpoint = {
        "seq": shown["checkpoint_seq"] + 1,
        "prev_hash": shown["checkpoint_hash"],
        "snapshot": {
            "entries": [
                {
                    "seq": 1,
                    "inputs": ["张三", "1250.50"],
                    "elapsed_ms": 1000,
                }
            ],
            "draft": {"seq": 2, "inputs": ["李", ""]},
        },
    }
    response = bob.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints", json=checkpoint
    )
    assert response.status_code == 200, response.get_json()
    ack = response.get_json()["ack"]

    with app.app_context():
        comp_row = db.session.query(Competition).filter_by(uuid=comp_uuid).one()
        session_row = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        # Move the room start (and the authoritative timing origin) 11s into the
        # past so its 10s deadline is now 1s ago, still inside the 2s grace.
        origin = utcnow() - timedelta(seconds=11)
        comp_row.started_at = origin
        session_row.timing_started_at = origin
        db.session.commit()
        deadline = comp_row.deadline_at
        assert deadline is not None
        expected_duration_ms = 10000

    # Still inside the grace window: nothing has been forced yet, and a
    # participant who has not started cannot begin an attempt after the deadline.
    with app.app_context():
        assert competition_service.enforce_due_competitions(
            now=deadline + timedelta(seconds=1)
        ) == []
    late_start = alice.post(f"/api/competitions/{comp_uuid}/sessions")
    assert late_start.status_code == 409
    assert late_start.get_json()["error"]["code"] == "COMPETITION_FINISHED"
    assert bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["status"] == "running"

    with app.app_context():
        finished = competition_service.enforce_due_competitions(
            now=deadline + timedelta(seconds=3)
        )
    assert finished == [comp_uuid]

    with app.app_context():
        row = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        assert row.status == "finished"
        assert row.auto_submitted is True
        assert row.duration_ms == expected_duration_ms
        # Cell matches are exact: row 1 gives 2 correct cells; the draft's
        # non-blank "李" is the 3rd in-scope cell and is wrong.  Its blank
        # amount is trailing/unfinished and stays outside the accuracy denominator.
        assert row.correct_cells == 2
        assert row.wrong_cells == 1
        assert row.total_cells == 4
        assert row.counted_cells == 3
        assert row.accuracy == 0.6667
        # This room uses the default 80% completion threshold. Only 3 of 4
        # cells contain non-whitespace input, so the effective score is gated.
        assert row.completed_cells == 3
        assert row.completion_rate == 0.75
        assert row.min_completion_rate == 0.8
        assert row.thresholds_met is False
        assert row.score == 0
        assert row.raw_score > 0
        assert row.checkpoint_seq == ack["seq"] + 1
        assert row.checkpoint_hash != ack["hash"]

    detail = bob.get(f"/api/practice/sessions/{session_uuid}").get_json()["session"]
    assert detail["auto_submitted"] is True
    assert detail["status"] == "finished"
    assert detail["answers"][0]["input_values"] == ["张三", "1250.50"]
    assert detail["answers"][1]["input_values"] == ["李", ""]

    competition = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert competition["status"] == "finished"
    assert competition["finished_at"] == competition["deadline_at"]
    bob_row = next(p for p in competition["leaderboard"] if p["user"]["username"] == "bob")
    assert bob_row["status"] == "finished"
    assert bob_row["rank"] == 1
    assert bob_row["correct_cells"] == 2
    assert bob_row["total_cells"] == 4

    # Late progress is rejected, and a retried finish is the same idempotent
    # result rather than a rescore with different answers.
    late_checkpoint = bob.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json={
            "seq": ack["seq"] + 2,
            "prev_hash": ack["hash"],
            "snapshot": {"entries": [], "draft": None},
        },
    )
    assert late_checkpoint.status_code == 409
    retried = finish_practice(bob, session_uuid, [])
    assert retried.status_code == 200, retried.get_json()
    retried_session = retried.get_json()["session"]
    assert retried_session["auto_submitted"] is True
    assert retried_session["checkpoint_hash"] == detail["checkpoint_hash"]
    assert retried_session["total_cells"] == 4


def test_finish_within_grace_is_scored_with_duration_capped_at_deadline(app, make_user):
    alice, bank = _approved_bank(app, make_user)
    bob = app.test_client()
    register(bob, "bob")
    comp = alice.post(
        "/api/competitions",
        json={"title": "宽限赛", "bank_uuid": bank["uuid"], "countdown_seconds": 10},
    ).get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    session_uuid = bob.post(f"/api/competitions/{comp_uuid}/sessions").get_json()["session"]["uuid"]
    show_practice(bob, session_uuid)

    with app.app_context():
        comp_row = db.session.query(Competition).filter_by(uuid=comp_uuid).one()
        session_row = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        # The room began 11 seconds ago: its 10s deadline passed 1s ago, still
        # inside the 2s grace window.  Timing began at the room start too.
        origin = utcnow() - timedelta(seconds=11)
        comp_row.started_at = origin
        session_row.timing_started_at = origin
        db.session.commit()

    response = finish_practice(
        bob,
        session_uuid,
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", "0.99"]},
        ],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert result["status"] == "finished"
    assert result["auto_submitted"] is False
    assert result["duration_ms"] == 10000
    assert result["correct_cells"] == 4
    assert result["thresholds_met"] is True

    # The room is still running until the grace window closes, then the ticker
    # closes it without touching the already-finished attempt.
    with app.app_context():
        deadline = (
            db.session.query(Competition).filter_by(uuid=comp_uuid).one().deadline_at
        )
    with app.app_context():
        assert competition_service.enforce_due_competitions(
            now=deadline + timedelta(seconds=3)
        ) == [comp_uuid]
    competition = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert competition["status"] == "finished"
    assert competition["finished_at"] == competition["deadline_at"]
    bob_row = next(p for p in competition["leaderboard"] if p["user"]["username"] == "bob")
    assert bob_row["status"] == "finished"
    assert bob_row["score"] == result["score"]
