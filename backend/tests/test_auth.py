"""Authentication and account status."""

from __future__ import annotations

from tests.conftest import login_as, register


def test_register_login_logout(app):
    client = app.test_client()
    user = register(client, "alice")
    assert user["username"] == "alice"
    assert "password_hash" not in user
    assert client.get("/api/auth/me").get_json()["user"]["username"] == "alice"
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    assert client.post(
        "/api/auth/login", json={"username": "alice", "password": "wrong-password"}
    ).status_code == 401
    login_as(app, "alice")


def test_disabled_user_is_blocked_and_admin_cannot_demote_self(app, make_user):
    bob_uuid = make_user("bob")
    make_user("admin", role="admin")
    bob = login_as(app, "bob")
    admin = login_as(app, "admin")

    response = admin.patch(f"/api/admin/users/{bob_uuid}", json={"is_active": False})
    assert response.status_code == 200
    assert bob.get("/api/auth/me").status_code == 401
    assert bob.post(
        "/api/auth/login", json={"username": "bob", "password": "password123"}
    ).status_code == 403
    assert bob.get("/api/admin/users").status_code == 401

    me = admin.get("/api/auth/me").get_json()["user"]
    response = admin.patch(f"/api/admin/users/{me['uuid']}", json={"role": "user"})
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "SELF_MODIFICATION"
