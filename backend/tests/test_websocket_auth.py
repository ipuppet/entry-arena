"""Database-free regression test for the competition WebSocket handshake guard."""

from __future__ import annotations

import threading
from contextlib import suppress

import pytest
from simple_websocket import Client
from simple_websocket.errors import (
    ConnectionClosed as WebSocketConnectionClosed,
    ConnectionError as WebSocketConnectionError,
)
from werkzeug.serving import make_server

from app import create_app


ORIGIN = "http://frontend.test"


def test_competition_websocket_handshake_requires_login():
    # No user query is made for anonymous handshakes, so this runs without a
    # live PostgreSQL instance while still exercising the real HTTP upgrade.
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://x@127.0.0.1:1/x",
            "FRONTEND_ORIGINS": [ORIGIN],
        }
    )
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ws_url = f"ws://127.0.0.1:{server.server_port}/api/competitions/any-uuid/ws"
    ws = None
    try:
        with pytest.raises(WebSocketConnectionError) as denied:
            Client.connect(ws_url, headers={"Origin": ORIGIN})
        assert denied.value.status_code == 401

        with pytest.raises(WebSocketConnectionError) as bad_origin:
            Client.connect(ws_url, headers={"Origin": "http://evil.test"})
        assert bad_origin.value.status_code == 403
    finally:
        if ws is not None:
            with suppress(WebSocketConnectionClosed, OSError):
                ws.close()
        server.shutdown()
        thread.join(timeout=5)
