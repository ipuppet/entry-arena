"""Regression tests for the session, concurrency, proxy and limiter fixes."""

from __future__ import annotations

import time
from collections import deque

from flask import jsonify, request

from app import create_app
from app.extensions import db
from app.models.user import User
from app.rate_limit import SlidingWindowLimiter
from app.realtime import CompetitionHub
from tests.conftest import create_bank, login_as, register


def _user_by_name(app, username):
    with app.app_context():
        return db.session.scalar(
            db.select(User).where(User.username == username)
        )


def test_password_change_invalidates_old_sessions_and_remember_cookie(app, make_user):
    make_user("alice")
    current = login_as(app, "alice")
    other = app.test_client()
    login = other.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123", "remember": True},
    )
    assert login.status_code == 200
    assert other.get_cookie("remember_token") is not None

    response = current.post(
        "/api/auth/change-password",
        json={"current_password": "password123", "new_password": "newpassword456"},
    )
    assert response.status_code == 200, response.get_json()
    # The request that changed the password keeps working with its refreshed
    # session cookie; old sessions and old remember cookies are rejected.
    assert current.get("/api/auth/me").status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    assert (
        app.test_client()
        .post(
            "/api/auth/login",
            json={"username": "alice", "password": "password123"},
        )
        .status_code
        == 401
    )
    login_as(app, "alice", "newpassword456")
    assert _user_by_name(app, "alice").session_version == 1


def test_legacy_unversioned_session_id_is_rejected(app, make_user):
    make_user("alice")
    user = _user_by_name(app, "alice")
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(user.id)
        session["_fresh"] = True
    assert client.get("/api/auth/me").status_code == 401


def test_admin_disable_and_reenable_does_not_revive_old_sessions(app, make_user):
    bob_uuid = make_user("bob")
    make_user("admin", role="admin")
    admin = login_as(app, "admin")
    bob = login_as(app, "bob")
    assert bob.get("/api/auth/me").status_code == 200

    assert (
        admin.patch(f"/api/admin/users/{bob_uuid}", json={"is_active": False}).status_code
        == 200
    )
    assert bob.get("/api/auth/me").status_code == 401
    assert (
        admin.patch(f"/api/admin/users/{bob_uuid}", json={"is_active": True}).status_code
        == 200
    )
    # Re-enabling must not make the pre-disable cookie valid again.
    assert bob.get("/api/auth/me").status_code == 401
    login_as(app, "bob")


def test_username_is_case_insensitive(app):
    client = app.test_client()
    user = register(client, username="Alice")
    assert user["username"] == "alice"
    duplicate = client.post(
        "/api/auth/register",
        json={
            "username": "aLiCe",
            "password": "password123",
            "nickname": "另一人",
            "branch": "测试支行",
        },
    )
    assert duplicate.status_code == 409
    login = app.test_client().post(
        "/api/auth/login", json={"username": "ALICE", "password": "password123"}
    )
    assert login.status_code == 200, login.get_json()
    assert login.get_json()["user"]["username"] == "alice"


def test_trusted_proxy_hops_rewrites_remote_addr_only_when_configured(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'proxy.db'}",
            "TRUSTED_PROXY_HOPS": 1,
        }
    )

    @app.get("/_test/ip")
    def _ip():
        return jsonify({"ip": request.remote_addr})

    client = app.test_client()
    proxied = client.get("/_test/ip", headers={"X-Forwarded-For": "203.0.113.9"})
    assert proxied.get_json()["ip"] == "203.0.113.9"
    # Without the header the direct peer address is still used.
    direct = client.get("/_test/ip")
    assert direct.get_json()["ip"] == "127.0.0.1"


def test_origin_check_compares_scheme_not_only_netloc(app, make_user):
    make_user("alice")
    client = app.test_client()
    evil_scheme = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123"},
        headers={"Origin": "https://localhost"},
    )
    assert evil_scheme.status_code == 403
    assert evil_scheme.get_json()["error"]["code"] == "CSRF_ORIGIN"
    allowed = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123"},
        headers={"Origin": "http://localhost"},
    )
    assert allowed.status_code == 200, allowed.get_json()


def test_limiter_atomic_reservation_release_and_expiry_cleanup():
    limiter = SlidingWindowLimiter()
    assert limiter.retry_after("missing", 2, 60) is None
    assert "missing" not in limiter._events

    allowed, retry, token = limiter.try_reserve("key", 1, 60)
    assert allowed is True and retry is None and token is not None
    second_allowed, second_retry, second_token = limiter.try_reserve("key", 1, 60)
    assert second_allowed is False and second_retry >= 1 and second_token is None
    limiter.release("key", token)
    assert "key" not in limiter._events
    assert limiter.try_reserve("key", 1, 60)[0] is True

    limiter._events["old"] = deque([time.monotonic() - 5])
    limiter._windows["old"] = 1
    assert limiter.retry_after("old", 5, 1) is None
    assert "old" not in limiter._events and "old" not in limiter._windows


def test_preview_flag_must_be_a_real_boolean(app, make_user):
    make_user("alice")
    client = login_as(app, "alice")
    bank = create_bank(
        client,
        columns=[{"header": "姓名"}, {"header": "号码"}],
        rows=[["张三", "123"]],
    )
    bad = client.post(
        "/api/practice/sessions",
        json={"bank_uuid": bank["uuid"], "preview": "false"},
    )
    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "VALIDATION_ERROR"
    ok = client.post(
        "/api/practice/sessions",
        json={"bank_uuid": bank["uuid"], "preview": True},
    )
    assert ok.status_code == 200
    assert ok.get_json()["preview"] is True
    assert client.get("/api/practice/sessions").get_json()["pagination"]["total"] == 0


def test_competition_hub_connection_limits_and_revocation():
    hub = CompetitionHub(max_per_user=1, max_total=2)
    first = hub.subscribe("comp-a", user_id=1)
    assert first is not None
    assert hub.subscribe("comp-a", user_id=1) is None
    second = hub.subscribe("comp-b", user_id=2)
    assert second is not None
    assert hub.subscribe("comp-c", user_id=3) is None

    hub.revoke_user(1)
    assert first.revoked.is_set() and first.changed.is_set()
    assert not second.revoked.is_set()

    hub.unsubscribe("comp-a", first)
    third = hub.subscribe("comp-c", user_id=3)
    assert third is not None
    assert hub.total_subscribers == 2
    hub.unsubscribe("comp-b", second)
    hub.unsubscribe("comp-c", third)
    assert hub.total_subscribers == 0
