"""Practice endpoints: create session, finish, history, detail, stats."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app.realtime import publish_competition_change
from app.services import practice_service
from app.utils import ApiError, parse_pagination, json_body

bp = Blueprint("practice", __name__, url_prefix="/practice")


@bp.post("/sessions")
@login_required
def create_session():
    data = json_body()
    bank_uuid = data.get("bank_uuid")
    if not isinstance(bank_uuid, str) or not bank_uuid:
        raise ApiError("VALIDATION_ERROR", "缺少 bank_uuid", 400)
    preview = data.get("preview", False)
    if not isinstance(preview, bool):
        raise ApiError("VALIDATION_ERROR", "preview 必须是布尔值", 400)
    result = practice_service.create_session(
        current_user,
        bank_uuid,
        preview=preview,
        column_keys=data.get("column_keys"),
    )
    if preview:
        return jsonify(result)
    session = result["session"]
    return (
        jsonify(
            {
                "session": session,
                "columns": result["columns"],
                "questions": result["questions"],
            }
        ),
        201,
    )


@bp.post("/sessions/<uuid>/finish")
@login_required
def finish_session(uuid: str):
    session = practice_service.require_session(uuid, current_user)
    session = practice_service.finish_session(session, current_user, json_body())
    if session.competition_id is not None:
        competition = session.competition
        if competition is not None:
            # A finished attempt changes the competition leaderboard in real
            # time for every participant watching the room.
            publish_competition_change(competition.uuid)
    return jsonify({"session": session.to_dict(include_answers=True)})


@bp.post("/sessions/<uuid>/shown")
@login_required
def mark_session_shown(uuid: str):
    """Acknowledge that the questions are visible; starts server receipt timing."""
    session = practice_service.require_session(uuid, current_user)
    session = practice_service.mark_session_shown(session, current_user)
    return jsonify({"session": session.to_dict(include_answers=True)})


@bp.post("/sessions/<uuid>/checkpoints")
@login_required
def save_checkpoint(uuid: str):
    """Confirm a progress segment and return its receipt/chained hash ack."""
    session = practice_service.require_session(uuid, current_user)
    return jsonify(practice_service.save_checkpoint(session, current_user, json_body()))


@bp.post("/sessions/<uuid>/cancel")
@login_required
def discard_session(uuid: str):
    session = practice_service.require_session(uuid, current_user)
    practice_service.discard_session(session, current_user)
    return jsonify({"ok": True})


@bp.get("/sessions")
@login_required
def list_sessions():
    page, page_size = parse_pagination()
    status = request.args.get("status")
    return jsonify(practice_service.list_sessions(current_user, page, page_size, status))


@bp.get("/sessions/<uuid>")
@login_required
def get_session(uuid: str):
    session = practice_service.require_session(uuid, current_user)
    data = session.to_dict(include_answers=True, include_user=True)
    checkpoints = [
        checkpoint.to_dict()
        for checkpoint in sorted(session.checkpoints, key=lambda item: item.seq)
    ]
    return jsonify({"session": data, "checkpoints": checkpoints})


@bp.get("/stats/me")
@login_required
def my_stats():
    try:
        recent = int(request.args.get("recent", 5))
    except (TypeError, ValueError):
        raise ApiError("VALIDATION_ERROR", "recent 必须是整数", 400)
    recent = max(1, min(recent, 20))
    return jsonify(practice_service.practice_stats_for(current_user, recent))
