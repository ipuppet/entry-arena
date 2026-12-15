"""Admin endpoints: bank review and user management."""

from __future__ import annotations

import threading
from functools import wraps

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select

from app.extensions import db
from app.models.user import User
from app.rate_limit import limiter_from_app
from app.realtime import revoke_user_sockets
from app.services import audit_service, bank_service
from app.utils import ApiError, clean_password, get_pagination, json_body, paginated

bp = Blueprint("admin", __name__, url_prefix="/admin")

# Serialize role/active/reset changes so the last-admin check and account
# disablement cannot race with another admin request in this worker.
_ADMIN_USER_LOCK = threading.RLock()


def _admin_user_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _ADMIN_USER_LOCK:
            return func(*args, **kwargs)

    return wrapper


def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            raise ApiError("FORBIDDEN", "需要管理员权限", 403)
        return func(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Bank review
# ---------------------------------------------------------------------------

@bp.get("/banks")
@login_required
@admin_required
def list_banks():
    status = request.args.get("status")
    page, page_size = get_pagination()
    return jsonify(bank_service.list_for_admin(status, page, page_size))


@bp.get("/banks/<uuid>")
@login_required
@admin_required
def get_bank(uuid: str):
    bank = bank_service.get_bank_by_uuid(uuid)
    if bank is None:
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)
    return jsonify(
        {
            "bank": bank.to_dict(
                include_questions=True, include_owner=True, include_review=True
            )
        }
    )


@bp.post("/banks/<uuid>/review")
@login_required
@admin_required
def review_bank(uuid: str):
    bank = bank_service.get_bank_by_uuid(uuid)
    if bank is None:
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)
    data = json_body()
    bank = bank_service.review_bank(bank, current_user, data.get("action"), data.get("reason"))
    return jsonify({"bank": bank.to_dict(include_questions=True, include_owner=True)})


@bp.patch("/banks/<uuid>/competition-set")
@login_required
@admin_required
def set_competition_set(uuid: str):
    """Admin designates/unmarks an approved public bank as a competition set."""
    bank = bank_service.get_bank_by_uuid(uuid)
    if bank is None:
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)
    data = json_body()
    if "is_competition_set" not in data:
        raise ApiError("VALIDATION_ERROR", "缺少 is_competition_set 字段", 400)
    bank = bank_service.set_competition_set(bank, current_user, data["is_competition_set"])
    return jsonify(
        {
            "bank": bank.to_dict(
                include_questions=True, include_owner=True, include_review=True
            )
        }
    )


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

@bp.get("/users")
@login_required
@admin_required
def list_users():
    page, page_size = get_pagination()
    q = (request.args.get("q") or "").strip()
    stmt = select(User)
    if q:
        stmt = stmt.where(
            or_(
                User.username.contains(q, autoescape=True),
                User.nickname.contains(q, autoescape=True),
            )
        )
    stmt = stmt.order_by(User.id.asc())
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return jsonify(paginated([u.to_dict() for u in rows], page, page_size, total))


@bp.patch("/users/<uuid>")
@login_required
@admin_required
@_admin_user_serialized
def update_user(uuid: str):
    user = db.session.scalar(select(User).where(User.uuid == uuid))
    if user is None:
        raise ApiError("USER_NOT_FOUND", "用户不存在", 404)
    data = json_body()
    clear_limits = data.get("clear_rate_limits", False)
    if not isinstance(clear_limits, bool):
        raise ApiError("VALIDATION_ERROR", "clear_rate_limits 必须是布尔值", 400)
    if "role" not in data and "is_active" not in data and not clear_limits:
        raise ApiError("VALIDATION_ERROR", "没有可修改的字段", 400)
    if "role" not in data and "is_active" not in data:
        cleared = _clear_user_rate_limits(user)
        audit_service.record(
            current_user,
            "user.clear_limits",
            "user",
            user.uuid,
            {"username": user.username, "cleared": cleared},
        )
        db.session.commit()
        return jsonify({"user": user.to_dict(), "cleared": cleared})

    new_role = data.get("role", user.role)
    if new_role not in ("user", "admin"):
        raise ApiError("VALIDATION_ERROR", "role 只能是 user 或 admin", 400)
    new_active = data.get("is_active", user.is_active)
    if not isinstance(new_active, bool):
        raise ApiError("VALIDATION_ERROR", "is_active 必须是布尔值", 400)

    loses_admin = user.role == "admin" and user.is_active and (
        new_role != "admin" or not new_active
    )
    if loses_admin:
        if user.id == current_user.id:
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
            current_user,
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
    cleared = _clear_user_rate_limits(user) if clear_limits else 0
    if clear_limits:
        audit_service.record(
            current_user,
            "user.clear_limits",
            "user",
            user.uuid,
            {"username": user.username, "cleared": cleared},
        )
        db.session.commit()
    return jsonify({"user": user.to_dict(), "cleared": cleared})


def _clear_user_rate_limits(user: User) -> int:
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


@bp.post("/users/<uuid>/clear-limits")
@bp.post("/users/<uuid>/reset-limits")
@bp.post("/users/<uuid>/clear-rate-limit")
@login_required
@admin_required
@_admin_user_serialized
def clear_user_limits(uuid: str):
    user = db.session.scalar(select(User).where(User.uuid == uuid))
    if user is None:
        raise ApiError("USER_NOT_FOUND", "用户不存在", 404)
    cleared = _clear_user_rate_limits(user)
    audit_service.record(
        current_user,
        "user.clear_limits",
        "user",
        user.uuid,
        {"username": user.username, "cleared": cleared},
    )
    db.session.commit()
    return jsonify({"ok": True, "cleared": cleared})


@bp.post("/users/<uuid>/reset-password")
@login_required
@admin_required
@_admin_user_serialized
def reset_user_password(uuid: str):
    user = db.session.scalar(select(User).where(User.uuid == uuid))
    if user is None:
        raise ApiError("USER_NOT_FOUND", "用户不存在", 404)
    data = json_body()
    new_password = clean_password(data.get("new_password"))
    user.set_password(new_password)
    user.invalidate_sessions()
    audit_service.record(
        current_user,
        "user.reset_password",
        "user",
        user.uuid,
        {"username": user.username},
    )
    db.session.commit()
    revoke_user_sockets(user.id)
    return jsonify({"ok": True})


@bp.get("/audit-logs")
@login_required
@admin_required
def list_audit_logs():
    page, page_size = get_pagination()
    action = (request.args.get("action") or "").strip() or None
    target_type = (request.args.get("target_type") or "").strip() or None
    return jsonify(audit_service.list_logs(page, page_size, action, target_type))
