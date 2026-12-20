"""Admin user management: role/active changes, password resets and limit clearing."""

from __future__ import annotations

import threading
from functools import wraps

from flask import current_app
from sqlalchemy import func, or_, select

from app.errors import ApiError
from app.extensions import db
from app.infra.rate_limit import limiter_from_app
from app.infra.realtime import revoke_user_sockets
from app.models.user import ROLES, User
from app.services import audit_service
from app.utils import clean_password, paginated

# Serialize role/active/reset changes so the last-admin check and account
# disablement cannot race with another admin request in this worker.
_ADMIN_USER_LOCK = threading.RLock()


def _admin_user_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _ADMIN_USER_LOCK:
            return func(*args, **kwargs)

    return wrapper


def _require_user(uuid: str) -> User:
    user = db.session.scalar(select(User).where(User.uuid == uuid))
    if user is None:
        raise ApiError("USER_NOT_FOUND", "用户不存在", 404)
    return user


def list_users(page: int, page_size: int, query: str = "") -> dict:
    stmt = select(User)
    if query:
        stmt = stmt.where(
            or_(
                User.username.contains(query, autoescape=True),
                User.nickname.contains(query, autoescape=True),
            )
        )
    stmt = stmt.order_by(User.id.asc())
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return paginated([u.to_dict() for u in rows], page, page_size, total)


@_admin_user_serialized
def update_user(actor: User, uuid: str, data: dict) -> User:
    user = _require_user(uuid)
    if "role" not in data and "is_active" not in data:
        raise ApiError("VALIDATION_ERROR", "没有可修改的字段", 400)

    new_role = data.get("role", user.role)
    if new_role not in ROLES:
        raise ApiError("VALIDATION_ERROR", "role 只能是 user、reviewer 或 admin", 400)
    new_active = data.get("is_active", user.is_active)
    if not isinstance(new_active, bool):
        raise ApiError("VALIDATION_ERROR", "is_active 必须是布尔值", 400)

    loses_admin = user.role == "admin" and user.is_active and (
        new_role != "admin" or not new_active
    )
    if loses_admin:
        if user.id == actor.id:
            raise ApiError("SELF_MODIFICATION", "不能降低或禁用当前登录的管理员账号", 409)
        other_admins = db.session.scalar(
            select(func.count(User.id)).where(
                User.role == "admin", User.is_active.is_(True), User.id != user.id
            )
        )
        if not other_admins:
            raise ApiError("LAST_ADMIN", "至少需要保留一名可用的管理员", 409)

    old_role, old_active = user.role, user.is_active
    if old_active != new_active:
        # Disabling (or later re-enabling) an account must invalidate every
        # session and remember cookie issued before the state change.
        user.invalidate_sessions()
    user.role = new_role
    user.is_active = new_active
    if old_role != new_role or old_active != new_active:
        audit_service.record(
            actor,
            "user.update",
            "user",
            user.uuid,
            {
                "username": user.username,
                "role_from": old_role,
                "role_to": new_role,
                "is_active_from": old_active,
                "is_active_to": new_active,
            },
        )
    db.session.commit()
    if old_active and not new_active:
        revoke_user_sockets(user.id)
    return user


def clear_user_rate_limits(user: User) -> int:
    """Clear in-memory rate-limit windows associated with one user.

    Login failures are keyed by IP + username, change-password failures by
    user id and invite-code failures by IP + user id.  Once the matching login
    keys are found, also clear the corresponding IP-wide login window: without
    that the user would still be blocked by ``login-ip:<ip>``.
    """
    limiter = limiter_from_app(current_app._get_current_object())
    username = user.username
    login_suffix = f":{username}"
    change_key = f"change-password:{user.id}"
    join_suffix = f":{user.id}"
    matched_ips: set[str] = set()

    def is_user_key(key: str) -> bool:
        if key == change_key:
            return True
        if key.startswith("login:") and key.endswith(login_suffix):
            matched_ips.add(key[len("login:") : -len(login_suffix)])
            return True
        if key.startswith("join-code:") and key.endswith(join_suffix):
            return True
        return False

    cleared = limiter.reset_matching(is_user_key)
    for ip in matched_ips:
        limiter.reset(f"login-ip:{ip}")
        cleared += 1
    return cleared


@_admin_user_serialized
def clear_user_limits(actor: User, uuid: str) -> int:
    user = _require_user(uuid)
    cleared = clear_user_rate_limits(user)
    audit_service.record(
        actor,
        "user.clear_limits",
        "user",
        user.uuid,
        {"username": user.username, "cleared": cleared},
    )
    db.session.commit()
    return cleared


@_admin_user_serialized
def reset_user_password(actor: User, uuid: str, new_password) -> None:
    user = _require_user(uuid)
    user.set_password(clean_password(new_password))
    user.invalidate_sessions()
    audit_service.record(
        actor,
        "user.reset_password",
        "user",
        user.uuid,
        {"username": user.username},
    )
    db.session.commit()
    revoke_user_sockets(user.id)
