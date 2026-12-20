"""Question bank endpoints for regular users."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from app.infra.rate_limit import reserve_or_raise
from app.services import bank as bank_service
from app.services.bank_import import parse_upload, too_large_error
from app.utils import parse_pagination, json_body
from app.errors import ApiError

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


@bp.post("/import")
@login_required
def import_bank_file():
    """Parse an uploaded PDF/Excel file and return rows for preview.

    Nothing is persisted and the uploaded bytes are deleted before the
    response is sent.  The client saves the returned rows with the normal
    ``POST /banks`` + ``PUT /banks/{uuid}/questions`` flow.
    """
    config = current_app.config
    max_bytes = int(config["BANK_IMPORT_MAX_BYTES"])
    # The 2MB global JSON limit must not reject a legitimate 10MB upload, but
    # it must stay in place for every other endpoint.  Flask applies this
    # per-request override before reading the multipart body.
    request.max_content_length = max_bytes + 128 * 1024

    reserve_or_raise(
        f"bank-import:{current_user.id}",
        "BANK_IMPORT_LIMIT",
        "BANK_IMPORT_WINDOW_SECONDS",
        message="文件解析过于频繁，请稍后再试",
    )

    if request.content_length is not None and request.content_length > max_bytes + 128 * 1024:
        raise too_large_error(max_bytes)
    upload = request.files.get("file")
    if upload is None:
        raise ApiError("FILE_REQUIRED", "请选择要上传的文件", 400)
    result = parse_upload(upload, max_bytes=max_bytes)
    return jsonify(result)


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
