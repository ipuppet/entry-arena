"""Shared state, locks and small validation helpers for practice sessions."""

from __future__ import annotations

import math
from contextlib import contextmanager
from functools import wraps

from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm.exc import ObjectDeletedError

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import AnswerSession
from app.utils import utcnow
from app.errors import ApiError
from app.infra.locks import distributed_lock

MAX_DURATION_MS = 24 * 60 * 60 * 1000  # 24 hours

# Serializes ordinary practice create/finish/cancel so quota checks and the
# single-finish invariant cannot race between workers.  Competition attempts
# are additionally serialized by competition.competition_guard; when both
# locks are needed the order is always competition -> practice.
@contextmanager
def practice_guard():
    with distributed_lock("practice"):
        yield


def _practice_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with distributed_lock("practice"):
            return func(*args, **kwargs)

    return wrapper


def _refresh_session_or_404(session: AnswerSession) -> None:
    try:
        db.session.refresh(session)
    except (InvalidRequestError, ObjectDeletedError):
        raise ApiError("SESSION_NOT_FOUND", "练习记录不存在", 404)


def _clean_input(value) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "input 必须是字符串", 400)
    return value


def _clean_elapsed(value, field: str = "elapsed_ms") -> int | None:
    if value is None:
        return None
    # performance.now() produces fractional milliseconds in the browser. Accept
    # any finite number and normalize to the integer millisecond API field so a
    # client rounding difference (or an older cached payload) cannot block the
    # whole checkpoint chain.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", f"{field} 必须是整数", 400)
    if not math.isfinite(value) or value < 0 or value > MAX_DURATION_MS:
        raise ApiError("VALIDATION_ERROR", f"{field} 超出范围", 400)
    return int(round(value))


def _question_targets(question, bank_columns, selected_keys) -> list[str]:
    values = question.values
    if not isinstance(values, list) or len(values) != len(bank_columns):
        raise ApiError("BANK_NOT_AVAILABLE", "题库数据不完整，请联系管理员", 409)
    index_by_key = {column["key"]: index for index, column in enumerate(bank_columns)}
    try:
        return [values[index_by_key[key]] for key in selected_keys]
    except (KeyError, IndexError):
        raise ApiError("BANK_NOT_AVAILABLE", "题库列配置已变化，请重新选择题目列", 409)


def _server_elapsed_ms(session: AnswerSession, now=None) -> int:
    """Authoritative elapsed time from server-observed start to ``now``.

    Before the ``shown`` receipt the value is 0 for internal arithmetic; API
    serialization returns ``None`` until timing has actually begun.
    """
    if session.timing_started_at is None:
        return 0
    now = now or utcnow()
    return max(0, int((now - session.timing_started_at).total_seconds() * 1000))


def _require_active_competition_participant(
    session: AnswerSession, *, allow_deadline: bool = False
) -> CompetitionParticipant | None:
    """Validate that a linked competition attempt may still make progress."""
    if session.competition_id is None:
        return None
    competition = db.session.get(Competition, session.competition_id)
    if competition is None or competition.status != "running":
        raise ApiError("COMPETITION_FINISHED", "比赛已结束，本次答题不能再提交", 409)
    if not allow_deadline:
        deadline = session.attempt_deadline_at
        if deadline is not None and utcnow() > deadline:
            raise ApiError("COMPETITION_FINISHED", "比赛倒计时已结束，本次答题不能再提交", 409)
    participant = db.session.scalar(
        select(CompetitionParticipant).where(
            CompetitionParticipant.session_id == session.id
        )
    )
    if participant is None or participant.status != "in_progress":
        raise ApiError("SESSION_NOT_ACTIVE", "本次比赛答题已失效，不能提交", 409)
    return participant
