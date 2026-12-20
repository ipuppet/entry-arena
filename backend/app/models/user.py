"""User model."""

from __future__ import annotations

import uuid as uuid_lib

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.utils import to_iso, utcnow

ROLE_USER = "user"
ROLE_REVIEWER = "reviewer"
ROLE_ADMIN = "admin"
ROLES = (ROLE_USER, ROLE_REVIEWER, ROLE_ADMIN)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(32), unique=True, nullable=False, default=lambda: uuid_lib.uuid4().hex)
    username = db.Column(db.String(32), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    nickname = db.Column(db.String(32), nullable=False)
    branch = db.Column(db.String(64), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="user")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    # Bumped on password changes/resets and account disablement so existing
    # session and remember cookies stop authenticating immediately.
    session_version = db.Column(
        db.Integer, nullable=False, default=0, server_default="0"
    )
    # Whether practice / competition attempts should highlight wrong cells
    # immediately after each committed row.
    show_error_hints = db.Column(db.Boolean, nullable=False, default=True)
    # Whether an attempt may reopen an already committed row and change it
    # before the session is finished.  Competitions can override this.
    allow_answer_revision = db.Column(
        db.Boolean, nullable=False, default=True, server_default="1"
    )
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    def get_id(self) -> str:
        # Flask-Login stores this string in the session and (with remember)
        # in the signed remember cookie.  The version segment lets the user
        # loader reject cookies issued before a password change/reset.
        return f"{self.id}:{self.session_version}"

    def invalidate_sessions(self) -> None:
        self.session_version = (self.session_version or 0) + 1

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_reviewer(self) -> bool:
        return self.role == ROLE_REVIEWER

    @property
    def can_review(self) -> bool:
        """May review banks and designate/remove competition sets."""
        return self.role in (ROLE_ADMIN, ROLE_REVIEWER)

    def to_dict(self) -> dict:
        return {
            "uuid": self.uuid,
            "username": self.username,
            "nickname": self.nickname,
            "branch": self.branch,
            "role": self.role,
            "is_active": self.is_active,
            "show_error_hints": bool(self.show_error_hints),
            "allow_answer_revision": bool(self.allow_answer_revision),
            "created_at": to_iso(self.created_at),
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User {self.username}>"
