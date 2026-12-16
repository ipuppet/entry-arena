"""Competition endpoints, all mounted under the shared `/competitions` prefix.

The blueprint owns the collection root (`/api/competitions`), its nested
resources and the per-competition WebSocket channel at
`/api/competitions/<uuid>/ws`.
"""

from __future__ import annotations

import json

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from app.extensions import db, sock
from app.models.user import User
from app.rate_limit import limiter_from_app
from app.realtime import publish_competition_change
from app.services import competition_service
from app.utils import ApiError, parse_pagination, json_body

bp = Blueprint("competitions", __name__, url_prefix="/competitions")


@bp.get("/sets")
@login_required
def list_competition_set_banks():
    return jsonify({"items": competition_service.list_competition_set_banks()})


@bp.post("")
@login_required
def create_competition():
    comp = competition_service.create_competition(current_user, json_body())
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)}), 201


@bp.get("")
@login_required
def list_competitions():
    page, page_size = parse_pagination()
    scope = request.args.get("scope", "all")
    return jsonify(competition_service.list_competitions(current_user, scope, page, page_size))


@bp.post("/join")
@login_required
def join_competition_by_code():
    limiter = limiter_from_app(current_app._get_current_object())
    key = f"join-code:{request.remote_addr or 'unknown'}:{current_user.id}"
    allowed, retry_after, token = limiter.try_reserve(
        key,
        current_app.config.get("JOIN_CODE_FAILURE_LIMIT", 30),
        current_app.config.get("JOIN_CODE_FAILURE_WINDOW_SECONDS", 900),
    )
    if not allowed:
        raise ApiError("RATE_LIMITED", "尝试过于频繁，请稍后再试", 429, retry_after=retry_after)
    participant = competition_service.join_competition_by_code(
        current_user, json_body().get("code")
    )
    comp = participant.competition
    # A successful join is not an invite-code guessing failure.
    limiter.release(key, token)
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.post("/<uuid>/join")
@login_required
def join_public(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    competition_service.join_public_competition(comp, current_user)
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.get("/<uuid>")
@login_required
def get_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.put("/<uuid>")
@login_required
def update_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    comp = competition_service.update_competition(comp, current_user, json_body())
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.delete("/<uuid>")
@login_required
def delete_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    competition_service.delete_competition(comp, current_user)
    publish_competition_change(uuid)
    return jsonify({"ok": True})


@bp.post("/<uuid>/publish")
@login_required
def publish_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    comp = competition_service.publish_competition(comp, current_user)
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.post("/<uuid>/start")
@login_required
def start_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    comp = competition_service.start_competition(comp, current_user)
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.post("/<uuid>/finish")
@login_required
def finish_competition(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    comp = competition_service.finish_competition(comp, current_user)
    publish_competition_change(comp.uuid)
    return jsonify({"competition": competition_service.competition_detail_for(comp, current_user)})


@bp.post("/<uuid>/sessions")
@login_required
def start_attempt(uuid: str):
    comp = competition_service.require_visible_competition(uuid, current_user)
    result = competition_service.start_attempt(comp, current_user)
    publish_competition_change(comp.uuid)
    return (
        jsonify(
            {
                "session": result["session"],
                "columns": result["columns"],
                "questions": result["questions"],
            }
        ),
        201,
    )


@sock.route("/<uuid>/ws", bp=bp)
def competition_socket(ws, uuid: str):
    """Push personalized competition snapshots after every committed change.

    Handshake authentication and Origin validation happen in the app-level
    before_request hook before the HTTP upgrade is accepted.  Every message is
    rebuilt for this viewer so invite codes/my-participant data are never
    shared between subscribers.
    """
    hub = current_app.extensions["competition_hub"]
    app = current_app._get_current_object()
    user_id = current_user.id
    session_version = current_user.session_version
    subscription = hub.subscribe(uuid, user_id=user_id)
    if subscription is None:
        ws.close(4429, "too many socket connections")
        return

    def snapshot():
        # A fresh app context gives this worker thread its own SQLAlchemy
        # session; never reuse the request-scoped session across a long-lived
        # socket.
        with app.app_context():
            user = db.session.get(User, user_id)
            if (
                user is None
                or not user.is_active
                or user.session_version != session_version
            ):
                return None, "unauthorized"
            try:
                comp = competition_service.require_visible_competition(uuid, user)
            except ApiError as err:
                if err.status == 404:
                    return None, "not_found"
                return None, "unavailable"
            return competition_service.competition_detail_for(comp, user), None

    def send(payload) -> None:
        ws.send(json.dumps(payload, ensure_ascii=False))

    try:
        data, error = snapshot()
        if error == "not_found":
            send({"type": "competition_removed", "uuid": uuid})
            ws.close(4404, "competition not found")
            return
        if error == "unauthorized":
            ws.close(4401, "unauthenticated")
            return
        if error is not None:
            ws.close(1011, "unavailable")
            return
        send({"type": "competition", "competition": data})

        while ws.connected:
            if subscription.revoked.is_set():
                ws.close(4401, "session invalidated")
                return
            if not subscription.changed.wait(timeout=1.0):
                continue
            subscription.changed.clear()
            if subscription.revoked.is_set():
                ws.close(4401, "session invalidated")
                return
            data, error = snapshot()
            if error == "not_found":
                send({"type": "competition_removed", "uuid": uuid})
                ws.close(4404, "competition not found")
                return
            if error == "unauthorized":
                ws.close(4401, "unauthenticated")
                return
            if error is not None:
                ws.close(1011, "unavailable")
                return
            send({"type": "competition", "competition": data})
    finally:
        hub.unsubscribe(uuid, subscription)
