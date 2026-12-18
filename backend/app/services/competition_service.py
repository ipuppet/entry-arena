"""Competition (room match) lifecycle, participation and leaderboard rules.

Business rules all live here so the HTTP layer stays thin:

* Any logged-in user can create a competition (draft) with thresholds.
* Only an admin-designated ``is_competition_set`` bank can be chosen.
* Creator publishes (open) -> players join -> creator starts (running) ->
  every participant can start exactly one attempt session -> creator finishes.
* The creator chooses which columns of the set are used (all by default).
* A finished attempt gets the composite speed × accuracy score from
  ``scoring.summarize``; ``scoring.apply_thresholds`` additionally zeroes the
  effective score when the minimum characters-per-minute or accuracy
  thresholds are missed (``raw_score`` keeps the ungated composite score).
"""

from __future__ import annotations

import math
import secrets
import threading
from contextlib import contextmanager
from datetime import timedelta

from flask import current_app
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import ObjectDeletedError

from app.extensions import db
from app.models.bank import QuestionBank
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import AnswerSession
from app.models.user import User
from app.services import bank_service, practice_service
from app.utils import ApiError, clean_text, paginated, resolve_columns, utcnow

MAX_SPEED_CPM = 30000
MAX_COUNTDOWN_SECONDS = 24 * 60 * 60
DEFAULT_MIN_COMPLETION_RATE = 0.8
JOIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
JOIN_CODE_LENGTH = 8

# All competition state transitions run under one re-entrant lock.  The
# documented Gunicorn deployment uses one worker process; this closes the
# create / join / update / delete and start_attempt / finish_competition
# race windows.  Multi-worker deployments are not supported without replacing
# these process-local locks (and the realtime hub/limiter) with shared state.
_COMPETITION_LOCK = threading.RLock()


@contextmanager
def competition_guard():
    with _COMPETITION_LOCK:
        yield


def _refresh_competition_or_404(comp: Competition) -> None:
    try:
        db.session.refresh(comp)
    except (InvalidRequestError, ObjectDeletedError):
        raise ApiError("COMPETITION_NOT_FOUND", "比赛不存在", 404)


def _clean_title(value) -> str:
    return clean_text(value, "比赛标题", 1, 80)


def _clean_description(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "比赛说明必须是字符串", 400)
    if len(value) > 500:
        raise ApiError("VALIDATION_ERROR", "比赛说明长度不能超过 500 个字符", 400)
    return value.strip()


def _clean_min_speed(value) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("VALIDATION_ERROR", "最低录入速度必须是整数（字符/分钟）", 400)
    if value < 0 or value > MAX_SPEED_CPM:
        raise ApiError("VALIDATION_ERROR", f"最低录入速度必须在 0–{MAX_SPEED_CPM} 之间", 400)
    return value


def _clean_min_accuracy(value) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是 0–1 之间的小数", 400)
    value = float(value)
    if not math.isfinite(value):
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是有限数值", 400)
    if value < 0 or value > 1:
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是 0–1 之间的小数（如 0.9 表示 90%）", 400)
    return round(value, 4)


def _clean_min_completion_rate(value) -> float:
    if value is None:
        return DEFAULT_MIN_COMPLETION_RATE
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", "最低完成度必须是 0–1 之间的小数", 400)
    value = float(value)
    if not math.isfinite(value):
        raise ApiError("VALIDATION_ERROR", "最低完成度必须是有限数值", 400)
    if value < 0 or value > 1:
        raise ApiError(
            "VALIDATION_ERROR",
            "最低完成度必须是 0–1 之间的小数（如 0.8 表示 80%）",
            400,
        )
    return round(value, 4)


def _clean_countdown_seconds(value) -> int:
    """0 disables the countdown; otherwise whole seconds from ``started_at``."""
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("VALIDATION_ERROR", "倒计时必须是整数秒", 400)
    if value < 0 or value > MAX_COUNTDOWN_SECONDS:
        raise ApiError(
            "VALIDATION_ERROR", f"倒计时必须在 0–{MAX_COUNTDOWN_SECONDS} 秒之间", 400
        )
    return value


def _clean_visibility(value) -> str:
    if value not in ("public", "private"):
        raise ApiError("VALIDATION_ERROR", "visibility 只能是 public 或 private", 400)
    return value


def _clean_join_code(value) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "邀请码必须是字符串", 400)
    code = value.strip().upper()
    if not code or len(code) > 12:
        raise ApiError("VALIDATION_ERROR", "邀请码格式不正确", 400)
    return code


def _clean_optional_bool(value, name: str):
    """None follows each participant's preference; bool is a room override."""
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ApiError("VALIDATION_ERROR", f"{name} 必须是布尔值或 null", 400)
    return value


def _generate_join_code() -> str:
    for _ in range(50):
        code = "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))
        exists = db.session.scalar(select(Competition.id).where(Competition.join_code == code))
        if not exists:
            return code
    raise RuntimeError("Failed to generate a unique invite code")  # pragma: no cover


def _deadline_grace_seconds() -> float:
    try:
        return max(0.0, float(current_app.config.get("COMPETITION_DEADLINE_GRACE_SECONDS", 2)))
    except (TypeError, ValueError):
        return 2.0


def _find_bank_by_uuid(uuid):
    if not isinstance(uuid, str) or not uuid:
        return None
    return bank_service.find_bank_by_uuid(uuid)


def _require_eligible_set(bank) -> QuestionBank:
    if bank is None or not bank.is_competition_set or not bank_service.is_available(bank):
        raise ApiError("BANK_NOT_AVAILABLE", "所选套题不可用或未被管理员指定为比赛套题", 409)
    return bank


def _resolve_comp_columns(comp: Competition) -> list[dict]:
    """Refresh competition columns from the current bank layout by key."""
    bank = comp.bank
    if bank is None:
        raise ApiError("BANK_NOT_AVAILABLE", "比赛套题当前不可用，请联系管理员", 409)
    keys = [column["key"] for column in (comp.columns or [])]
    try:
        return resolve_columns(bank.columns, keys)
    except ApiError as err:
        if err.status == 400:
            raise ApiError(
                "BANK_NOT_AVAILABLE", "比赛所选的题目列在当前套题中已不可用，请联系管理员", 409
            )
        raise


def find_competition_by_uuid(uuid: str) -> Competition | None:
    if not isinstance(uuid, str) or not uuid:
        return None
    return db.session.scalar(select(Competition).where(Competition.uuid == uuid))


def can_view_competition(comp: Competition, user: User) -> bool:
    if user.is_admin or comp.creator_id == user.id:
        return True
    return comp.status != "draft"


def require_visible_competition(uuid: str, user: User) -> Competition:
    comp = find_competition_by_uuid(uuid)
    if comp is None or not can_view_competition(comp, user):
        raise ApiError("COMPETITION_NOT_FOUND", "比赛不存在", 404)
    return comp


def _require_creator(comp: Competition, user: User) -> None:
    if comp.creator_id != user.id:
        raise ApiError("FORBIDDEN", "只有比赛创建者可以执行此操作", 403)


def _require_owner_or_admin(comp: Competition, user: User) -> None:
    if comp.creator_id != user.id and not user.is_admin:
        raise ApiError("FORBIDDEN", "只有比赛创建者或管理员可以执行此操作", 403)


def _find_participant(comp: Competition, user: User) -> CompetitionParticipant | None:
    return db.session.scalar(
        select(CompetitionParticipant).where(
            CompetitionParticipant.competition_id == comp.id,
            CompetitionParticipant.user_id == user.id,
        )
    )


def _get_or_create_participant(comp: Competition, user: User) -> CompetitionParticipant:
    participant = _find_participant(comp, user)
    if participant is None:
        try:
            # A savepoint lets us recover from two concurrent joins without
            # rolling back the caller's outer transaction.
            with db.session.begin_nested():
                participant = CompetitionParticipant(
                    competition_id=comp.id, user_id=user.id, status="joined"
                )
                db.session.add(participant)
                db.session.flush()
        except IntegrityError:
            participant = _find_participant(comp, user)
            if participant is None:
                raise
    return participant


# ---------------------------------------------------------------------------
# Leaderboard / serialization
# ---------------------------------------------------------------------------

def leaderboard(comp: Competition) -> list[dict]:
    """Ranked finishers first (score desc, speed desc, accuracy desc, time asc)."""
    # Eager-load each participant's user in one extra query: to_dict(
    # include_user=True) below would otherwise emit one SELECT per row.
    participants = list(
        db.session.scalars(
            select(CompetitionParticipant)
            .where(CompetitionParticipant.competition_id == comp.id)
            .options(
                selectinload(CompetitionParticipant.user),
                selectinload(CompetitionParticipant.session),
            )
            .order_by(CompetitionParticipant.id)
        )
    )
    finished = [p for p in participants if p.status == "finished"]
    finished.sort(
        key=lambda p: (
            -(p.score or 0),
            -(p.speed_cpm or 0),
            -(p.accuracy or 0.0),
            p.duration_ms if p.duration_ms is not None else 10**12,
            p.id,
        )
    )
    others = sorted(
        [p for p in participants if p.status != "finished"],
        key=lambda p: p.id,
    )
    rows = [
        p.to_dict(include_user=True, rank=index + 1) for index, p in enumerate(finished)
    ]
    rows.extend(p.to_dict(include_user=True, rank=None) for p in others)
    return rows


def competition_detail_for(comp: Competition, user: User) -> dict:
    can_see_code = user.is_admin or comp.creator_id == user.id
    data = comp.to_dict(include_bank=True, include_join_code=can_see_code)
    participant = _find_participant(comp, user)
    data["is_creator"] = comp.creator_id == user.id
    data["my_participant"] = participant.to_dict() if participant else None
    data["leaderboard"] = leaderboard(comp)
    return data


def list_competitions(user: User, scope: str, page: int, page_size: int) -> dict:
    if scope not in ("all", "mine", "joined"):
        raise ApiError("VALIDATION_ERROR", "scope 只能是 all、mine 或 joined", 400)
    stmt = select(Competition)
    if scope == "mine":
        stmt = stmt.where(Competition.creator_id == user.id)
    elif scope == "joined":
        stmt = stmt.join(
            CompetitionParticipant,
            CompetitionParticipant.competition_id == Competition.id,
        ).where(CompetitionParticipant.user_id == user.id)
    else:
        stmt = stmt.where(Competition.status != "draft")
        if not user.is_admin:
            joined_this_competition = (
                select(CompetitionParticipant.id)
                .where(
                    CompetitionParticipant.competition_id == Competition.id,
                    CompetitionParticipant.user_id == user.id,
                )
                .exists()
            )
            # Private competitions are hidden from non-participants.  Creators
            # keep seeing their own rooms; participants keep them in the list.
            stmt = stmt.where(
                or_(
                    Competition.visibility == "public",
                    Competition.creator_id == user.id,
                    joined_this_competition,
                )
            )
    stmt = stmt.order_by(Competition.created_at.desc(), Competition.id.desc())
    # to_dict() serializes the creator for every row; selectin-load them all
    # in one query instead of one SELECT per competition.
    stmt = stmt.options(selectinload(Competition.creator))
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    # Fetch the viewer's participant row for the whole page in one query
    # instead of calling _find_participant once per competition (N+1).
    participant_by_competition: dict[int, CompetitionParticipant] = {}
    competition_ids = [comp.id for comp in rows]
    if competition_ids:
        mine = db.session.scalars(
            select(CompetitionParticipant).where(
                CompetitionParticipant.competition_id.in_(competition_ids),
                CompetitionParticipant.user_id == user.id,
            ).options(selectinload(CompetitionParticipant.session))
        ).all()
        participant_by_competition = {
            participant.competition_id: participant for participant in mine
        }
    items = []
    for comp in rows:
        item = comp.to_dict(
            include_join_code=user.is_admin or comp.creator_id == user.id
        )
        participant = participant_by_competition.get(comp.id)
        item["is_creator"] = comp.creator_id == user.id
        item["my_participant"] = participant.to_dict() if participant else None
        items.append(item)
    return paginated(items, page, page_size, total)


def list_competition_set_banks() -> list[dict]:
    return bank_service.list_competition_sets()


# ---------------------------------------------------------------------------
# Creator lifecycle: create / update / delete / publish / start / finish
# ---------------------------------------------------------------------------

def create_competition(user: User, data: dict) -> Competition:
    with competition_guard():
        return _create_competition_locked(user, data)


def _create_competition_locked(user: User, data: dict) -> Competition:
    quota = current_app.config.get("MAX_COMPETITIONS_PER_USER", 100)
    current = db.session.scalar(
        select(func.count(Competition.id)).where(Competition.creator_id == user.id)
    ) or 0
    if current >= quota:
        raise ApiError("QUOTA_EXCEEDED", f"每位用户最多创建 {quota} 场比赛", 429)
    bank = _require_eligible_set(_find_bank_by_uuid(data.get("bank_uuid")))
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
        bank = _require_eligible_set(_find_bank_by_uuid(data["bank_uuid"]))
        bank_changed = bank.id != comp.bank_id
        comp.bank_id = bank.id
        comp.bank_name = bank.name
    if comp.bank_id is None:
        raise ApiError("BANK_NOT_AVAILABLE", "请选择一个可用的比赛套题", 409)
    if bank_changed or "column_keys" in data:
        bank = _require_eligible_set(comp.bank)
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
    _require_eligible_set(comp.bank)
    comp.columns = _resolve_comp_columns(comp)
    comp.status = "open"
    comp.updated_at = utcnow()
    # The creator hosts by default and only takes part after joining explicitly.
    db.session.commit()
    return comp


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


def start_competition(comp: Competition, user: User) -> Competition:
    with competition_guard():
        _refresh_competition_or_404(comp)
        return _start_competition_locked(comp, user)


def _start_competition_locked(comp: Competition, user: User) -> Competition:
    _require_creator(comp, user)
    if comp.status != "open":
        raise ApiError("INVALID_STATUS", "只有已发布且未开始的比赛可以开始", 409)
    _require_eligible_set(comp.bank)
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


def _force_finish_due_attempts_locked(comp: Competition, now) -> bool:
    """Finalize attempts whose own countdown plus grace has elapsed.

    Unlike a manual host finish (which abandons unfinished attempts), a
    participant's countdown ends only their own attempt: whatever they had
    confirmed is scored.  Other participants, including people who have not
    started answering yet, keep their own untouched time budget.
    """
    participants = db.session.scalars(
        select(CompetitionParticipant)
        .where(CompetitionParticipant.competition_id == comp.id)
        .options(selectinload(CompetitionParticipant.session))
    ).all()
    changed = False
    grace = timedelta(seconds=_deadline_grace_seconds())
    for participant in participants:
        if participant.status != "in_progress":
            continue
        session = participant.session
        if session is None:
            continue
        deadline = session.attempt_deadline_at
        if deadline is None or now < deadline + grace:
            continue
        max_duration_ms = max(
            0,
            int((deadline - session.timing_started_at).total_seconds() * 1000),
        )
        practice_service.force_finish_session_locked(
            session,
            participant,
            now=now,
            max_duration_ms=max_duration_ms,
        )
        changed = True
    return changed


def finish_if_all_done_locked(comp: Competition, now=None) -> bool:
    """Close a timed running competition once nobody is waiting or answering.

    A participant who joined but never began keeps the room open so they can
    still start with their full allotted time; the host can always finish the
    room manually and abandon those no-shows.  Untimed competitions retain
    their explicit host-controlled finish.
    """
    if comp is None or comp.status != "running" or not comp.countdown_seconds:
        return False
    remaining = db.session.scalar(
        select(func.count())
        .select_from(CompetitionParticipant)
        .where(
            CompetitionParticipant.competition_id == comp.id,
            CompetitionParticipant.status.in_(("joined", "in_progress")),
        )
    )
    if remaining:
        return False
    now = now or utcnow()
    comp.status = "finished"
    comp.finished_at = now
    comp.updated_at = now
    db.session.commit()
    return True


def enforce_competition_deadline_locked(comp: Competition, now=None) -> bool:
    """Enforce every participant's own countdown for one running competition.

    Returns True when an attempt was finalized or the room was closed, which
    tells callers to broadcast a fresh snapshot.
    """
    if comp is None or comp.status != "running" or not comp.countdown_seconds:
        return False
    now = now or utcnow()
    attempt_finished = _force_finish_due_attempts_locked(comp, now)
    room_finished = finish_if_all_done_locked(comp, now)
    return attempt_finished or room_finished


def enforce_due_competitions(now=None) -> list[str]:
    """Finalize each timed attempt whose own deadline plus grace has passed.

    Safe to call from the background scheduler and from request paths; the
    competition lock plus a status re-check makes concurrent ticks harmless.
    Returns the UUIDs of competitions with a changed snapshot (an attempt or
    the room was finalized) so the caller can publish them over WebSocket.
    """
    now = now or utcnow()
    changed: list[str] = []
    with competition_guard():
        rows = db.session.scalars(
            select(Competition).where(
                Competition.status == "running",
                Competition.countdown_seconds > 0,
            )
        ).all()
        for comp in rows:
            try:
                if enforce_competition_deadline_locked(comp, now):
                    changed.append(comp.uuid)
            except Exception:  # pragma: no cover - keep the ticker alive
                db.session.rollback()
                current_app.logger.exception(
                    "Failed to enforce competition deadline for %s", comp.uuid
                )
    return changed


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
    bank = _require_eligible_set(comp.bank)
    comp.columns = _resolve_comp_columns(comp)
    result = practice_service.create_session(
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
