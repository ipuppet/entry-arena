"""Authentication endpoints: register / login / logout / me."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from flask_login import (
    current_user,
    login_remembered,
    login_required,
    login_user,
    logout_user,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models.user import User
from app.rate_limit import limiter_from_app
from app.realtime import revoke_user_sockets
from app.utils import USERNAME_RE, ApiError, clean_password, clean_text, json_body

bp = Blueprint("auth", __name__, url_prefix="/auth")

# Used to spend the same password-hash work when the username does not exist,
# avoiding a cheap timing-based username-enumeration oracle.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _validate_password(password) -> str:
    return clean_password(password)


def _client_ip() -> str:
    # Werkzeug's ProxyFix (TRUSTED_PROXY_HOPS) handles X-Forwarded-For when the
    # deployment explicitly trusts reverse proxies.
    return request.remote_addr or "unknown"


def _reserve_limit(key: str, limit_key: str, window_key: str):
    """Atomically reserve one attempt; keep the reservation until success."""
    limiter = limiter_from_app(current_app._get_current_object())
    limit = current_app.config.get(limit_key, 0)
    window = current_app.config.get(window_key, 0)
    allowed, retry, token = limiter.try_reserve(key, limit, window)
    if not allowed:
        raise ApiError(
            "RATE_LIMITED", "操作过于频繁，请稍后再试", 429, retry_after=retry
        )
    return limiter, token


@bp.post("/register")
def register():
    ip = _client_ip()
    _reserve_limit(f"register:{ip}", "REGISTER_LIMIT", "REGISTER_WINDOW_SECONDS")
    data = json_body()
    raw_username = data.get("username")
    if not isinstance(raw_username, str) or not USERNAME_RE.fullmatch(
        raw_username.strip()
    ):
        raise ApiError(
            "VALIDATION_ERROR", "用户名须为 3–32 位字母、数字、下划线、点或短横线", 400
        )
    # Usernames are case-insensitive: store and look them up in canonical form.
    username = raw_username.strip().lower()
    password = _validate_password(data.get("password"))
    nickname = clean_text(data.get("nickname"), "昵称", 1, 32)
    branch = clean_text(data.get("branch"), "支行", 1, 64)

    if db.session.scalar(select(User).where(User.username == username)):
        raise ApiError("USERNAME_TAKEN", "用户名已被占用", 409)

    user = User(username=username, nickname=nickname, branch=branch, role="user", is_active=True)
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("USERNAME_TAKEN", "用户名已被占用", 409)
    login_user(user)
    return jsonify({"user": user.to_dict()}), 201


@bp.post("/login")
def login():
    data = json_body()
    raw_username = data.get("username")
    password = data.get("password")
    if not isinstance(raw_username, str) or not isinstance(password, str):
        raise ApiError("VALIDATION_ERROR", "请输入用户名和密码", 400)
    username = raw_username.strip().lower()
    ip = _client_ip()
    fail_key = f"login:{ip}:{username}"
    ip_key = f"login-ip:{ip}"
    limiter = limiter_from_app(current_app._get_current_object())
    ip_limit = current_app.config.get("LOGIN_FAILURE_LIMIT", 0)
    ip_window = current_app.config.get("LOGIN_FAILURE_WINDOW_SECONDS", 0)
    ip_allowed, ip_retry, ip_token = limiter.try_reserve(ip_key, ip_limit, ip_window)
    if not ip_allowed:
        raise ApiError(
            "RATE_LIMITED", "操作过于频繁，请稍后再试", 429, retry_after=ip_retry
        )
    user_limit = current_app.config.get("LOGIN_FAILURE_LIMIT", 0)
    user_window = current_app.config.get("LOGIN_FAILURE_WINDOW_SECONDS", 0)
    allowed, retry, token = limiter.try_reserve(fail_key, user_limit, user_window)
    if not allowed:
        limiter.release(ip_key, ip_token)
        raise ApiError(
            "RATE_LIMITED", "操作过于频繁，请稍后再试", 429, retry_after=retry
        )

    user = db.session.scalar(select(User).where(User.username == username))
    password_ok = (
        user.check_password(password)
        if user is not None
        else check_password_hash(_DUMMY_HASH, password) and False
    )
    if not password_ok:
        # Both reservations remain counted as failed attempts.
        raise ApiError("INVALID_CREDENTIALS", "用户名或密码错误", 401)
    if not user.is_active:
        limiter.release(fail_key, token)
        limiter.release(ip_key, ip_token)
        raise ApiError("ACCOUNT_DISABLED", "账号已被禁用，请联系管理员", 403)
    remember = data.get("remember", False)
    if not isinstance(remember, bool):
        limiter.release(fail_key, token)
        limiter.release(ip_key, ip_token)
        raise ApiError("VALIDATION_ERROR", "remember 必须是布尔值", 400)
    limiter.release(ip_key, ip_token)
    limiter.reset(fail_key)
    login_user(user, remember=remember)
    return jsonify({"user": user.to_dict()})


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    return jsonify({"ok": True})


@bp.get("/me")
@login_required
def me():
    return jsonify({"user": current_user.to_dict()})


@bp.patch("/profile")
@bp.patch("/me")
@login_required
def update_profile():
    """Update the current user's editable profile fields.

    Usernames are immutable for now: supplying a different username is
    rejected so the client cannot silently believe it was changed.
    """
    data = json_body()
    if "username" in data:
        username = data.get("username")
        if not isinstance(username, str) or username.strip().lower() != current_user.username:
            raise ApiError("USERNAME_IMMUTABLE", "用户名暂不支持修改", 400)
    updates: dict[str, str] = {}
    if "nickname" in data:
        updates["nickname"] = clean_text(data.get("nickname"), "昵称", 1, 32)
    if "branch" in data:
        updates["branch"] = clean_text(data.get("branch"), "支行", 1, 64)
    if not updates:
        raise ApiError(
            "VALIDATION_ERROR", "缺少可修改的用户信息（nickname 或 branch）", 400
        )
    for key, value in updates.items():
        setattr(current_user, key, value)
    db.session.commit()
    return jsonify({"user": current_user.to_dict()})


@bp.patch("/preferences")
@login_required
def update_preferences():
    data = json_body()
    updates: dict[str, bool] = {}
    for key in ("show_error_hints", "allow_answer_revision"):
        if key not in data:
            continue
        value = data[key]
        if not isinstance(value, bool):
            raise ApiError("VALIDATION_ERROR", f"{key} 必须是布尔值", 400)
        updates[key] = value
    if not updates:
        raise ApiError(
            "VALIDATION_ERROR",
            "缺少偏好设置（show_error_hints 或 allow_answer_revision）",
            400,
        )
    for key, value in updates.items():
        setattr(current_user, key, value)
    db.session.commit()
    return jsonify({"user": current_user.to_dict()})


@bp.post("/change-password")
@login_required
def change_password():
    user = current_user._get_current_object()
    limit_key = f"change-password:{user.id}"
    limiter, token = _reserve_limit(
        limit_key, "LOGIN_FAILURE_LIMIT", "LOGIN_FAILURE_WINDOW_SECONDS"
    )
    data = json_body()
    current_password = data.get("current_password")
    if not isinstance(current_password, str) or not user.check_password(
        current_password
    ):
        # The reserved attempt stays counted as a failed current-password check.
        raise ApiError("INVALID_CURRENT_PASSWORD", "当前密码不正确", 400)
    # From here on the attempt is not a password guess any more.
    limiter.release(limit_key, token)
    new_password = _validate_password(data.get("new_password"))
    if new_password == current_password:
        raise ApiError("VALIDATION_ERROR", "新密码不能与当前密码相同", 400)
    user.set_password(new_password)
    user.invalidate_sessions()
    db.session.commit()
    # Clear failures accumulated before this successful change, refresh the
    # current session with the new version id, and close other WebSockets.
    limiter.reset(limit_key)
    login_user(user, remember=login_remembered())
    revoke_user_sockets(user.id)
    return jsonify({"ok": True})
