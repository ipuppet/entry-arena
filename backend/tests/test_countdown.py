"""Competition countdowns and auto-finish once all participants submit."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.extensions import db
from app.models.competition import Competition
from app.models.practice import AnswerSession
from app.services import competition as competition_service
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


def test_countdown_setting_validation_and_per_attempt_deadline_metadata(app, make_user):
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
    assert comp["deadline_at"] is None

    response = alice.put(
        f"/api/competitions/{comp_uuid}", json={"countdown_seconds": 90}
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["competition"]["countdown_seconds"] == 90

    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    started = alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert started["status"] == "running"
    assert started["started_at"] is not None
    # Starting the room does not consume any participant's answering time.
    assert started["deadline_at"] is None

    # The countdown is locked once the room starts, like every other setting.
    locked = alice.put(
        f"/api/competitions/{comp_uuid}", json={"countdown_seconds": 10}
    )
    assert locked.status_code == 409

    response = alice.post(f"/api/competitions/{comp_uuid}/sessions")
    assert response.status_code == 201
    session = response.get_json()["session"]
    assert session["competition"]["countdown_seconds"] == 90
    # Merely creating an attempt does not start its clock either.
    assert session["competition"]["deadline_at"] is None
    assert session["timing_started_at"] is None

    shown = show_practice(alice, session["uuid"])
    deadline = shown["competition"]["deadline_at"]
    assert deadline is not None
    assert (
        _parse_iso(deadline) - _parse_iso(shown["timing_started_at"])
    ) == timedelta(seconds=90)
    # A repeated shown receipt is idempotent and cannot reset the countdown.
    assert show_practice(alice, session["uuid"])["competition"]["deadline_at"] == deadline

    # Untimed rooms are ignored by the deadline ticker; only a participant's
    # finish request can close them automatically.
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
    assert (
        alice.get(f"/api/competitions/{untimed['uuid']}").get_json()["competition"]["status"]
        == "running"
    )


def test_untimed_competition_auto_finishes_after_all_participants_submit(app, make_user):
    alice, bank = _approved_bank(app, make_user)
    bob = app.test_client()
    carol = app.test_client()
    register(bob, "bob")
    register(carol, "carol")
    comp = alice.post(
        "/api/competitions",
        json={"title": "不限时全员赛", "bank_uuid": bank["uuid"]},
    ).get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert comp["countdown_seconds"] == 0
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert carol.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200

    answers = [
        {"seq": 1, "inputs": ["张三", "1250.50"]},
        {"seq": 2, "inputs": ["李四", "0.99"]},
    ]
    bob_session = bob.post(f"/api/competitions/{comp_uuid}/sessions").get_json()[
        "session"
    ]["uuid"]
    show_practice(bob, bob_session)
    assert finish_practice(bob, bob_session, answers).status_code == 200

    # Carol joined but has not started, so she has not submitted: the room
    # stays open for her even though every attempted participant is finished.
    detail = carol.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert detail["status"] == "running"
    assert detail["finished_at"] is None

    carol_session = carol.post(f"/api/competitions/{comp_uuid}/sessions").get_json()[
        "session"
    ]["uuid"]
    show_practice(carol, carol_session)
    assert finish_practice(carol, carol_session, answers).status_code == 200

    detail = alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert detail["status"] == "finished"
    assert detail["finished_at"] is not None
    statuses = {
        row["user"]["username"]: row["status"] for row in detail["leaderboard"]
    }
    assert statuses == {"bob": "finished", "carol": "finished"}


def test_deadline_force_submits_only_the_due_attempt_and_late_start_keeps_full_time(
    app, make_user
):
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

    # Bob begins immediately, then spends all 10 seconds answering.  Alice has
    # joined but is still reading the room; her time must not run down.
    attempt = bob.post(f"/api/competitions/{comp_uuid}/sessions")
    assert attempt.status_code == 201, attempt.get_json()
    session_uuid = attempt.get_json()["session"]["uuid"]
    shown = show_practice(bob, session_uuid)

    # Row 1 is fully confirmed; row 2 is an in-progress draft that has only
    # reached the server through the progress checkpoint.
    # "李" is a non-empty proper prefix of "李四": as the trailing
    # unfinished-correct entry it is outside the scoring scope and is not a
    # wrong cell.  This matches normal finish and the scoring specification.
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
        # The room started 30s ago, but Bob's own countdown began 20s ago.
        origin = utcnow() - timedelta(seconds=20)
        comp_row.started_at = utcnow() - timedelta(seconds=30)
        session_row.timing_started_at = origin
        db.session.commit()
        deadline = session_row.attempt_deadline_at
        assert deadline == origin + timedelta(seconds=10)
        expected_duration_ms = 10000

    # Inside Bob's grace window nothing is forced yet.
    with app.app_context():
        assert competition_service.enforce_due_competitions(
            now=deadline + timedelta(seconds=1)
        ) == []

    # After Bob's grace window only Bob's attempt is finalized; Alice has not
    # started yet and the room remains open for her.
    with app.app_context():
        finished = competition_service.enforce_due_competitions(
            now=deadline + timedelta(seconds=3)
        )
    assert finished == [comp_uuid]
    assert bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["status"] == "running"

    with app.app_context():
        row = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        assert row.status == "finished"
        assert row.auto_submitted is True
        assert row.duration_ms == expected_duration_ms
        assert row.correct_cells == 2
        assert row.wrong_cells == 0
        assert row.total_cells == 4
        assert row.counted_cells == 2
        assert row.accuracy == 1.0
        assert row.completed_cells == 2
        assert row.completion_rate == 0.5
        # The two completed correct cells are below the default 80%
        # completion threshold, so the effective score is still gated to 0.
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
    assert detail["answers"][1]["fields_in_scope"] == [False, False]
    bob_row = next(
        p
        for p in bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["leaderboard"]
        if p["user"]["username"] == "bob"
    )
    assert bob_row["status"] == "finished"
    assert bob_row["score"] == 0
    assert bob_row["correct_cells"] == 2
    assert bob_row["total_cells"] == 4

    # Bob cannot add progress after his own deadline; retrying his finish is
    # idempotent and cannot replace the forced result with a late payload.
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

    # Alice may now begin late and still receives her full 10 seconds measured
    # from her own shown receipt, not from the host's earlier start button.
    alice_attempt = alice.post(f"/api/competitions/{comp_uuid}/sessions")
    assert alice_attempt.status_code == 201, alice_attempt.get_json()
    alice_session = alice_attempt.get_json()["session"]
    alice_shown = show_practice(alice, alice_session["uuid"])
    alice_deadline = _parse_iso(alice_shown["competition"]["deadline_at"])
    assert alice_deadline - _parse_iso(alice_shown["timing_started_at"]) == timedelta(seconds=10)
    assert alice_deadline > deadline + timedelta(seconds=3)

    response = finish_practice(
        alice,
        alice_session["uuid"],
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", "0.99"]},
        ],
    )
    assert response.status_code == 200, response.get_json()
    competition = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert competition["status"] == "finished"
    assert competition["finished_at"] is not None
    bob_row = next(p for p in competition["leaderboard"] if p["user"]["username"] == "bob")
    assert bob_row["status"] == "finished"
    assert bob_row["score"] == 0


def test_finish_within_grace_is_capped_at_the_attempts_own_countdown(app, make_user):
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
        # Bob began 11 seconds ago: his 10s deadline passed 1s ago, still
        # inside the grace window.  The room has been running much longer.
        origin = utcnow() - timedelta(seconds=11)
        comp_row.started_at = utcnow() - timedelta(seconds=60)
        session_row.timing_started_at = origin
        db.session.commit()
        attempt_deadline = origin + timedelta(seconds=10)
        assert session_row.attempt_deadline_at == attempt_deadline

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

    # Bob was the only participant, so completing his attempt closes the room
    # without waiting for his grace window or overwriting his normal finish.
    competition = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert competition["status"] == "finished"
    assert competition["finished_at"] is not None
    assert competition["deadline_at"] is None
    with app.app_context():
        assert competition_service.enforce_due_competitions(
            now=attempt_deadline + timedelta(seconds=3)
        ) == []
    detail = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    bob_row = next(p for p in detail["leaderboard"] if p["user"]["username"] == "bob")
    assert bob_row["status"] == "finished"
    assert bob_row["score"] == result["score"]
