"""Competition creators may choose their own private question banks."""

from __future__ import annotations

from tests.conftest import create_bank, login_as, register

COLUMNS = [{"header": "姓名"}, {"header": "金额"}]
ROWS = [["张三", "1250.50"], ["李四", "0.99"]]


def _keys(bank):
    return {column["header"]: column["key"] for column in bank["columns"]}


def _create_comp(client, bank_uuid, title="私有套题比赛", **extra):
    return client.post(
        "/api/competitions",
        json={"title": title, "bank_uuid": bank_uuid, **extra},
    )


def test_own_private_bank_can_be_used_and_participants_can_answer(app, make_user):
    make_user("alice")
    make_user("bob")
    alice = login_as(app, "alice")
    bob = login_as(app, "bob")

    bank = create_bank(
        alice,
        columns=COLUMNS,
        rows=ROWS,
        name="我的私有套题",
        visibility="private",
    )
    assert bank["status"] == "ready"
    assert bank["visibility"] == "private"
    assert bank["is_competition_set"] is False

    # Every logged-in user sees admin-designated sets plus their own banks;
    # Bob cannot see or use Alice's private bank.
    alice_sets = alice.get("/api/competitions/sets").get_json()["items"]
    assert [item["uuid"] for item in alice_sets] == [bank["uuid"]]
    assert alice_sets[0]["visibility"] == "private"
    assert bob.get("/api/competitions/sets").get_json()["items"] == []

    refused = _create_comp(bob, bank["uuid"], title="偷用私有题库")
    assert refused.status_code == 409
    assert refused.get_json()["error"]["code"] == "BANK_NOT_AVAILABLE"

    response = _create_comp(
        alice,
        bank["uuid"],
        column_keys=[_keys(bank)["姓名"], _keys(bank)["金额"]],
    )
    assert response.status_code == 201, response.get_json()
    comp = response.get_json()["competition"]
    comp_uuid = comp["uuid"]
    assert comp["bank_uuid"] == bank["uuid"]
    assert comp["bank_name"] == "我的私有套题"
    assert [column["header"] for column in comp["columns"]] == ["姓名", "金额"]
    assert comp["status"] == "draft"
    published = alice.post(f"/api/competitions/{comp_uuid}/publish")
    assert published.status_code == 200, published.get_json()

    # Once the competition is live, its set content is locked.
    edited = alice.put(
        f"/api/banks/{bank['uuid']}/questions",
        json={"columns": bank["columns"], "questions": [{"values": ["王五", "1.00"]}]},
    )
    assert edited.status_code == 409
    assert edited.get_json()["error"]["code"] == "BANK_IN_USE"
    renamed = alice.put(f"/api/banks/{bank['uuid']}", json={"name": "改名"})
    assert renamed.status_code == 409
    assert renamed.get_json()["error"]["code"] == "BANK_IN_USE"

    assert bob.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/join").status_code == 200
    assert alice.post(f"/api/competitions/{comp_uuid}/start").status_code == 200

    # The participant still cannot view the private bank through the bank /
    # ordinary-practice APIs; only the joined competition grants the attempt.
    assert bob.get(f"/api/banks/{bank['uuid']}").status_code == 404
    assert bob.post(
        "/api/practice/sessions", json={"bank_uuid": bank["uuid"]}
    ).status_code == 404
    visible_uuids = [
        item["uuid"] for item in bob.get("/api/banks?scope=all").get_json()["items"]
    ]
    assert bank["uuid"] not in visible_uuids

    started = bob.post(f"/api/competitions/{comp_uuid}/sessions")
    assert started.status_code == 201, started.get_json()
    attempt = started.get_json()
    assert [question["values"] for question in attempt["questions"]] == ROWS
    assert [column["header"] for column in attempt["columns"]] == ["姓名", "金额"]
    assert attempt["session"]["bank_name"] == "我的私有套题"


def test_own_approved_public_bank_needs_no_admin_designation(app, make_user):
    make_user("alice")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bob = app.test_client()
    register(bob, "bob")

    bank = create_bank(
        alice,
        columns=COLUMNS,
        rows=ROWS,
        name="自己的公开题库",
        visibility="public",
    )
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert admin.post(
        f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
    ).status_code == 200

    # Not designated by an admin and not used by anyone else: Alice may still
    # choose her own approved bank, Bob may not.
    assert _create_comp(alice, bank["uuid"]).status_code == 201
    refused = _create_comp(bob, bank["uuid"], title="使用他人未指定题库")
    assert refused.status_code == 409
    assert refused.get_json()["error"]["code"] == "BANK_NOT_AVAILABLE"


def test_empty_private_bank_is_not_selectable(app, make_user):
    make_user("alice")
    alice = login_as(app, "alice")
    response = alice.post(
        "/api/banks",
        json={"name": "空私有题库", "visibility": "private", "columns": COLUMNS},
    )
    assert response.status_code == 201
    bank = response.get_json()["bank"]

    assert alice.get("/api/competitions/sets").get_json()["items"] == []
    refused = _create_comp(alice, bank["uuid"])
    assert refused.status_code == 409
    assert refused.get_json()["error"]["code"] == "EMPTY_BANK"
