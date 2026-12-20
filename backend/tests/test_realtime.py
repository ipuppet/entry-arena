"""Frontend/backend separation, CORS and real-time competition WebSocket tests."""

from __future__ import annotations

import json
import threading
from contextlib import suppress

import pytest
from simple_websocket import Client
from simple_websocket.errors import (
    ConnectionClosed as WebSocketConnectionClosed,
    ConnectionError as WebSocketConnectionError,
)
from werkzeug.serving import make_server

from tests.conftest import create_bank, finish_practice, login_as


FRONTEND_ORIGIN = "http://frontend.test"
COLUMNS = [{"header": "姓名"}, {"header": "号码"}]
ROWS = [["张三", "123"], ["李四", "4567"]]


def _approved_set(app, make_user):
    make_user("alice")
    make_user("bob")
    make_user("admin", role="admin")
    alice = login_as(app, "alice")
    admin = login_as(app, "admin")
    bank = create_bank(
        alice,
        columns=COLUMNS,
        rows=ROWS,
        name="实时测试题库",
        visibility="public",
    )
    assert alice.post(f"/api/banks/{bank['uuid']}/submit").status_code == 200
    assert (
        admin.post(
            f"/api/admin/banks/{bank['uuid']}/review", json={"action": "approve"}
        ).status_code
        == 200
    )
    assert (
        admin.patch(
            f"/api/admin/banks/{bank['uuid']}/competition-set",
            json={"is_competition_set": True},
        ).status_code
        == 200
    )
    return alice, admin, bank


def _open_competition(alice, bank):
    response = alice.post(
        "/api/competitions",
        json={"title": "实时比赛", "bank_uuid": bank["uuid"]},
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["competition"]


def test_competition_blueprint_prefix_and_backend_only_serves_api(app):
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert "/api/competitions" in rules
    assert "/api/competitions/sets" in rules
    assert "/api/competitions/<uuid>" in rules
    assert "/api/competitions/<uuid>/ws" in rules
    # The collection sets route moved under the blueprint prefix.
    assert "/api/competition-sets" not in rules

    # Flask no longer owns the SPA: no static route, no root/catch-all page.
    assert app.static_folder is None
    client = app.test_client()
    assert client.get("/").status_code == 404
    assert client.get("/banks").status_code == 404
    assert client.get("/static/assets/app.js").status_code == 404
    # API is reachable and answers JSON errors.
    assert client.get("/api/auth/me").status_code == 401


def test_cors_credentials_preflight_and_origin_checks(app, make_user):
    app.config["FRONTEND_ORIGINS"] = [FRONTEND_ORIGIN]
    make_user("alice")
    client = app.test_client()

    preflight = client.options(
        "/api/auth/login",
        headers={
            "Origin": FRONTEND_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["Access-Control-Allow-Origin"] == FRONTEND_ORIGIN
    assert preflight.headers["Access-Control-Allow-Credentials"] == "true"
    assert "POST" in preflight.headers["Access-Control-Allow-Methods"]
    assert "Content-Type" in preflight.headers["Access-Control-Allow-Headers"]
    assert "Origin" in preflight.headers.get("Vary", "")

    ok = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123"},
        headers={"Origin": FRONTEND_ORIGIN},
    )
    assert ok.status_code == 200, ok.get_json()
    assert ok.headers["Access-Control-Allow-Origin"] == FRONTEND_ORIGIN
    assert ok.headers["Access-Control-Allow-Credentials"] == "true"

    # Error responses also carry CORS so the browser can read the JSON error.
    bad_password = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "wrong-password"},
        headers={"Origin": FRONTEND_ORIGIN},
    )
    assert bad_password.status_code == 401
    assert bad_password.headers["Access-Control-Allow-Origin"] == FRONTEND_ORIGIN

    evil = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123"},
        headers={"Origin": "http://evil.test"},
    )
    assert evil.status_code == 403
    assert evil.get_json()["error"]["code"] == "CSRF_ORIGIN"
    assert "Access-Control-Allow-Origin" not in evil.headers

    untrusted_get = client.get("/api/auth/me", headers={"Origin": "http://evil.test"})
    assert untrusted_get.status_code == 200
    assert "Access-Control-Allow-Origin" not in untrusted_get.headers


def test_competition_websocket_pushes_personalized_updates(app, make_user):
    app.config["FRONTEND_ORIGINS"] = [FRONTEND_ORIGIN]
    alice, _admin, bank = _approved_set(app, make_user)
    bob = login_as(app, "bob")
    comp = _open_competition(alice, bank)
    uuid = comp["uuid"]
    code = comp["join_code"]

    session_cookie = alice.get_cookie("session").value
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    ws_url = f"ws://127.0.0.1:{port}/api/competitions/{uuid}/ws"
    headers = {"Origin": FRONTEND_ORIGIN, "Cookie": f"session={session_cookie}"}
    ws = None
    try:
        # Handshake guards reject missing authentication and untrusted origins
        # before the WebSocket upgrade is accepted.
        with pytest.raises(WebSocketConnectionError) as unauthorized:
            Client.connect(ws_url, headers={"Origin": FRONTEND_ORIGIN})
        assert unauthorized.value.status_code == 401
        with pytest.raises(WebSocketConnectionError) as bad_origin:
            Client.connect(
                ws_url,
                headers={"Origin": "http://evil.test", "Cookie": headers["Cookie"]},
            )
        assert bad_origin.value.status_code == 403

        ws = Client.connect(ws_url, headers=headers)
        message = json.loads(ws.receive(timeout=3))
        assert message["type"] == "competition"
        assert message["competition"]["uuid"] == uuid
        assert message["competition"]["status"] == "draft"
        # Creator-only invite code is present in this viewer's snapshot.
        assert message["competition"]["join_code"] == code

        # publish (REST) -> the creator's socket receives the new snapshot.
        assert alice.post(f"/api/competitions/{uuid}/publish").status_code == 200
        message = json.loads(ws.receive(timeout=3))
        assert message["type"] == "competition"
        assert message["competition"]["status"] == "open"
        assert message["competition"]["participant_count"] == 0
        assert message["competition"]["leaderboard"] == []

        # A participant joining is pushed to the creator's open socket.
        assert bob.post(f"/api/competitions/{uuid}/join").status_code == 200
        message = json.loads(ws.receive(timeout=3))
        assert message["competition"]["participant_count"] == 1
        assert {row["user"]["username"] for row in message["competition"]["leaderboard"]} == {
            "bob"
        }

        assert alice.post(f"/api/competitions/{uuid}/start").status_code == 200
        message = json.loads(ws.receive(timeout=3))
        assert message["competition"]["status"] == "running"

        # Starting and finishing an attempt (practice API) both update the room.
        response = bob.post(f"/api/competitions/{uuid}/sessions")
        assert response.status_code == 201, response.get_json()
        session_uuid = response.get_json()["session"]["uuid"]
        message = json.loads(ws.receive(timeout=3))
        bob_row = next(r for r in message["competition"]["leaderboard"] if r["user"]["username"] == "bob")
        assert bob_row["status"] == "in_progress"

        response = finish_practice(bob, session_uuid, [])
        assert response.status_code == 200, response.get_json()
        message = json.loads(ws.receive(timeout=3))
        # Bob was the only participant: his finish closes the room and the
        # auto-finish snapshot is pushed over the open socket.
        assert message["competition"]["status"] == "finished"
        bob_row = next(r for r in message["competition"]["leaderboard"] if r["user"]["username"] == "bob")
        assert bob_row["status"] == "finished"
        assert bob_row["score"] == 0

        # Deleting the room pushes a removal event and closes the socket.
        assert alice.delete(f"/api/competitions/{uuid}").status_code == 200
        message = json.loads(ws.receive(timeout=3))
        assert message == {"type": "competition_removed", "uuid": uuid}
        with suppress(WebSocketConnectionClosed, OSError):
            ws.close()
        ws = None
    finally:
        if ws is not None:
            with suppress(WebSocketConnectionClosed, OSError):
                ws.close()
        server.shutdown()
        thread.join(timeout=5)
