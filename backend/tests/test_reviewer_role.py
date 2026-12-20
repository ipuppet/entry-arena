"""Role-based access control for the reviewer (题库审核员) role."""

from __future__ import annotations

from app.extensions import db

from tests.conftest import create_bank, login_as


COLUMNS = [{"header": "姓名"}, {"header": "号码"}]
ROWS = [["张三", "123"]]


def _setup(app, make_user):
    make_user("alice")
    make_user("bob")
    reviewer_uuid = make_user("carol", role="reviewer")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    reviewer = login_as(app, "carol")
    admin = login_as(app, "admin")
    bob = login_as(app, "bob")
    return alice, reviewer, admin, bob, reviewer_uuid


def test_reviewer_can_review_and_designate_competition_sets(app, make_user):
    alice, reviewer, admin, _bob, _ = _setup(app, make_user)

    bank = create_bank(alice, columns=COLUMNS, rows=ROWS)
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200

    # Reviewer sees the pending bank in the review list and its details.
    response = reviewer.get("/api/admin/banks?status=pending")
    assert response.status_code == 200, response.get_json()
    assert any(item["uuid"] == bank["uuid"] for item in response.get_json()["items"])
    assert reviewer.get(f"/api/admin/banks/{bank['uuid']}").status_code == 200

    # Reviewer can approve.
    response = reviewer.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["bank"]["status"] == "approved"

    # Reviewer can designate/remove a competition set.
    response = reviewer.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": True},
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["bank"]["is_competition_set"] is True
    response = reviewer.patch(
        f"/api/admin/banks/{bank['uuid']}/competition-set",
        json={"is_competition_set": False},
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["bank"]["is_competition_set"] is False

    # Reviewer can reject a pending bank with a reason.
    bank2 = create_bank(alice, columns=COLUMNS, rows=ROWS, name="待驳回题库")
    assert alice.post(f"/api/banks/{bank2['uuid']}/submit").status_code == 200
    response = reviewer.post(
        f"/api/admin/banks/{bank2['uuid']}/review",
        json={"action": "reject", "reason": "题目不合规"},
    )
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["bank"]["status"] == "rejected"

    # Reviewer actions are attributed in the audit log visible to admins.
    logs = admin.get("/api/admin/audit-logs").get_json()["items"]
    review_log = next(
        item
        for item in logs
        if item["action"] == "bank.review" and item["target_uuid"] == bank["uuid"]
    )
    assert review_log["actor"]["username"] == "carol"
    assert any(
        item["action"] == "competition_set.update" and item["actor"]["username"] == "carol"
        for item in logs
    )

    # Reviewer is still not an admin: deleting someone else's bank stays forbidden.
    assert reviewer.delete(f"/api/banks/{bank['uuid']}").status_code == 403


def test_reviewer_cannot_manage_users_or_read_audit_logs(app, make_user):
    _alice, reviewer, _admin, _bob, reviewer_uuid = _setup(app, make_user)
    target_uuid = _lookup_uuid(app, "bob")

    for method, path, payload in [
        ("get", "/api/admin/users", None),
        ("patch", f"/api/admin/users/{target_uuid}", {"role": "admin"}),
        ("patch", f"/api/admin/users/{target_uuid}", {"is_active": False}),
        ("post", f"/api/admin/users/{target_uuid}/reset-password", {"new_password": "newpassword456"}),
        ("post", f"/api/admin/users/{target_uuid}/clear-limits", None),
        ("get", "/api/admin/audit-logs", None),
    ]:
        response = getattr(reviewer, method)(path, json=payload)
        assert response.status_code == 403, (method, path, response.get_json())
        assert response.get_json()["error"]["code"] == "FORBIDDEN"

    # The reviewer's own role stays unchanged and cannot be escalated.
    assert reviewer.get("/api/auth/me").get_json()["user"]["role"] == "reviewer"


def test_admin_can_assign_and_remove_reviewer_role(app, make_user):
    _alice, _reviewer, admin, _bob, _ = _setup(app, make_user)
    bob_uuid = _lookup_uuid(app, "bob")

    response = admin.patch(f"/api/admin/users/{bob_uuid}", json={"role": "reviewer"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["user"]["role"] == "reviewer"
    bob = login_as(app, "bob")
    assert bob.get("/api/admin/banks").status_code == 200
    assert bob.get("/api/admin/users").status_code == 403

    response = admin.patch(f"/api/admin/users/{bob_uuid}", json={"role": "user"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["user"]["role"] == "user"
    bob = login_as(app, "bob")
    assert bob.get("/api/admin/banks").status_code == 403

    response = admin.patch(f"/api/admin/users/{bob_uuid}", json={"role": "owner"})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_regular_user_still_cannot_review(app, make_user):
    _alice, _reviewer, _admin, bob, _ = _setup(app, make_user)
    assert bob.get("/api/admin/banks").status_code == 403
    assert bob.get("/api/admin/banks/00000000").status_code == 403
    assert bob.get("/api/admin/audit-logs").status_code == 403


def _lookup_uuid(app, username):
    from sqlalchemy import select

    from app.models.user import User

    with app.app_context():
        return db.session.scalar(select(User.uuid).where(User.username == username))
