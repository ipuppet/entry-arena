"""Shared fixtures and small API helpers."""

from __future__ import annotations

import os

import pytest

# Tests need a local Redis (database index 15 by default) for the shared
# limiter, distributed locks and WebSocket pub/sub.  Set TEST_REDIS_URL to
# point at a dedicated instance/database.
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL") or "redis://127.0.0.1:6379/15"
os.environ.setdefault("REDIS_URL", TEST_REDIS_URL)

from app import create_app
from app.extensions import db
from app.models.user import User
from app.utils import utcnow

# Tests run against a dedicated PostgreSQL database.  Point TEST_DATABASE_URL
# at a scratch database: every test drops and recreates all tables.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


def _require_test_database_url():
    if not TEST_DATABASE_URL:
        raise RuntimeError(
            "测试需要 PostgreSQL：请设置 TEST_DATABASE_URL，例如 "
            "TEST_DATABASE_URL=postgresql+psycopg://entry_arena:密码@127.0.0.1:5432/entry_arena_test"
        )
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def test_database_url():
    return _require_test_database_url()


@pytest.fixture
def app(test_database_url):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": test_database_url,
        }
    )
    with app.app_context():
        db.session.remove()
        db.drop_all()
        db.create_all()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def make_user(app):
    def _make(
        username="alice",
        password="password123",
        role="user",
        nickname=None,
    ):
        with app.app_context():
            user = User(
                username=username,
                nickname=nickname or username,
                branch="测试支行",
                role=role,
                is_active=True,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            return user.uuid

    return _make


def login_as(app, username="alice", password="password123"):
    client = app.test_client()
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.get_json()
    return client


def register(client, username="alice", password="password123"):
    response = client.post(
        "/api/auth/register",
        json={
            "username": username,
            "password": password,
            "nickname": username,
            "branch": "测试支行",
        },
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["user"]


def create_bank(
    client,
    *,
    columns,
    rows,
    name="测试题库",
    visibility="public",
):
    response = client.post(
        "/api/banks",
        json={"name": name, "visibility": visibility, "columns": columns},
    )
    assert response.status_code == 201, response.get_json()
    bank = response.get_json()["bank"]
    response = client.put(
        f"/api/banks/{bank['uuid']}/questions",
        json={"columns": bank["columns"], "questions": [{"values": row} for row in rows]},
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["bank"]


def show_practice(client, session_uuid):
    """Acknowledge that the questions are visible and start server timing."""
    response = client.post(f"/api/practice/sessions/{session_uuid}/shown")
    assert response.status_code == 200, response.get_json()
    return response.get_json()["session"]


def finish_practice(client, session_uuid, answers, *, checkpoint=None):
    """Submit a practice attempt using a valid terminal checkpoint.

    Tests that care about timing age ``timing_started_at`` (via ``_age_session``)
    before calling this helper; otherwise the shown receipt is sent first.
    """
    if checkpoint is None:
        response = client.get(f"/api/practice/sessions/{session_uuid}")
        assert response.status_code == 200, response.get_json()
        state = response.get_json()["session"]
        if state["status"] == "in_progress":
            if state["timing_started_at"] is None:
                state = show_practice(client, session_uuid)
            checkpoint = {
                "seq": state["checkpoint_seq"] + 1,
                "prev_hash": state["checkpoint_hash"],
                "snapshot": {
                    "entries": [dict(answer) for answer in answers],
                    "draft": None,
                },
            }
    return client.post(
        f"/api/practice/sessions/{session_uuid}/finish",
        json={"answers": answers, "checkpoint": checkpoint},
    )
