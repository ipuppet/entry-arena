"""Shared Flask extension instances."""

from __future__ import annotations

from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sock import Sock
from flask_sqlalchemy import SQLAlchemy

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
    try:
        id_part, version_part = raw.split(":", 1)
        user = db.session.get(User, int(id_part))
        expected_version = int(version_part)
    except (TypeError, ValueError):
        return None
    # Disabled accounts and password changes/resets invalidate session tokens
    # through session_version.
    if (
        user is None
        or not user.is_active
        or user.session_version != expected_version
    ):
        return None
    return user
