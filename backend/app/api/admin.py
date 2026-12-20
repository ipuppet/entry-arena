"""Admin endpoints: bank review and user management."""

from __future__ import annotations

from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app.errors import ApiError
from app.services import audit_service, bank as bank_service, user_admin_service
from app.utils import json_body, parse_pagination

bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            raise ApiError("FORBIDDEN", "需要管理员权限", 403)
        return func(*args, **kwargs)

    return wrapper


def reviewer_required(func):
    """Allow administrators and reviewers (bank review / competition sets)."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.can_review:
            raise ApiError("FORBIDDEN", "需要审核员或管理员权限", 403)
        return func(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Bank review
# ---------------------------------------------------------------------------

@bp.get("/banks")
@login_required
@reviewer_required
def list_banks():
    status = request.args.get("status")
    page, page_size = parse_pagination()
    return jsonify(bank_service.list_for_admin(status, page, page_size))


@bp.get("/banks/<uuid>")
@login_required
@reviewer_required
def get_bank(uuid: str):
    bank = bank_service.find_bank_by_uuid(uuid)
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
@reviewer_required
def review_bank(uuid: str):
    bank = bank_service.find_bank_by_uuid(uuid)
    if bank is None:
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)
    data = json_body()
    bank = bank_service.review_bank(bank, current_user, data.get("action"), data.get("reason"))
    return jsonify({"bank": bank.to_dict(include_questions=True, include_owner=True)})


@bp.patch("/banks/<uuid>/competition-set")
@login_required
@reviewer_required
def set_competition_set(uuid: str):
    """A reviewer or admin designates/unmarks an approved public bank as a competition set."""
    bank = bank_service.find_bank_by_uuid(uuid)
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
    page, page_size = parse_pagination()
    return jsonify(user_admin_service.list_users(page, page_size, request.args.get("q") or ""))


@bp.patch("/users/<uuid>")
@login_required
@admin_required
def update_user(uuid: str):
    user = user_admin_service.update_user(current_user, uuid, json_body())
    return jsonify({"user": user.to_dict()})


@bp.post("/users/<uuid>/clear-limits")
@login_required
@admin_required
def clear_user_limits(uuid: str):
    cleared = user_admin_service.clear_user_limits(current_user, uuid)
    return jsonify({"ok": True, "cleared": cleared})


@bp.post("/users/<uuid>/reset-password")
@login_required
@admin_required
def reset_user_password(uuid: str):
    data = json_body()
    user_admin_service.reset_user_password(current_user, uuid, data.get("new_password"))
    return jsonify({"ok": True})


@bp.get("/audit-logs")
@login_required
@admin_required
def list_audit_logs():
    page, page_size = parse_pagination()
    action = (request.args.get("action") or "").strip() or None
    target_type = (request.args.get("target_type") or "").strip() or None
    return jsonify(audit_service.list_logs(page, page_size, action, target_type))
