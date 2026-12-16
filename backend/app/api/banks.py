"""Question bank endpoints for regular users."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app.services import bank_service
from app.utils import ApiError, parse_pagination, json_body

bp = Blueprint("banks", __name__, url_prefix="/banks")


@bp.get("")
@login_required
def list_banks():
    scope = request.args.get("scope", "available")
    page, page_size = parse_pagination()
    if scope == "available":
        return jsonify(bank_service.list_available(page, page_size))
    if scope == "mine":
        return jsonify(bank_service.list_mine(current_user, page, page_size))
    if scope == "all":
        return jsonify(bank_service.list_visible(current_user, page, page_size))
    raise ApiError("VALIDATION_ERROR", "scope 只能是 available、mine 或 all", 400)


@bp.post("")
@login_required
def create_bank():
    data = json_body()
    bank = bank_service.create_bank(
        current_user,
        name=data.get("name"),
        description=data.get("description"),
        visibility=data.get("visibility"),
        columns=data.get("columns"),
    )
    return jsonify({"bank": bank.to_dict(include_owner=True)}), 201


@bp.get("/<uuid>")
@login_required
def get_bank(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    return jsonify(
        {
            "bank": bank.to_dict(
                include_questions=True, include_owner=True, include_review=True
            )
        }
    )


@bp.put("/<uuid>")
@login_required
def update_bank(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    data = json_body()
    bank = bank_service.update_bank(bank, current_user, data)
    return jsonify(
        {"bank": bank.to_dict(include_questions=True, include_owner=True)}
    )


@bp.delete("/<uuid>")
@login_required
def delete_bank(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    bank_service.delete_bank(bank, current_user)
    return jsonify({"ok": True})


@bp.put("/<uuid>/questions")
@login_required
def replace_questions(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    data = json_body()
    if "columns" not in data or "questions" not in data:
        raise ApiError("VALIDATION_ERROR", "缺少 columns 或 questions 字段", 400)
    bank = bank_service.replace_questions(
        bank, current_user, data["columns"], data["questions"]
    )
    return jsonify({"bank": bank.to_dict(include_questions=True)})


@bp.post("/<uuid>/submit")
@login_required
def submit_bank(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    bank = bank_service.submit_bank(bank, current_user)
    return jsonify({"bank": bank.to_dict(include_questions=True)})


@bp.post("/<uuid>/withdraw")
@login_required
def withdraw_bank(uuid: str):
    bank = bank_service.require_visible_bank(uuid, current_user)
    bank = bank_service.withdraw_bank(bank, current_user)
    return jsonify({"bank": bank.to_dict(include_questions=True)})
