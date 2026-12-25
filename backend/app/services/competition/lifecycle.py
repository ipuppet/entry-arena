"""Creator lifecycle: create, update, delete, publish, start and finish."""

from __future__ import annotations

from flask import current_app
from sqlalchemy import func, select

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import AnswerSession
from app.models.user import User
from app.utils import utcnow
from app.errors import ApiError
from app.services.bank_columns import resolve_columns

from .core import (
    _clean_countdown_seconds,
    _clean_description,
    _clean_min_accuracy,
    _clean_min_completion_rate,
    _clean_min_speed,
    _clean_optional_bool,
    _clean_title,
    _clean_visibility,
    _find_bank_by_uuid,
    _generate_join_code,
    _refresh_competition_or_404,
    _require_creator,
    _require_eligible_set,
    _require_owner_or_admin,
    _resolve_comp_columns,
    competition_guard,
)

def create_competition(user: User, data: dict) -> Competition:
    with competition_guard():
        return _create_competition_locked(user, data)


def _create_competition_locked(user: User, data: dict) -> Competition:
    quota = current_app.config["MAX_COMPETITIONS_PER_USER"]
    current = db.session.scalar(
        select(func.count(Competition.id)).where(Competition.creator_id == user.id)
    ) or 0
    if current >= quota:
        raise ApiError("QUOTA_EXCEEDED", f"每位用户最多创建 {quota} 场比赛", 429)
    bank = _require_eligible_set(_find_bank_by_uuid(data.get("bank_uuid")), user.id)
    columns = resolve_columns(bank.columns, data.get("column_keys"))
    comp = Competition(
        title=_clean_title(data.get("title")),
        description=_clean_description(data.get("description")),
        creator_id=user.id,
        bank_id=bank.id,
        bank_name=bank.name,
        status="draft",
        visibility=_clean_visibility(data.get("visibility", "public")),
        join_code=_generate_join_code(),
        columns=columns,
        min_speed_cpm=_clean_min_speed(data.get("min_speed_cpm")),
        min_accuracy=_clean_min_accuracy(data.get("min_accuracy")),
        min_completion_rate=_clean_min_completion_rate(
            data.get("min_completion_rate")
        ),
        show_error_hints=_clean_optional_bool(
            data.get("show_error_hints"), "show_error_hints"
        ),
        allow_answer_revision=_clean_optional_bool(
            data.get("allow_answer_revision"), "allow_answer_revision"
        ),
        countdown_seconds=_clean_countdown_seconds(data.get("countdown_seconds")),
        updated_at=utcnow(),
    )
    db.session.add(comp)
    db.session.commit()
    return comp


def update_competition(comp: Competition, user: User, data: dict) -> Competition:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _update_competition_locked(comp, user, data)


def _update_competition_locked(comp: Competition, user: User, data: dict) -> Competition:
    _require_creator(comp, user)
    if comp.status not in ("draft", "open"):
        raise ApiError("COMPETITION_LOCKED", "比赛已开始，不能修改比赛设置", 409)
    if "title" in data:
        comp.title = _clean_title(data["title"])
    if "description" in data:
        comp.description = _clean_description(data["description"])
    if "visibility" in data:
        comp.visibility = _clean_visibility(data["visibility"])
    if "min_speed_cpm" in data:
        comp.min_speed_cpm = _clean_min_speed(data["min_speed_cpm"])
    if "min_accuracy" in data:
        comp.min_accuracy = _clean_min_accuracy(data["min_accuracy"])
    if "min_completion_rate" in data:
        comp.min_completion_rate = _clean_min_completion_rate(
            data["min_completion_rate"]
        )
    if "show_error_hints" in data:
        comp.show_error_hints = _clean_optional_bool(
            data["show_error_hints"], "show_error_hints"
        )
    if "allow_answer_revision" in data:
        comp.allow_answer_revision = _clean_optional_bool(
            data["allow_answer_revision"], "allow_answer_revision"
        )
    if "countdown_seconds" in data:
        comp.countdown_seconds = _clean_countdown_seconds(data["countdown_seconds"])
    bank_changed = False
    if "bank_uuid" in data:
        bank = _require_eligible_set(_find_bank_by_uuid(data["bank_uuid"]), user.id)
        bank_changed = bank.id != comp.bank_id
        comp.bank_id = bank.id
        comp.bank_name = bank.name
    if comp.bank_id is None:
        raise ApiError("BANK_NOT_AVAILABLE", "请选择一个可用的比赛套题", 409)
    if bank_changed or "column_keys" in data:
        bank = _require_eligible_set(comp.bank, comp.creator_id)
        comp.columns = resolve_columns(bank.columns, data.get("column_keys"))
    comp.updated_at = utcnow()
    db.session.commit()
    return comp


def delete_competition(comp: Competition, user: User) -> None:
    with competition_guard():
        _refresh_competition_or_404(comp)
        _delete_competition_locked(comp, user)


def _delete_competition_locked(comp: Competition, user: User) -> None:
    _require_owner_or_admin(comp, user)
    if comp.status == "running":
        raise ApiError("COMPETITION_LOCKED", "比赛进行中，不能删除", 409)
    # Keep participants' practice history: detach sessions before deleting.
    db.session.execute(
        AnswerSession.__table__.update()
        .where(AnswerSession.competition_id == comp.id)
        .values(competition_id=None)
    )
    db.session.delete(comp)
    db.session.commit()


def publish_competition(comp: Competition, user: User) -> Competition:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _publish_competition_locked(comp, user)


def _publish_competition_locked(comp: Competition, user: User) -> Competition:
    _require_creator(comp, user)
    if comp.status != "draft":
        raise ApiError("INVALID_STATUS", "只有草稿状态的比赛可以发布", 409)
    _require_eligible_set(comp.bank, comp.creator_id)
    comp.columns = _resolve_comp_columns(comp)
    comp.status = "open"
    comp.updated_at = utcnow()
    # The creator hosts by default and only takes part after joining explicitly.
    db.session.commit()
    return comp


def start_competition(comp: Competition, user: User) -> Competition:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _start_competition_locked(comp, user)


def _start_competition_locked(comp: Competition, user: User) -> Competition:
    _require_creator(comp, user)
    if comp.status != "open":
        raise ApiError("INVALID_STATUS", "只有已发布且未开始的比赛可以开始", 409)
    _require_eligible_set(comp.bank, comp.creator_id)
    comp.columns = _resolve_comp_columns(comp)
    if comp.participant_count < 1:
        raise ApiError("NO_PARTICIPANTS", "比赛至少需要 1 名参赛者", 409)
    comp.status = "running"
    comp.started_at = utcnow()
    comp.updated_at = utcnow()
    db.session.commit()
    return comp


def finish_competition(comp: Competition, user: User) -> Competition:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _finish_competition_locked(comp, user)


def _finish_competition_locked(comp: Competition, user: User) -> Competition:
    _require_creator(comp, user)
    if comp.status != "running":
        raise ApiError("INVALID_STATUS", "只有进行中的比赛可以结束", 409)
    now = utcnow()
    # Abandon every in-progress session attached to this competition.
    db.session.execute(
        AnswerSession.__table__.update()
        .where(
            AnswerSession.competition_id == comp.id,
            AnswerSession.status == "in_progress",
        )
        .values(status="abandoned", finished_at=now)
    )
    participants = db.session.scalars(
        select(CompetitionParticipant)
        .where(CompetitionParticipant.competition_id == comp.id)
    ).all()
    for participant in participants:
        if participant.status == "in_progress":
            participant.status = "abandoned"
            participant.finished_at = now
    comp.status = "finished"
    comp.finished_at = now
    comp.updated_at = now
    db.session.commit()
    return comp
