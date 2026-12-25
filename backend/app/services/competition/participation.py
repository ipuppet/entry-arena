"""Joining a competition and starting a participant's single attempt."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import AnswerSession
from app.models.user import User
from app.services import practice
from app.errors import ApiError

from .core import (
    _clean_join_code,
    _find_participant,
    _get_or_create_participant,
    _refresh_competition_or_404,
    _require_eligible_set,
    _resolve_comp_columns,
    can_view_competition,
    competition_guard,
)

def join_competition(comp: Competition, user: User) -> CompetitionParticipant:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _join_competition_locked(comp, user)


def _join_competition_locked(comp: Competition, user: User) -> CompetitionParticipant:
    if comp.status != "open":
        raise ApiError("COMPETITION_NOT_OPEN", "比赛当前不接受加入", 409)
    try:
        participant = _get_or_create_participant(comp, user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        participant = _find_participant(comp, user)
        if participant is None:
            raise ApiError("JOIN_FAILED", "加入比赛失败，请重试", 409)
    return participant


def join_public_competition(comp: Competition, user: User) -> CompetitionParticipant:
    with competition_guard():
        _refresh_competition_or_404(comp)
        if comp.visibility != "public":
            raise ApiError(
                "INVITE_CODE_REQUIRED", "该比赛为私有比赛，请使用邀请码加入", 403
            )
        return _join_competition_locked(comp, user)


def join_competition_by_code(user: User, code) -> CompetitionParticipant:
    join_code = _clean_join_code(code)
    comp = db.session.scalar(select(Competition).where(Competition.join_code == join_code))
    if comp is None or not can_view_competition(comp, user):
        raise ApiError("COMPETITION_NOT_FOUND", "邀请码无效", 404)
    if comp.visibility != "private":
        raise ApiError("VALIDATION_ERROR", "公开比赛无需邀请码，请直接加入", 400)
    return join_competition(comp, user)


# ---------------------------------------------------------------------------
# Participant attempt
# ---------------------------------------------------------------------------

def start_attempt(comp: Competition, user: User) -> dict:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _start_attempt_locked(comp, user)


def _start_attempt_locked(comp: Competition, user: User) -> dict:
    if comp.status != "running":
        raise ApiError("COMPETITION_NOT_RUNNING", "比赛当前不在进行中", 409)
    participant = _find_participant(comp, user)
    if participant is None:
        raise ApiError("NOT_PARTICIPANT", "请先加入比赛", 403)
    if participant.session_id is not None:
        raise ApiError("ALREADY_PARTICIPATED", "你已经参加过本次比赛，不能重复开始", 409)
    # Eligibility is judged against the competition creator (the bank's
    # owner for a self-owned set), not the participant: participants who
    # joined a room may answer a private bank they cannot otherwise view.
    bank = _require_eligible_set(comp.bank, comp.creator_id)
    comp.columns = _resolve_comp_columns(comp)
    result = practice.create_session(
        user,
        bank.uuid,
        competition=comp,
        column_keys=[column["key"] for column in comp.columns],
        commit=False,
    )
    session_uuid = result["session"]["uuid"]
    session = db.session.scalar(select(AnswerSession).where(AnswerSession.uuid == session_uuid))
    participant.session_id = session.id
    participant.status = "in_progress"
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return result
