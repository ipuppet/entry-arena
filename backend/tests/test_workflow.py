"""End-to-end backend flows for banks, practice and competitions."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.extensions import db
from app.models.practice import SessionQuestion, SessionCheckpoint, AnswerSession
from app.models.user import User
from app.utils import utcnow

from tests.conftest import (
    create_bank,
    finish_practice,
    login_as,
    register,
    show_practice,
)


COLUMNS = [
    {"header": "姓名"},
    {"header": "证件号码"},
    {"header": "账号"},
    {"header": "金额"},
]
ROWS = [
    ["张三", "11010119900307651X", "000123", "1250.50"],
    ["李四", "001234567890123456", "62220001", "0.99"],
]


def _approved_bank(app, make_user, *, as_set=False):
    make_user("alice")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bank = create_bank(alice, columns=COLUMNS, rows=ROWS)
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    response = admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    )
    assert response.status_code == 200, response.get_json()
    if as_set:
        response = admin.patch(
            f"/api/admin/banks/{bank['uuid']}/competition-set",
            json={"is_competition_set": True},
        )
        assert response.status_code == 200, response.get_json()
    return alice, admin, bank


def _keys(bank):
    return {column["header"]: column["key"] for column in bank["columns"]}


def _age_session(app, session_uuid, milliseconds):
    """Move both creation and authoritative timing origin back in the DB."""
    with app.app_context():
        session = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        aged = utcnow() - timedelta(milliseconds=milliseconds)
        session.started_at = aged
        session.timing_started_at = aged
        db.session.commit()


def test_bank_columns_review_and_strict_payloads(app, make_user):
    make_user("alice")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bob = app.test_client()
    register(bob, "bob")

    assert alice.post("/api/banks", json={"name": "无列题库"}).status_code == 400
    response = alice.post(
        "/api/banks",
        json={
            "name": "测试题库",
            "visibility": "public",
            "columns": [{"header": "姓名"}, {"header": "金额"}],
        },
    )
    assert response.status_code == 201
    bank = response.get_json()["bank"]
    assert all(column["key"].startswith("col_") for column in bank["columns"])

    url = f"/api/banks/{bank['uuid']}/questions"
    payload = {"columns": bank["columns"], "questions": [{"values": ["张三", "10"]}]}
    assert alice.put(url, json={"questions": payload["questions"]}).status_code == 400
    assert alice.put(
        url, json={"columns": payload["columns"], "questions": [["张三", "10"]]}
    ).status_code == 400
    assert alice.put(url, json=payload).status_code == 200

    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert bob.get(f"/api/banks/{bank['uuid']}").status_code == 404
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "reject"}
    ).status_code == 400
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review",
        json={"action": "reject", "reason": "内容需修改"},
    ).status_code == 200
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    ).status_code == 200
    assert admin.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": True},
    ).status_code == 200

    available = bob.get("/api/banks?scope=available").get_json()["items"]
    assert [item["uuid"] for item in available] == [bank["uuid"]]
    visible_to_bob = bob.get("/api/banks?scope=all").get_json()["items"]
    assert [item["uuid"] for item in visible_to_bob] == [bank["uuid"]]
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"], "preview": True}
    ).status_code == 200

    # Visibility is an owner setting that does not re-open content review.
    assert bob.put(
        f"/api/banks/{bank['uuid']}", json={"visibility": "private"}
    ).status_code == 403
    response = alice.put(f"/api/banks/{bank['uuid']}", json={"visibility": "private"})
    assert response.status_code == 200, response.get_json()
    hidden = response.get_json()["bank"]
    assert hidden["visibility"] == "private"
    assert hidden["status"] == "approved"
    assert hidden["is_competition_set"] is False
    assert bob.get("/api/banks?scope=available").get_json()["items"] == []
    assert bob.get("/api/banks?scope=all").get_json()["items"] == []
    assert bob.get(f"/api/banks/{bank['uuid']}").status_code == 404
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"], "preview": True}
    ).status_code == 404
    assert alice.get("/api/banks?scope=all").get_json()["items"][0]["visibility"] == "private"

    response = alice.put(f"/api/banks/{bank['uuid']}", json={"visibility": "public"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["bank"]["status"] == "approved"
    assert [item["uuid"] for item in bob.get("/api/banks?scope=available").get_json()["items"]] == [
        bank["uuid"]
    ]
    assert [item["uuid"] for item in bob.get("/api/banks?scope=all").get_json()["items"]] == [
        bank["uuid"]
    ]
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"], "preview": True}
    ).status_code == 200

    # Content remains locked after approval even when visibility is included.
    assert alice.put(
        f"/api/banks/{bank['uuid']}",
        json={"name": "不应被修改", "visibility": "private"},
    ).status_code == 409
    assert alice.put(
        f"/api/banks/{bank['uuid']}/questions", json=payload
    ).status_code == 409


def test_practice_columns_scoring_and_history_snapshot(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    bob = app.test_client()
    register(bob, "bob")

    response = bob.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
    assert response.status_code == 201
    assert len(response.get_json()["columns"]) == 4
    assert all(len(question["values"]) == 4 for question in response.get_json()["questions"])

    keys = _keys(bank)
    response = bob.post(
        "/api/practice/sessions",
        json={
            "bank_uuid": bank["uuid"],
            "column_keys": [keys["金额"], keys["姓名"]],
        },
    )
    assert response.status_code == 201
    started = response.get_json()
    assert [column["header"] for column in started["columns"]] == ["姓名", "金额"]
    assert [question["values"] for question in started["questions"]] == [
        ["张三", "1250.50"],
        ["李四", "0.99"],
    ]

    session_uuid = started["session"]["uuid"]
    _age_session(app, session_uuid, 60000)
    response = finish_practice(
        bob,
        session_uuid,
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", "1.00"]},
        ],
    )
    assert response.status_code == 200
    session = response.get_json()["session"]
    # Scoring is the whole-attempt net correct-work score.  Correctness is
    # judged per cell: row 1 contributes 2 correct cells, row 2 contributes 1
    # correct and 1 wrong cell (3/4). Only correct cells earn weight units:
    # 张三=28, 1250.50=42, 李四=28; the wrong "1.00" contributes 0.
    assert session["correct_cells"] == 3
    assert session["wrong_cells"] == 1
    assert session["counted_cells"] == 4
    assert session["total_cells"] == 4
    assert session["score"] == 11.5
    assert session["raw_score"] == 11.5
    assert session["accuracy"] == 0.75
    assert session["accuracy_factor"] == 0.335
    assert session["total_chars"] == 11
    assert session["speed_cpm"] == 11
    # The measured duration includes a few milliseconds of test-client
    # overhead around the nominal 60s aging, so allow rounding noise only.
    assert session["weighted_speed_cpm"] == pytest.approx(98.0, rel=0.01)
    assert session["speed_factor"] == pytest.approx(0.1153, rel=0.01)
    assert [answer["fields_correct"] for answer in session["answers"]] == [
        [True, True],
        [True, False],
    ]
    assert all(
        "field_points" not in answer and "earned_points" not in answer
        for answer in session["answers"]
    )
    assert [answer["fields_in_scope"] for answer in session["answers"]] == [
        [True, True],
        [True, True],
    ]
    assert "is_correct" not in session["answers"][0]

    assert alice.delete(f"/api/banks/{bank['uuid']}").status_code == 200
    detail = bob.get(f"/api/practice/sessions/{session_uuid}").get_json()["session"]
    assert detail["bank_uuid"] is None
    assert detail["bank_name"] == "测试题库"
    assert [column["header"] for column in detail["columns"]] == ["姓名", "金额"]
    assert detail["answers"][0]["target_values"] == ["张三", "1250.50"]
    history = bob.get("/api/practice/sessions?status=finished").get_json()
    assert history["pagination"]["total"] == 1
    assert history["items"][0]["uuid"] == session_uuid


def test_competition_columns_thresholds_and_leaderboard(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    bob = app.test_client()
    register(bob, "bob")
    keys = _keys(bank)

    response = alice.post(
        "/api/competitions",
        json={
            "title": "月度比赛",
            "bank_uuid": bank["uuid"],
            "min_speed_cpm": 10,
            "min_accuracy": 0.9,
            "column_keys": [keys["姓名"], keys["金额"]],
        },
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert [column["header"] for column in comp["columns"]] == ["姓名", "金额"]

    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    published = alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    assert published["participant_count"] == 0
    assert published["my_participant"] is None
    assert bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["join_code"] is None
    joined = bob.post(f"/api/competitions/{comp_uuid}/join")
    assert joined.status_code == 200, joined.get_json()
    # The creator is a host by default; they must join explicitly to compete.
    joined_creator = alice.post(f"/api/competitions/{comp_uuid}/join")
    assert joined_creator.status_code == 200, joined_creator.get_json()
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200

    response = bob.post(f"/api/competitions/{comp_uuid}/sessions")
    assert response.status_code == 201
    bob_started = response.get_json()
    assert [question["values"] for question in bob_started["questions"]] == [
        ["张三", "1250.50"],
        ["李四", "0.99"],
    ]
    _age_session(app, bob_started["session"]["uuid"], 60000)
    response = finish_practice(
        bob,
        bob_started["session"]["uuid"],
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", "0.99"]},
        ],
    )
    bob_result = response.get_json()["session"]
    assert bob_result["total_chars"] == 15
    assert bob_result["speed_cpm"] == 15
    assert bob_result["thresholds_met"] is True
    assert bob_result["correct_cells"] == 4
    # Correct weight units: "张三"=28, "1250.50"=42, "李四"=28, "0.99"=24.
    assert bob_result["weighted_speed_cpm"] == pytest.approx(122.0, rel=0.01)
    assert bob_result["speed_factor"] == pytest.approx(0.1414, rel=0.01)
    assert bob_result["accuracy_factor"] == 1.0
    assert bob_result["raw_score"] == 14.1
    assert bob_result["score"] == 14.1

    alice_started = alice.post(f"/api/competitions/{comp_uuid}/sessions").get_json()
    _age_session(app, alice_started["session"]["uuid"], 60000)
    response = finish_practice(
        alice,
        alice_started["session"]["uuid"],
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", "1.00"]},
        ],
    )
    alice_result = response.get_json()["session"]
    # Row 1 is fully correct (2 cells); row 2 has 1 correct and 1 wrong cell.
    # Correct cells are worth 28 ("张三"), 42 ("1250.50") and 28 ("李四");
    # the wrong "1.00" cell contributes no characters or weight units.
    assert alice_result["correct_cells"] == 3
    assert alice_result["wrong_cells"] == 1
    assert alice_result["weighted_speed_cpm"] == pytest.approx(98.0, rel=0.01)
    assert alice_result["speed_factor"] == pytest.approx(0.1153, rel=0.01)
    assert alice_result["accuracy_factor"] == 0.335
    assert alice_result["raw_score"] == 11.5
    assert alice_result["accuracy"] == 0.75
    assert alice_result["thresholds_met"] is False
    assert alice_result["score"] == 0

    detail = alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    ranked = [row for row in detail["leaderboard"] if row["status"] == "finished"]
    assert [row["user"]["username"] for row in ranked] == ["bob", "alice"]
    assert [row["score"] for row in ranked] == [14.1, 0]
    assert [row["raw_score"] for row in ranked] == [14.1, 11.5]
    assert [row["rank"] for row in ranked] == [1, 2]
    assert bob.post(f"/api/competitions/{comp_uuid}/sessions").status_code == 409

    comp_all = alice.post(
        "/api/competitions", json={"title": "全列比赛", "bank_uuid": bank["uuid"]}
    ).get_json()["competition"]
    assert len(comp_all["columns"]) == 4


def test_competition_min_completion_rate_default_gate_and_update(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    bob = app.test_client()
    register(bob, "bob")
    keys = _keys(bank)
    column_keys = [keys["姓名"], keys["金额"]]

    response = alice.post(
        "/api/competitions",
        json={
            "title": "默认完成度",
            "bank_uuid": bank["uuid"],
            "column_keys": column_keys,
        },
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert comp["min_completion_rate"] == 0.8

    for invalid in (-0.01, 1.01, "80", True):
        bad = alice.post(
            "/api/competitions",
            json={
                "title": "非法完成度",
                "bank_uuid": bank["uuid"],
                "column_keys": column_keys,
                "min_completion_rate": invalid,
            },
        )
        assert bad.status_code == 400, invalid
        assert bad.get_json()["error"]["code"] == "VALIDATION_ERROR"

    updated = alice.put(
        f"/api/competitions/{comp_uuid}", json={"min_completion_rate": 0.75}
    )
    assert updated.status_code == 200, updated.get_json()
    assert updated.get_json()["competition"]["min_completion_rate"] == 0.75
    rejected = alice.put(
        f"/api/competitions/{comp_uuid}", json={"min_completion_rate": 1.5}
    )
    assert rejected.status_code == 400
    assert (
        alice.get(f"/api/competitions/{comp_uuid}").get_json()["competition"][
            "min_completion_rate"
        ]
        == 0.75
    )
    restored = alice.put(
        f"/api/competitions/{comp_uuid}", json={"min_completion_rate": 0.8}
    )
    assert restored.status_code == 200
    assert restored.get_json()["competition"]["min_completion_rate"] == 0.8

    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200
    started = bob.post(f"/api/competitions/{comp_uuid}/sessions")
    assert started.status_code == 201, started.get_json()
    session = started.get_json()["session"]
    assert session["min_completion_rate"] == 0.8
    _age_session(app, session["uuid"], 60000)

    # 3 of 4 cells are filled and all three are correct; only completion gates.
    response = finish_practice(
        bob,
        session["uuid"],
        [
            {"seq": 1, "inputs": ["张三", "1250.50"]},
            {"seq": 2, "inputs": ["李四", ""]},
        ],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert result["completed_cells"] == 3
    assert result["total_cells"] == 4
    assert result["completion_rate"] == 0.75
    assert result["accuracy"] == 1.0
    assert result["thresholds_met"] is False
    assert result["score"] == 0
    assert result["raw_score"] == round(100 * result["speed_factor"], 1)
    assert result["raw_score"] > 0

    detail = bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]
    participant = next(row for row in detail["leaderboard"] if row["user"]["username"] == "bob")
    assert participant["completed_cells"] == 3
    assert participant["completion_rate"] == 0.75
    assert participant["score"] == 0

    # Ordinary practice computes completion but never applies a threshold.
    practice = alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).get_json()["session"]
    _age_session(app, practice["uuid"], 60000)
    response = finish_practice(
        alice,
        practice["uuid"],
        [{"seq": 1, "inputs": ["张三", "1250.50", "000123", "1250.50"]}],
    )
    assert response.status_code == 200, response.get_json()
    practice_result = response.get_json()["session"]
    assert practice_result["min_completion_rate"] is None
    assert practice_result["completion_rate"] == 0.5
    assert practice_result["thresholds_met"] is True
    assert practice_result["score"] == practice_result["raw_score"]
    assert practice_result["raw_score"] == round(
        100 * practice_result["speed_factor"], 1
    )


def test_practice_resume_recent_and_cancel(app, make_user):
    alice, admin, bank = _approved_bank(app, make_user)

    first = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    first_uuid = first["session"]["uuid"]
    _age_session(app, first_uuid, 60000)
    response = finish_practice(
        alice,
        first_uuid,
        [
            {
                "seq": 1,
                "inputs": ["张三", "11010119900307651X", "000123", "1250.50"],
            }
        ],
    )
    assert response.status_code == 200, response.get_json()

    app.config["MAX_ACTIVE_SESSIONS"] = 1
    active = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    active_uuid = active["session"]["uuid"]
    # Keep the active session older than the finished one: recent must still
    # surface it so the user can get back in.
    _age_session(app, active_uuid, 120000)

    stats = alice.get("/api/practice/stats/me?recent=5").get_json()
    assert stats["session_count"] == 1
    assert stats["recent"][0]["uuid"] == active_uuid
    assert stats["recent"][0]["status"] == "in_progress"
    assert [item["uuid"] for item in stats["recent"]] == [active_uuid, first_uuid]
    assert stats["recent"][0]["show_error_hints"] is True
    # Even a tiny recent window always keeps an in-progress attempt available.
    assert [item["uuid"] for item in alice.get("/api/practice/stats/me?recent=1").get_json()["recent"]] == [
        active_uuid
    ]
    resumed = alice.get(f"/api/practice/sessions/{active_uuid}")
    assert resumed.status_code == 200
    assert resumed.get_json()["session"]["status"] == "in_progress"

    # Active quota is full until the user cancels the unfinished attempt.
    assert alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).status_code == 429
    assert admin.post(f"/api/practice/sessions/{active_uuid}/cancel").status_code == 403
    response = alice.post(f"/api/practice/sessions/{active_uuid}/cancel")
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}
    assert alice.get(f"/api/practice/sessions/{active_uuid}").status_code == 404
    with app.app_context():
        assert db.session.query(AnswerSession).filter_by(uuid=active_uuid).first() is None
        assert db.session.query(SessionQuestion).filter(SessionQuestion.session_id.is_(None)).count() == 0
        assert db.session.query(SessionQuestion).count() == 2

    # Cancellation leaves no history record and does not count toward stats.
    history = alice.get("/api/practice/sessions").get_json()
    assert [item["uuid"] for item in history["items"]] == [first_uuid]
    assert history["pagination"]["total"] == 1
    stats = alice.get("/api/practice/stats/me?recent=5").get_json()
    assert stats["session_count"] == 1
    assert [item["uuid"] for item in stats["recent"]] == [first_uuid]

    # Cancelling released the active-session quota.
    third = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
    assert third.status_code == 201, third.get_json()
    assert alice.post(f"/api/practice/sessions/{first_uuid}/cancel").status_code == 409


def test_arbitrary_and_overlong_input_is_accepted_but_scores_zero(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    keys = _keys(bank)
    started = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    session_uuid = started["session"]["uuid"]
    _age_session(app, session_uuid, 60000)
    injection = "'; DROP TABLE users; --"
    script = "<script>alert(1)</script>"
    overlong = "x" * 300
    inputs = [injection, script, overlong, "1250.50"]
    response = finish_practice(
        alice,
        session_uuid,
        [{"seq": 1, "inputs": inputs}],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    answer = result["answers"][0]
    assert answer["input_values"] == inputs
    assert answer["target_values"] == ["张三", "11010119900307651X", "000123", "1250.50"]
    assert answer["fields_correct"] == [False, False, False, True]
    # Only the correct "1250.50" cell contributes work; wrong overlong values
    # add neither characters nor weight units.
    assert "earned_points" not in answer
    assert result["raw_score"] == 5.1
    assert result["score"] == 5.1
    assert result["correct_cells"] == 1
    # Normal practice excludes the untouched trailing second row.
    assert result["wrong_cells"] == 3
    assert result["counted_cells"] == 4
    assert result["accuracy"] == 0.25
    assert result["accuracy_factor"] == 0.0
    assert result["total_chars"] == 7
    assert result["speed_cpm"] == 7
    assert result["weighted_speed_cpm"] == pytest.approx(42.0, rel=0.01)
    # The SQL-looking input was stored as data and did not touch any table.
    with app.app_context():
        assert db.session.query(User).count() == 2
    assert alice.get("/api/auth/me").status_code == 200

    # A value that is correct except for extra trailing characters still scores 0.
    amount_only = alice.post(
        "/api/practice/sessions",
        json={"bank_uuid": bank["uuid"], "column_keys": [keys["金额"]]},
    ).get_json()
    amount_uuid = amount_only["session"]["uuid"]
    _age_session(app, amount_uuid, 60000)
    too_long = "1250.50" + "9" * 500
    response = finish_practice(
        alice,
        amount_uuid,
        [{"seq": 1, "inputs": [too_long]}],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert result["answers"][0]["input_values"] == [too_long]
    assert result["answers"][0]["fields_correct"] == [False]
    assert "earned_points" not in result["answers"][0]
    assert result["raw_score"] == 0.0
    assert result["score"] == 0.0
    assert result["total_chars"] == 0
    assert result["weighted_speed_cpm"] == 0.0
    assert result["accuracy_factor"] == 0.0


def test_composite_scoring_blank_gap_and_trailing_unfinished_cells(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    keys = _keys(bank)

    # A wrong cell lowers accuracy.  The blank after it is trailing unfinished
    # content and stays out of the accuracy denominator.
    started = alice.post(
        "/api/practice/sessions",
        json={"bank_uuid": bank["uuid"], "column_keys": [keys["姓名"], keys["证件号码"]]},
    ).get_json()
    session_uuid = started["session"]["uuid"]
    _age_session(app, session_uuid, 60000)
    response = finish_practice(
        alice,
        session_uuid,
        [{"seq": 1, "inputs": ["错误", ""]}],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert result["raw_score"] == 0.0
    assert result["score"] == 0.0
    assert result["correct_cells"] == 0
    assert result["wrong_cells"] == 1
    assert result["counted_cells"] == 1
    assert result["accuracy"] == 0.0
    assert result["answers"][0]["fields_correct"] == [False, False]
    assert result["answers"][0]["fields_in_scope"] == [True, False]
    assert "earned_points" not in result["answers"][0]
    # The unattempted second row is entirely outside the scoring scope.
    assert result["answers"][1]["fields_in_scope"] == [False, False]
    assert "is_correct" not in result["answers"][0]

    # A blank before later entered content is in scope and wrong; the other
    # three cells are correct (3/4 = 0.75 accuracy).  Correct weight units:
    # 0 + 111 ("11010119900307651X") + 36 ("000123") + 42 ("1250.50") = 189.
    started = alice.post(
        "/api/practice/sessions",
        json={"bank_uuid": bank["uuid"], "column_keys": [keys["姓名"], keys["证件号码"], keys["账号"], keys["金额"]]},
    ).get_json()
    gap_uuid = started["session"]["uuid"]
    _age_session(app, gap_uuid, 60000)
    response = finish_practice(
        alice,
        gap_uuid,
        [{"seq": 1, "inputs": ["", "11010119900307651X", "000123", "1250.50"]}],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert result["answers"][0]["fields_in_scope"] == [True, True, True, True]
    assert "earned_points" not in result["answers"][0]
    assert result["total_chars"] == 31
    assert result["speed_cpm"] == 31
    assert result["weighted_speed_cpm"] == pytest.approx(189.0, rel=0.01)
    assert result["speed_factor"] == pytest.approx(0.2104, rel=0.01)
    assert result["accuracy_factor"] == 0.335
    assert result["raw_score"] == 21.0
    assert result["correct_cells"] == 3
    assert result["wrong_cells"] == 1
    assert result["counted_cells"] == 4
    assert result["accuracy"] == 0.75


def test_competition_visibility_public_join_and_private_hiding(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    bob = app.test_client()
    register(bob, "bob")
    charlie = app.test_client()
    register(charlie, "charlie")

    bad = alice.post(
        "/api/competitions",
        json={"title": "非法可见性", "bank_uuid": bank["uuid"], "visibility": "hidden"},
    )
    assert bad.status_code == 400

    response = alice.post(
        "/api/competitions",
        json={"title": "公开比赛", "bank_uuid": bank["uuid"]},
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert comp["visibility"] == "public"
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200

    # Public competitions are listed and can be joined without an invite code.
    listed = bob.get("/api/competitions?scope=all").get_json()["items"]
    assert [item["uuid"] for item in listed] == [comp_uuid]
    assert listed[0]["join_code"] is None
    assert bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["join_code"] is None
    refused_code = bob.post(
        "/api/competitions/join", json={"code": comp["join_code"]}
    )
    assert refused_code.status_code == 400
    assert refused_code.get_json()["error"]["code"] == "VALIDATION_ERROR"
    joined = bob.post(f"/api/competitions/{comp_uuid}/join")
    assert joined.status_code == 200, joined.get_json()
    assert joined.get_json()["competition"]["my_participant"]["status"] == "joined"

    # Switching to private hides it from non-participants, while the creator
    # and an already-joined participant keep seeing it in their lists.
    updated = alice.put(f"/api/competitions/{comp_uuid}", json={"visibility": "private"})
    assert updated.status_code == 200, updated.get_json()
    assert updated.get_json()["competition"]["visibility"] == "private"
    alice_items = alice.get("/api/competitions?scope=all").get_json()["items"]
    assert [item["uuid"] for item in alice_items] == [comp_uuid]
    bob_items = bob.get("/api/competitions?scope=all").get_json()["items"]
    assert [item["uuid"] for item in bob_items] == [comp_uuid]
    assert bob.get("/api/competitions?scope=joined").get_json()["items"][0]["uuid"] == comp_uuid
    assert charlie.get("/api/competitions?scope=all").get_json()["items"] == []
    assert charlie.get("/api/competitions?scope=joined").get_json()["items"] == []

    # A private competition requires the invite code for direct joins.
    refused = charlie.post(f"/api/competitions/{comp_uuid}/join")
    assert refused.status_code == 403
    assert refused.get_json()["error"]["code"] == "INVITE_CODE_REQUIRED"
    assert charlie.post("/api/competitions/join", json={"code": "WRONGCODE"}).status_code == 404
    joined = charlie.post("/api/competitions/join", json={"code": comp["join_code"]})
    assert joined.status_code == 200, joined.get_json()
    assert [item["uuid"] for item in charlie.get("/api/competitions?scope=all").get_json()["items"]] == [
        comp_uuid
    ]


def test_error_hint_preference_and_competition_override(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    me = alice.get("/api/auth/me").get_json()["user"]
    assert me["show_error_hints"] is True
    assert alice.patch("/api/auth/preferences", json={}).status_code == 400
    assert alice.patch("/api/auth/preferences", json={"show_error_hints": "no"}).status_code == 400
    response = alice.patch("/api/auth/preferences", json={"show_error_hints": False})
    assert response.status_code == 200
    assert response.get_json()["user"]["show_error_hints"] is False

    practice = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    assert practice["session"]["show_error_hints"] is False
    assert alice.post(f"/api/practice/sessions/{practice['session']['uuid']}/cancel").status_code == 200

    def start_attempt(payload):
        response = alice.post(
            "/api/competitions",
            json={"title": "提示测试", "bank_uuid": bank["uuid"], **payload},
        )
        assert response.status_code == 201, response.get_json()
        comp = response.get_json()["competition"]
        assert alice.post(f"/api/competitions/{comp['uuid']}/publish").status_code == 200
        assert alice.post(f"/api/competitions/{comp['uuid']}/join").status_code == 200
        assert alice.post(f"/api/competitions/{comp['uuid']}/start").status_code == 200
        attempt = alice.post(f"/api/competitions/{comp['uuid']}/sessions")
        assert attempt.status_code == 201, attempt.get_json()
        return comp, attempt.get_json()["session"]

    # Creator's explicit True overrides the user's personal False.
    comp_on, session_on = start_attempt({"show_error_hints": True})
    assert comp_on["show_error_hints"] is True
    assert session_on["show_error_hints"] is True
    assert session_on["competition"]["show_error_hints"] is True
    # Competition attempts cannot be discarded like ordinary practice.
    refused = alice.post(f"/api/practice/sessions/{session_on['uuid']}/cancel")
    assert refused.status_code == 409
    assert refused.get_json()["error"]["code"] == "COMPETITION_SESSION"
    assert alice.post(f"/api/competitions/{comp_on['uuid']}/finish").status_code == 200

    # Explicit False overrides the personal True.
    assert alice.patch("/api/auth/preferences", json={"show_error_hints": True}).status_code == 200
    comp_off, session_off = start_attempt({"show_error_hints": False})
    assert comp_off["show_error_hints"] is False
    assert session_off["show_error_hints"] is False
    assert alice.post(f"/api/competitions/{comp_off['uuid']}/finish").status_code == 200

    # NULL / omitted follows the participant's current personal preference.
    assert alice.patch("/api/auth/preferences", json={"show_error_hints": False}).status_code == 200
    comp_inherit, session_inherit = start_attempt({"show_error_hints": None})
    assert comp_inherit["show_error_hints"] is None
    assert session_inherit["show_error_hints"] is False
    assert alice.post(f"/api/competitions/{comp_inherit['uuid']}/finish").status_code == 200

    # Creator can change the override on a draft and invalid values are rejected.
    draft = alice.post(
        "/api/competitions", json={"title": "草稿", "bank_uuid": bank["uuid"]}
    ).get_json()["competition"]
    assert draft["show_error_hints"] is None
    updated = alice.put(
        f"/api/competitions/{draft['uuid']}", json={"show_error_hints": True}
    )
    assert updated.status_code == 200
    assert updated.get_json()["competition"]["show_error_hints"] is True
    invalid = alice.put(
        f"/api/competitions/{draft['uuid']}", json={"show_error_hints": "always"}
    )
    assert invalid.status_code == 400


def test_answer_revision_preference_and_competition_override(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    me = alice.get("/api/auth/me").get_json()["user"]
    assert me["allow_answer_revision"] is True
    assert alice.patch(
        "/api/auth/preferences", json={"allow_answer_revision": "yes"}
    ).status_code == 400
    response = alice.patch("/api/auth/preferences", json={"allow_answer_revision": False})
    assert response.status_code == 200
    assert response.get_json()["user"]["allow_answer_revision"] is False

    practice = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    assert practice["session"]["allow_answer_revision"] is False
    assert alice.post(f"/api/practice/sessions/{practice['session']['uuid']}/cancel").status_code == 200

    def start_attempt(payload):
        response = alice.post(
            "/api/competitions",
            json={"title": "修改设置测试", "bank_uuid": bank["uuid"], **payload},
        )
        assert response.status_code == 201, response.get_json()
        comp = response.get_json()["competition"]
        assert alice.post(f"/api/competitions/{comp['uuid']}/publish").status_code == 200
        assert alice.post(f"/api/competitions/{comp['uuid']}/join").status_code == 200
        assert alice.post(f"/api/competitions/{comp['uuid']}/start").status_code == 200
        attempt = alice.post(f"/api/competitions/{comp['uuid']}/sessions")
        assert attempt.status_code == 201, attempt.get_json()
        return comp, attempt.get_json()["session"]

    # An explicit competition False overrides the personal True.
    comp_off, session_off = start_attempt({"allow_answer_revision": False})
    assert comp_off["allow_answer_revision"] is False
    assert session_off["allow_answer_revision"] is False
    assert session_off["competition"]["allow_answer_revision"] is False
    assert alice.post(f"/api/competitions/{comp_off['uuid']}/finish").status_code == 200

    # NULL / omitted follows the participant's current personal preference.
    assert alice.patch("/api/auth/preferences", json={"allow_answer_revision": True}).status_code == 200
    comp_inherit, session_inherit = start_attempt({"allow_answer_revision": None})
    assert comp_inherit["allow_answer_revision"] is None
    assert session_inherit["allow_answer_revision"] is True
    assert alice.post(f"/api/competitions/{comp_inherit['uuid']}/finish").status_code == 200

    assert alice.patch("/api/auth/preferences", json={"allow_answer_revision": False}).status_code == 200
    # An explicit competition True overrides the personal False.
    comp_on, session_on = start_attempt({"allow_answer_revision": True})
    assert comp_on["allow_answer_revision"] is True
    assert session_on["allow_answer_revision"] is True
    assert alice.post(f"/api/competitions/{comp_on['uuid']}/finish").status_code == 200

    # Creator can change the override on a draft and invalid values are rejected.
    draft = alice.post(
        "/api/competitions", json={"title": "草稿", "bank_uuid": bank["uuid"]}
    ).get_json()["competition"]
    assert draft["allow_answer_revision"] is None
    updated = alice.put(
        f"/api/competitions/{draft['uuid']}",
        json={"allow_answer_revision": True},
    )
    assert updated.status_code == 200
    assert updated.get_json()["competition"]["allow_answer_revision"] is True
    invalid = alice.put(
        f"/api/competitions/{draft['uuid']}",
        json={"allow_answer_revision": "yes"},
    )
    assert invalid.status_code == 400


def test_profile_update_cannot_change_username(app, make_user):
    make_user("alice")
    alice = login_as(app, "alice")

    response = alice.patch(
        "/api/auth/profile", json={"nickname": " 新昵称 ", "branch": " 新支行 "}
    )
    assert response.status_code == 200, response.get_json()
    user = response.get_json()["user"]
    assert user["nickname"] == "新昵称"
    assert user["branch"] == "新支行"
    assert user["username"] == "alice"

    me = alice.get("/api/auth/me").get_json()["user"]
    assert me["nickname"] == "新昵称"
    assert me["branch"] == "新支行"

    # A different username is rejected and nothing is changed.
    response = alice.patch(
        "/api/auth/profile", json={"username": "bob", "nickname": "不应保存"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "USERNAME_IMMUTABLE"
    me = alice.get("/api/auth/me").get_json()["user"]
    assert me["username"] == "alice"
    assert me["nickname"] == "新昵称"

    # Supplying the unchanged username is harmless.
    response = alice.patch(
        "/api/auth/profile", json={"username": "alice", "nickname": "再改一次"}
    )
    assert response.status_code == 200
    assert response.get_json()["user"]["username"] == "alice"

    assert alice.patch("/api/auth/profile", json={"nickname": ""}).status_code == 400
    assert alice.patch("/api/auth/profile", json={"branch": ""}).status_code == 400
    assert alice.patch("/api/auth/profile", json={}).status_code == 400


def test_private_unreviewed_bank_is_practicable_only_by_owner(app, make_user):
    make_user("alice")
    make_user("bob")
    alice = login_as(app, "alice")
    bob = login_as(app, "bob")

    created = alice.post(
        "/api/banks",
        json={"name": "我的私有题库", "columns": [{"header": "姓名"}]},
    )
    assert created.status_code == 201
    bank = created.get_json()["bank"]
    # Default visibility is private.
    assert bank["visibility"] == "private"
    assert bank["status"] == "draft"
    assert alice.put(
        f"/api/banks/{bank['uuid']}/questions",
        json={"columns": bank["columns"], "questions": [{"values": ["张三"]}]},
    ).status_code == 200

    # The owner can practice an unapproved bank without submitting it.
    response = alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"], "preview": False}
    )
    assert response.status_code == 201, response.get_json()
    session = response.get_json()["session"]
    assert session["bank_uuid"] == bank["uuid"]
    assert alice.post(f"/api/practice/sessions/{session['uuid']}/cancel").status_code == 200

    # Other users can neither see nor practice it.
    assert bob.get(f"/api/banks/{bank['uuid']}").status_code == 404
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).status_code == 404
    assert bob.get("/api/banks?scope=available").get_json()["items"] == []
    assert bob.get("/api/banks?scope=all").get_json()["items"] == []

    # Even after submission, only the owner may practice it until approved.
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).status_code == 201
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).status_code == 404

    # Making it public while unapproved still requires review before others
    # can see or practice it.
    assert alice.put(
        f"/api/banks/{bank['uuid']}", json={"visibility": "public"}
    ).status_code == 200
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"], "preview": True}
    ).status_code == 404
    assert bob.get("/api/banks?scope=available").get_json()["items"] == []


def test_new_user_preferences_defaults(app, make_user):
    make_user("alice")
    alice = login_as(app, "alice")
    me = alice.get("/api/auth/me").get_json()["user"]
    assert me["show_error_hints"] is True
    assert me["allow_answer_revision"] is True


def test_checkpoint_chain_ack_and_terminal_atomicity(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    created = alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).get_json()
    session_uuid = created["session"]["uuid"]

    def checkpoint(seq, prev_hash, entries, draft=None):
        return {
            "seq": seq,
            "prev_hash": prev_hash,
            "snapshot": {"entries": entries, "draft": draft},
        }

    # No progress receipt, and no official clock, before questions are visible.
    early = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json=checkpoint(1, "", [], None),
    )
    assert early.status_code == 409
    assert early.get_json()["error"]["code"] == "TIMING_NOT_STARTED"

    shown = show_practice(alice, session_uuid)
    assert shown["timing_started_at"] is not None
    assert shown["checkpoint_seq"] == 0
    assert shown["checkpoint_hash"] == ""

    # A checkpoint records both committed rows and the in-progress draft.
    first_payload = checkpoint(
        1,
        "",
        [],
        {"seq": 1, "inputs": ["张", "", "", ""]},
    )
    first = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints", json=first_payload
    )
    assert first.status_code == 200, first.get_json()
    ack1 = first.get_json()["ack"]
    assert ack1["seq"] == 1
    assert len(ack1["hash"]) == 64
    assert ack1["char_count"] == 1
    assert ack1["row_count"] == 0
    assert ack1["received_at"]
    assert ack1["server_elapsed_ms"] >= 0

    # Retrying the same segment returns the original receipt without appending.
    retry = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints", json=first_payload
    )
    assert retry.status_code == 200, retry.get_json()
    retry_ack = retry.get_json()["ack"]
    for field in ("seq", "hash", "received_at", "char_count", "row_count"):
        assert retry_ack[field] == ack1[field]
    # The receipt identity is stable; elapsed time continues to advance.
    assert retry_ack["server_elapsed_ms"] >= ack1["server_elapsed_ms"]
    detail = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()
    assert detail["session"]["checkpoint_seq"] == 1
    assert detail["session"]["checkpoint_hash"] == ack1["hash"]
    assert [item["seq"] for item in detail["checkpoints"]] == [1]

    # Reusing a sequence for different content conflicts; reaching ahead or
    # using the wrong predecessor is rejected as out of order.
    conflict = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json=checkpoint(1, "", [], {"seq": 1, "inputs": ["张三", "", "", ""]}),
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"]["code"] == "CHECKPOINT_CONFLICT"
    out_of_order = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json=checkpoint(2, "", [], None),
    )
    assert out_of_order.status_code == 409
    assert out_of_order.get_json()["error"]["code"] == "CHECKPOINT_OUT_OF_ORDER"

    completed_row = {
        "seq": 1,
        "inputs": ["张三", "11010119900307651X", "000123", "1250.50"],
        "elapsed_ms": 1000,
    }
    second_payload = checkpoint(
        2, ack1["hash"], [completed_row], {"seq": 2, "inputs": ["李", "", "", ""]}
    )
    second = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints", json=second_payload
    )
    assert second.status_code == 200, second.get_json()
    ack2 = second.get_json()["ack"]
    assert ack2["seq"] == 2
    assert ack2["hash"] != ack1["hash"]
    assert ack2["row_count"] == 1
    assert ack2["char_count"] > ack1["char_count"]
    detail = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()
    assert detail["checkpoints"][0]["content_hash"] == ack1["hash"]
    assert detail["checkpoints"][1]["content_hash"] == ack2["hash"]

    # The terminal checkpoint must advance the chain, contain no draft, and
    # match the submitted answers. Rejections leave the head untouched.
    final_answers = [
        {
            "seq": 1,
            "inputs": ["张三", "11010119900307651X", "000123", "1250.50"],
            "elapsed_ms": 1000,
        }
    ]
    draft_terminal = finish_practice(
        alice,
        session_uuid,
        final_answers,
        checkpoint=checkpoint(
            3, ack2["hash"], final_answers, {"seq": 2, "inputs": ["李", "", "", ""]}
        ),
    )
    assert draft_terminal.status_code == 400, draft_terminal.get_json()
    mismatch = finish_practice(
        alice,
        session_uuid,
        final_answers,
        checkpoint=checkpoint(
            3,
            ack2["hash"],
            [{"seq": 1, "inputs": ["张三", "", "", ""], "elapsed_ms": 0}],
            None,
        ),
    )
    assert mismatch.status_code == 409, mismatch.get_json()
    assert mismatch.get_json()["error"]["code"] == "CHECKPOINT_MISMATCH"
    detail = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()
    assert detail["session"]["status"] == "in_progress"
    assert detail["session"]["checkpoint_seq"] == 2
    assert [item["seq"] for item in detail["checkpoints"]] == [1, 2]

    _age_session(app, session_uuid, 60000)
    finished = finish_practice(alice, session_uuid, final_answers)
    assert finished.status_code == 200, finished.get_json()
    result = finished.get_json()["session"]
    assert 59000 <= result["duration_ms"] <= 61000
    assert result["checkpoint_seq"] == 3
    assert result["checkpoint_hash"] != ack2["hash"]
    detail = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()
    assert [item["seq"] for item in detail["checkpoints"]] == [1, 2, 3]
    assert detail["checkpoints"][2]["content_hash"] == result["checkpoint_hash"]

    # A retried finish is a read of the recorded result; it cannot alter
    # answers, score or append another checkpoint.
    retry_finish = alice.post(
        f"/api/practice/sessions/{session_uuid}/finish",
        json={"answers": [], "checkpoint": {}},
    )
    assert retry_finish.status_code == 200, retry_finish.get_json()
    assert retry_finish.get_json()["session"]["score"] == result["score"]
    assert retry_finish.get_json()["session"]["duration_ms"] == result["duration_ms"]
    detail = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()
    assert len(detail["checkpoints"]) == 3
    late_checkpoint = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json=checkpoint(4, result["checkpoint_hash"], final_answers, None),
    )
    assert late_checkpoint.status_code == 409
    assert late_checkpoint.get_json()["error"]["code"] == "SESSION_FINISHED"

    # Deleting the attempt cascades through its receipt ledger.
    with app.app_context():
        session = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        db.session.delete(session)
        db.session.commit()
        assert db.session.query(SessionCheckpoint).count() == 0


def test_fractional_elapsed_ms_is_rounded_to_integer(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    created = alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).get_json()
    session_uuid = created["session"]["uuid"]
    show_practice(alice, session_uuid)
    # Keep the completed checkpoint (which now anchors official duration) well
    # above the per-question elapsed value being rounded.
    _age_session(app, session_uuid, 60000)

    answer = {
        "seq": 1,
        "inputs": ["张三", "11010119900307651X", "000123", "1250.50"],
        # Browsers derive this from performance.now(), which is fractional.
        "elapsed_ms": 123.6,
    }
    checkpoint = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json={
            "seq": 1,
            "prev_hash": "",
            "snapshot": {"entries": [answer], "draft": None},
        },
    )
    assert checkpoint.status_code == 200, checkpoint.get_json()
    ack = checkpoint.get_json()["ack"]

    finished = finish_practice(
        alice,
        session_uuid,
        [answer],
        checkpoint={
            "seq": 2,
            "prev_hash": ack["hash"],
            "snapshot": {"entries": [answer], "draft": None},
        },
    )
    assert finished.status_code == 200, finished.get_json()
    assert finished.get_json()["session"]["answers"][0]["elapsed_ms"] == 124


def test_finish_uses_completed_checkpoint_server_receipt_time(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    created = alice.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).get_json()
    session_uuid = created["session"]["uuid"]
    show_practice(alice, session_uuid)

    answer = {
        "seq": 1,
        "inputs": ["张三", "11010119900307651X", "000123", "1250.50"],
        "elapsed_ms": 40000,
    }
    completed = alice.post(
        f"/api/practice/sessions/{session_uuid}/checkpoints",
        json={
            "seq": 1,
            "prev_hash": "",
            "snapshot": {"entries": [answer], "draft": None},
        },
    )
    assert completed.status_code == 200, completed.get_json()
    ack = completed.get_json()["ack"]

    # The completed checkpoint was received 60s after shown; finish arrives
    # 30s later due to a stalled/retried request. The stall must not lower the
    # speed: the server-recorded completion receipt is the attempt end.
    with app.app_context():
        session = db.session.query(AnswerSession).filter_by(uuid=session_uuid).one()
        checkpoint = (
            db.session.query(SessionCheckpoint)
            .filter_by(session_id=session.id, seq=1)
            .one()
        )
        now = utcnow()
        session.started_at = now - timedelta(seconds=90)
        session.timing_started_at = now - timedelta(seconds=90)
        checkpoint.received_at = now - timedelta(seconds=30)
        db.session.commit()

    finished = finish_practice(
        alice,
        session_uuid,
        [answer],
        checkpoint={
            "seq": 2,
            "prev_hash": ack["hash"],
            "snapshot": {"entries": [answer], "draft": None},
        },
    )
    assert finished.status_code == 200, finished.get_json()
    result = finished.get_json()["session"]
    assert 59000 <= result["duration_ms"] <= 61000
    assert result["answers"][0]["elapsed_ms"] == 40000
