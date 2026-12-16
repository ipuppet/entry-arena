"""Shared Flask extension instances and SQLite connection tuning."""

from __future__ import annotations

import sqlite3

from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sock import Sock
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
sock = Sock()

# JSON API only: never redirect to an HTML login page.
login_manager.login_view = None


@login_manager.unauthorized_handler
def _unauthorized():
    return {"error": {"code": "UNAUTHORIZED", "message": "请先登录"}}, 401


@login_manager.user_loader
def _load_user(user_id: str):
    from app.models.user import User

    raw = str(user_id)
    id_part, separator, version_part = raw.partition(":")
    if not separator:
        # Legacy session/remember cookies have no version segment and must
        # not survive the session-version hardening rollout.
        return None
    try:
        user = db.session.get(User, int(id_part))
        expected_version = int(version_part)
    except (TypeError, ValueError):
        return None
    # A disabled account must lose access even if an old session cookie exists,
    # and every password change/reset invalidates older session versions.
    if (
        user is None
        or not user.is_active
        or user.session_version != expected_version
    ):
        return None
    return user


@event.listens_for(Engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, connection_record):  # pragma: no cover - trivial
    """Enable foreign keys and WAL for every SQLite connection.

    Foreign keys are off by default in SQLite and several `ON DELETE` rules
    depend on them; WAL improves concurrent read/write behaviour.
    """
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            # In-memory databases cannot use WAL; ignore the error there.
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()
