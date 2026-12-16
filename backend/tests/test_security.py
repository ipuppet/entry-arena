"""Regression tests for the security hardening and abuse limits."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from app.config import validate_secret
from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import PracticeSession
from app.models.user import User
from app.utils import utcnow

from tests.conftest import (
    create_bank,
    finish_practice,
    login_as,
    register,
    show_practice,
)


COLUMNS = [{"header": "姓名"}, {"header": "号码"}]
ROWS = [["张三", "123"], ["李四", "4567"]]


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


def _age_session(app, session_uuid, milliseconds):
    with app.app_context():
        session = db.session.query(PracticeSession).filter_by(uuid=session_uuid).one()
        aged = utcnow() - timedelta(milliseconds=milliseconds)
        session.started_at = aged
        # Test shortcut: age the authoritative timing origin as well as creation.
        session.timing_started_at = aged
        db.session.commit()


def _start_competition(alice, bank, *, min_speed=0, min_accuracy=0.0, start=True):
    response = alice.post(
        "/api/competitions",
        json={
            "title": "安全测试比赛",
            "bank_uuid": bank["uuid"],
            "min_speed_cpm": min_speed,
            "min_accuracy": min_accuracy,
        },
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    assert alice.post(f"/api/competitions/{comp['uuid']}/publish").status_code == 200
    if start:
        assert alice.post(f"/api/competitions/{comp['uuid']}/join").status_code == 200
        assert alice.post(f"/api/competitions/{comp['uuid']}/start").status_code == 200
    return comp


def test_secret_validation():
    with pytest.raises(RuntimeError):
        validate_secret(None)
    with pytest.raises(RuntimeError):
        validate_secret("a" * 40)
    with pytest.raises(RuntimeError):
        validate_secret("dev-secret-change-me")
    validate_secret("0123456789abcdef" * 2)
    validate_secret("0123456789abcdef" * 3)


def test_security_http_hardening(app, make_user):
    make_user("alice")
    client = login_as(app, "alice")

    response = client.get("/api/auth/me")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]

    # Bad origins are rejected before the route handler runs; same-origin passes.
    payload = {"name": "来源测试", "columns": [{"header": "列"}]}
    evil = client.post("/api/banks", json=payload, headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403
    assert evil.get_json()["error"]["code"] == "CSRF_ORIGIN"
    null_origin = client.post("/api/banks", json=payload, headers={"Origin": "null"})
    assert null_origin.status_code == 403
    good = client.post("/api/banks", json=payload, headers={"Origin": "http://localhost"})
    assert good.status_code == 201, good.get_json()

    # NaN / Infinity are not valid JSON numbers for this API.
    response = app.test_client().post(
        "/api/auth/login",
        data='{"username": "alice", "password": NaN}',
        content_type="application/json",
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_JSON"

    assert client.get("/api/banks?page=100001").status_code == 400


def test_register_and_login_rate_limits_and_password_change(app, make_user):
    app.config["REGISTER_LIMIT"] = 2
    client = app.test_client()
    bad = client.post(
        "/api/auth/register",
        json={
            "username": "bad name!",
            "password": "password123",
            "nickname": "x",
            "branch": "支行",
        },
    )
    assert bad.status_code == 400
    app.extensions["rate_limiter"].clear()
    register(client, "alice")
    register(client, "bob")
    blocked = app.test_client().post(
        "/api/auth/register",
        json={
            "username": "carol",
            "password": "password123",
            "nickname": "carol",
            "branch": "支行",
        },
    )
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After")

    app.extensions["rate_limiter"].clear()
    app.config["LOGIN_FAILURE_LIMIT"] = 3
    attacker = app.test_client()
    for _ in range(3):
        response = attacker.post(
            "/api/auth/login", json={"username": "alice", "password": "wrong-pass"}
        )
        assert response.status_code == 401
    blocked = attacker.post(
        "/api/auth/login", json={"username": "alice", "password": "password123"}
    )
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After")

    app.extensions["rate_limiter"].clear()
    alice = login_as(app, "alice")
    response = alice.post(
        "/api/auth/change-password",
        json={"current_password": "wrong", "new_password": "newpassword456"},
    )
    assert response.status_code == 400
    response = alice.post(
        "/api/auth/change-password",
        json={"current_password": "password123", "new_password": "short"},
    )
    assert response.status_code == 400
    response = alice.post(
        "/api/auth/change-password",
        json={"current_password": "password123", "new_password": "password123"},
    )
    assert response.status_code == 400
    response = alice.post(
        "/api/auth/change-password",
        json={"current_password": "password123", "new_password": "newpassword456"},
    )
    assert response.status_code == 200
    assert app.test_client().post(
        "/api/auth/login", json={"username": "alice", "password": "password123"}
    ).status_code == 401
    login_as(app, "alice", "newpassword456")


def test_admin_reset_search_and_audit_log(app, make_user):
    bob_uuid = make_user("bob")
    make_user("admin", role="admin")
    admin = login_as(app, "admin")
    bob = login_as(app, "bob")

    # LIKE wildcards in the search box are matched literally.
    assert admin.get("/api/admin/users?q=%25").get_json()["pagination"]["total"] == 0
    assert admin.get("/api/admin/users?q=bo").get_json()["pagination"]["total"] == 1

    response = admin.patch(f"/api/admin/users/{bob_uuid}", json={"is_active": False})
    assert response.status_code == 200
    assert admin.patch(f"/api/admin/users/{bob_uuid}", json={"is_active": True}).status_code == 200

    response = admin.post(
        f"/api/admin/users/{bob_uuid}/reset-password",
        json={"new_password": "resetpassword789"},
    )
    assert response.status_code == 200, response.get_json()
    app.extensions["rate_limiter"].clear()
    assert app.test_client().post(
        "/api/auth/login", json={"username": "bob", "password": "password123"}
    ).status_code == 401
    login_as(app, "bob", "resetpassword789")

    logs = admin.get("/api/admin/audit-logs").get_json()
    assert logs["pagination"]["total"] >= 3
    actions = {item["action"] for item in logs["items"]}
    assert {"user.update", "user.reset_password"} <= actions
    reset_log = next(item for item in logs["items"] if item["action"] == "user.reset_password")
    assert reset_log["actor"]["username"] == "admin"
    assert reset_log["target_uuid"] == bob_uuid
    assert "resetpassword789" not in json.dumps(logs)
    filtered = admin.get("/api/admin/audit-logs?action=user.reset_password").get_json()
    assert filtered["pagination"]["total"] == 1
    # The reset revoked bob's old session, so his stale cookie is rejected.
    assert bob.get("/api/admin/audit-logs").status_code == 401


def test_bank_quota_and_live_competition_protection(app, make_user):
    alice, admin, bank = _approved_bank(app, make_user, as_set=True)
    app.config["MAX_BANKS_PER_USER"] = 1
    response = alice.post(
        "/api/banks", json={"name": "超出配额", "columns": [{"header": "列"}]}
    )
    assert response.status_code == 429

    comp = _start_competition(alice, bank)
    assert alice.delete(f"/api/banks/{bank['uuid']}").status_code == 409
    assert alice.post(f"/api/banks/{bank['uuid']}/withdraw").status_code == 409
    live_visibility = alice.put(
        f"/api/banks/{bank['uuid']}", json={"visibility": "private"}
    )
    assert live_visibility.status_code == 409
    assert live_visibility.get_json()["error"]["code"] == "BANK_IN_USE"
    assert admin.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": False},
    ).status_code == 409

    logs = admin.get("/api/admin/audit-logs").get_json()["items"]
    actions = [item["action"] for item in logs]
    assert "bank.review" in actions
    assert "competition_set.update" in actions

    app.config["MAX_COMPETITIONS_PER_USER"] = 1
    assert alice.post(
        "/api/competitions", json={"title": "超配额", "bank_uuid": bank["uuid"]}
    ).status_code == 429
    assert alice.post(f"/api/competitions/{comp['uuid']}/finish").status_code == 200
    assert alice.put(
        f"/api/banks/{bank['uuid']}", json={"visibility": "private"}
    ).status_code == 200


def test_session_quotas_stale_cleanup_and_completion_duration(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)
    app.config["MAX_ACTIVE_SESSIONS"] = 1
    app.config["STALE_SESSION_HOURS"] = 1

    first = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
    assert first.status_code == 201
    second = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
    assert second.status_code == 429

    first_uuid = first.get_json()["session"]["uuid"]
    with app.app_context():
        session = db.session.query(PracticeSession).filter_by(uuid=first_uuid).one()
        session.started_at = utcnow() - timedelta(hours=2)
        db.session.commit()
    third = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
    assert third.status_code == 201, third.get_json()
    old = alice.get(f"/api/practice/sessions/{first_uuid}").get_json()["session"]
    assert old["status"] == "abandoned"

    third_uuid = third.get_json()["session"]["uuid"]
    _age_session(app, third_uuid, 60000)
    response = finish_practice(
        alice, third_uuid, [{"seq": 1, "inputs": ["张三", "123"]}]
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert 59000 <= result["duration_ms"] <= 61000
    assert result["speed_cpm"] == 5
    assert result["accuracy"] == 1.0  # normal practice excludes unanswered rows
    assert result["weighted_speed_cpm"] == 46.0  # 张三 28 + 123 18
    assert result["speed_factor"] == 0.0559
    assert result["accuracy_factor"] == 1.0
    assert result["raw_score"] == 5.6
    assert result["score"] == 5.6

    # Overlong input is accepted, scores zero for that cell, and cannot
    # inflate the speed metric beyond the target length.
    session = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]}).get_json()
    _age_session(app, session["session"]["uuid"], 60000)
    bad = finish_practice(
        alice,
        session["session"]["uuid"],
        [{"seq": 1, "inputs": ["张" * 30, "123"]}],
    )
    assert bad.status_code == 200, bad.get_json()
    result = bad.get_json()["session"]
    assert result["answers"][0]["input_values"] == ["张" * 30, "123"]
    assert result["answers"][0]["fields_correct"] == [False, True]
    assert "earned_points" not in result["answers"][0]
    # 50% accuracy earns no composite score, regardless of speed.
    assert result["raw_score"] == 0.0
    assert result["score"] == 0.0
    assert result["accuracy_factor"] == 0.0
    assert result["correct_count"] == 1
    assert result["wrong_count"] == 1
    assert result["accuracy"] == 0.5
    assert result["total_chars"] == 5
    assert result["speed_cpm"] == 5
    assert result["weighted_speed_cpm"] == 46.0


def test_server_receipt_timing_and_legacy_fields_rejected(app, make_user):
    alice, _, bank = _approved_bank(app, make_user)

    def start():
        response = alice.post("/api/practice/sessions", json={"bank_uuid": bank["uuid"]})
        assert response.status_code == 201, response.get_json()
        return response.get_json()["session"]["uuid"]

    # A session cannot be finished (or timed) before the shown acknowledgement.
    session_uuid = start()
    before_shown = alice.post(
        f"/api/practice/sessions/{session_uuid}/finish",
        json={
            "answers": [],
            "checkpoint": {
                "seq": 1,
                "prev_hash": "",
                "snapshot": {"entries": [], "draft": None},
            },
        },
    )
    assert before_shown.status_code == 409
    assert before_shown.get_json()["error"]["code"] == "TIMING_NOT_STARTED"
    shown = show_practice(alice, session_uuid)
    assert shown["timing_started_at"] is not None
    assert shown["server_elapsed_ms"] is not None
    with app.app_context():
        row = db.session.query(PracticeSession).filter_by(uuid=session_uuid).one()
        row.started_at = utcnow() - timedelta(milliseconds=120000)
        # Official timing starts at shown (30s ago), not session creation.
        row.timing_started_at = utcnow() - timedelta(milliseconds=30000)
        db.session.commit()
    modified_origin = alice.get(
        f"/api/practice/sessions/{session_uuid}"
    ).get_json()["session"]["timing_started_at"]

    # Retrying shown is idempotent and never resets the authoritative origin.
    shown_again = show_practice(alice, session_uuid)
    assert shown_again["timing_started_at"] == modified_origin
    assert 29000 <= shown_again["server_elapsed_ms"] <= 31000

    response = finish_practice(
        alice,
        session_uuid,
        [
            {"seq": 1, "inputs": ["张三", "123"], "elapsed_ms": 99999},
            {"seq": 2, "inputs": ["李四", "4567"]},
        ],
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    assert 29000 <= result["duration_ms"] <= 31000
    assert result["speed_cpm"] == 22
    assert 190 <= result["weighted_speed_cpm"] <= 200
    assert result["accuracy"] == 1.0
    # Per-question timing remains informational and cannot exceed the official
    # server duration.
    assert result["answers"][0]["elapsed_ms"] == result["duration_ms"]

    # Client-reported timing fields are rejected explicitly and can never
    # shorten or extend the official duration.
    for field in ("completed_elapsed_ms", "duration_ms"):
        session_uuid = start()
        show_practice(alice, session_uuid)
        state = alice.get(f"/api/practice/sessions/{session_uuid}").get_json()["session"]
        checkpoint = {
            "seq": state["checkpoint_seq"] + 1,
            "prev_hash": state["checkpoint_hash"],
            "snapshot": {"entries": [], "draft": None},
        }
        legacy = alice.post(
            f"/api/practice/sessions/{session_uuid}/finish",
            json={field: 1, "answers": [], "checkpoint": checkpoint},
        )
        assert legacy.status_code == 400, (field, legacy.get_json())
        assert legacy.get_json()["error"]["code"] == "LEGACY_TIMING_FIELD"


def test_competition_invite_code_privacy_rate_limit_and_rules(app, make_user):
    alice, admin, bank = _approved_bank(app, make_user, as_set=True)
    make_user("bob")
    bob = login_as(app, "bob")
    keys = {column["header"]: column["key"] for column in bank["columns"]}
    response = alice.post(
        "/api/competitions",
        json={
            "title": "规则比赛",
            "bank_uuid": bank["uuid"],
            "min_speed_cpm": 1,
            "min_accuracy": 0.9,
            "column_keys": [keys["姓名"], keys["号码"]],
            "visibility": "private",
        },
    )
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    code = comp["join_code"]
    assert alice.post(f"/api/competitions/{comp_uuid}/publish").status_code == 200
    assert bob.get(f"/api/competitions/{comp_uuid}").get_json()["competition"]["join_code"] is None
    assert bob.get("/api/competitions").get_json()["items"] == []
    # A private competition cannot be joined directly without its invite code.
    refused = bob.post(f"/api/competitions/{comp_uuid}/join")
    assert refused.status_code == 403
    assert refused.get_json()["error"]["code"] == "INVITE_CODE_REQUIRED"

    app.config["JOIN_CODE_FAILURE_LIMIT"] = 3
    for _ in range(3):
        response = bob.post("/api/competitions/join", json={"code": "WRONGCODE"})
        assert response.status_code == 404
    blocked = bob.post("/api/competitions/join", json={"code": code})
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After")
    app.extensions["rate_limiter"].clear()
    assert bob.post("/api/competitions/join", json={"code": code}).status_code == 200
    visible_after_join = bob.get("/api/competitions").get_json()["items"]
    assert [item["uuid"] for item in visible_after_join] == [comp_uuid]
    assert visible_after_join[0]["join_code"] is None
    assert alice.post("/api/competitions/join", json={"code": code}).status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200

    started = bob.post(f"/api/competitions/{comp_uuid}/sessions").get_json()
    bob_session = started["session"]["uuid"]
    _age_session(app, bob_session, 60000)
    response = finish_practice(
        bob, bob_session, [{"seq": 1, "inputs": ["张三", "123"]}]
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()["session"]
    # Competitions and practice use the same cell-level rule: this row has two
    # correct cells; the unanswered second row is excluded.
    assert result["correct_count"] == 2
    assert result["answered_count"] == 2
    assert result["accuracy"] == 1.0
    assert result["threshold_met"] is True
    assert result["accuracy_factor"] == 1.0
    assert result["speed_factor"] == 0.0559
    assert result["score"] == 5.6
    assert result["raw_score"] == 5.6
    assert result["duration_ms"] >= 59000

    # An overlong wrong cell can still be submitted; it scores 0 and the
    # threshold is evaluated on the resulting cell accuracy.
    alice_started = alice.post(f"/api/competitions/{comp_uuid}/sessions").get_json()
    assert "session" in alice_started, alice_started
    alice_session = alice_started["session"]["uuid"]
    _age_session(app, alice_session, 60000)
    bad = finish_practice(
        alice, alice_session, [{"seq": 1, "inputs": ["张" * 40, "123"]}]
    )
    assert bad.status_code == 200, bad.get_json()
    result = bad.get_json()["session"]
    assert result["answers"][0]["fields_correct"] == [False, True]
    assert "earned_points" not in result["answers"][0]
    assert result["raw_score"] == 0.0
    assert result["accuracy"] == 0.5
    assert result["accuracy_factor"] == 0.0
    assert result["threshold_met"] is False
    assert result["score"] == 0
    assert alice.post(f"/api/competitions/{comp_uuid}/finish").status_code == 200
    # Once accepted, a retry is an idempotent read of the recorded result even
    # if the competition or request payload changed meanwhile.
    late = finish_practice(
        alice, alice_session, [{"seq": 1, "inputs": ["张三", "123"]}]
    )
    assert late.status_code == 200, late.get_json()
    assert late.get_json()["session"]["score"] == result["score"]
    assert late.get_json()["session"]["duration_ms"] == result["duration_ms"]
    with app.app_context():
        row = db.session.query(Competition).filter_by(uuid=comp_uuid).one()
        participants = db.session.query(CompetitionParticipant).filter_by(
            competition_id=row.id
        ).all()
        assert participants
        assert all(p.status != "in_progress" for p in participants)


def test_finishing_competition_abandons_inflight_attempt(app, make_user):
    alice, _, bank = _approved_bank(app, make_user, as_set=True)
    make_user("bob")
    bob = login_as(app, "bob")
    comp = _start_competition(alice, bank, start=False)
    assert bob.post(f"/api/competitions/{comp['uuid']}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp['uuid']}/start").status_code == 200
    started = bob.post(f"/api/competitions/{comp['uuid']}/sessions").get_json()
    assert started["session"]["status"] == "in_progress"
    assert alice.post(f"/api/competitions/{comp['uuid']}/finish").status_code == 200
    late = bob.post(
        f"/api/practice/sessions/{started['session']['uuid']}/finish",
        json={
            "answers": [],
            "checkpoint": {
                "seq": 1,
                "prev_hash": "",
                "snapshot": {"entries": [], "draft": None},
            },
        },
    )
    assert late.status_code == 409
    assert late.get_json()["error"]["code"] in {"SESSION_FINISHED", "COMPETITION_FINISHED"}
    detail = bob.get(f"/api/competitions/{comp['uuid']}").get_json()["competition"]
    mine = next(p for p in detail["leaderboard"] if p["user"]["username"] == "bob")
    assert mine["status"] == "abandoned"
    assert bob.post(f"/api/competitions/{comp['uuid']}/sessions").status_code == 409


def test_admin_clears_user_rate_limit_state(app, make_user):
    make_user("alice")
    make_user("admin", role="admin")
    admin = login_as(app, "admin")
    full = admin.get("/api/admin/users?q=alice").get_json()["items"][0]
    alice_uuid = full["uuid"]

    # Clear login lock (both the IP+username and IP-wide windows).
    app.config["LOGIN_FAILURE_LIMIT"] = 2
    attacker = app.test_client()
    for _ in range(2):
        assert attacker.post(
            "/api/auth/login", json={"username": "alice", "password": "wrong-pass"}
        ).status_code == 401
    assert attacker.post(
        "/api/auth/login", json={"username": "alice", "password": "password123"}
    ).status_code == 429

    response = admin.post(f"/api/admin/users/{alice_uuid}/clear-limits")
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["ok"] is True
    assert response.get_json()["cleared"] >= 2
    alice = login_as(app, "alice")

    # Clear change-password lock.
    for _ in range(3):
        response = alice.post(
            "/api/auth/change-password",
            json={"current_password": "wrong-pass", "new_password": "newpassword456"},
        )
    assert response.status_code == 429
    response = admin.post(f"/api/admin/users/{alice_uuid}/clear-limits")
    assert response.status_code == 200
    response = alice.post(
        "/api/auth/change-password",
        json={"current_password": "password123", "new_password": "newpassword456"},
    )
    assert response.status_code == 200, response.get_json()

    # Removed compatibility aliases are no longer accepted.
    response = admin.patch(
        f"/api/admin/users/{alice_uuid}", json={"clear_rate_limits": True}
    )
    assert response.status_code == 400
    assert admin.post(f"/api/admin/users/{alice_uuid}/reset-limits").status_code == 404
    assert admin.post(f"/api/admin/users/{alice_uuid}/clear-rate-limit").status_code == 404

    logs = admin.get("/api/admin/audit-logs?action=user.clear_limits").get_json()
    assert logs["pagination"]["total"] >= 1
    assert logs["items"][0]["target_uuid"] == alice_uuid
