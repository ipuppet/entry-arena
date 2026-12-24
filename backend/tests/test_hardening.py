"""Regression tests for the session, concurrency, proxy and limiter fixes."""

from __future__ import annotations

import threading
import time

from flask import jsonify, request

from app import create_app
from app.extensions import db
from app.models.user import User
from app.infra.locks import distributed_lock
from app.infra.rate_limit import SlidingWindowLimiter
from app.infra.realtime import CompetitionHub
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


def test_unversioned_session_id_is_rejected(app, make_user):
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


def test_trusted_proxy_hops_rewrites_remote_addr_only_when_configured(test_database_url):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": test_database_url,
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


def test_limiter_atomic_reservation_release_and_expiry_cleanup(app):
    redis = app.extensions["redis"]
    prefix = f"{app.config['REDIS_KEY_PREFIX']}:rl"
    limiter = SlidingWindowLimiter(redis, key_prefix=prefix)
    assert limiter.retry_after("missing", 2, 60) is None
    assert not redis.exists(limiter._key("missing"))

    allowed, retry, token = limiter.try_reserve("key", 1, 60)
    assert allowed is True and retry is None and token is not None
    # The state is visible through a second limiter instance backed by Redis.
    other = SlidingWindowLimiter(redis, key_prefix=prefix)
    second_allowed, second_retry, second_token = other.try_reserve("key", 1, 60)
    assert second_allowed is False and second_retry >= 1 and second_token is None
    assert redis.zcard(limiter._key("key")) == 1
    limiter.release("key", token)
    assert redis.zcard(limiter._key("key")) == 0
    assert limiter.try_reserve("key", 1, 60)[0] is True

    # Read-only checks prune expired members and remove empty keys.
    now_ms = int(time.time() * 1000)
    redis.zadd(limiter._key("old"), {"stale": now_ms - 5000})
    assert limiter.retry_after("old", 5, 1) is None
    assert not redis.exists(limiter._key("old"))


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


def test_competition_hub_connection_limits_and_revocation(app):
    redis = app.extensions["redis"]
    prefix = f"{app.config['REDIS_KEY_PREFIX']}:hub-limits"
    hub = CompetitionHub(redis, key_prefix=prefix, max_per_user=1, max_total=2)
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


def test_redis_hub_delivers_messages_across_independent_instances(app):
    redis = app.extensions["redis"]
    prefix = f"{app.config['REDIS_KEY_PREFIX']}:hub-cross"
    publisher = CompetitionHub(redis, key_prefix=prefix)
    subscriber_hub = CompetitionHub(redis, key_prefix=prefix)
    subscription = subscriber_hub.subscribe("comp-x", user_id=7)
    assert subscription is not None
    try:
        publisher.publish("comp-x")
        assert subscription.changed.wait(timeout=2.0)
        subscription.changed.clear()
        publisher.revoke_user(7)
        assert subscription.revoked.wait(timeout=2.0)
    finally:
        subscriber_hub.unsubscribe("comp-x", subscription)


def test_redis_distributed_lock_serializes_workers(app):
    active = 0
    max_active = 0
    state_lock = threading.Lock()
    errors = []

    def worker():
        nonlocal active, max_active
        try:
            with app.app_context():
                with distributed_lock("hardening-test", wait=5):
                    with state_lock:
                        active += 1
                        max_active = max(max_active, active)
                    time.sleep(0.05)
                    with state_lock:
                        active -= 1
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors
    assert max_active == 1
