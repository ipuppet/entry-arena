"""Practice session creation, first-show ack and cancellation.

Submission/finishing lives in ``finish.py``; both share the helpers and lock
from ``core`` and ``checkpoints``.
"""

from __future__ import annotations

from datetime import timedelta

from flask import current_app
from sqlalchemy import func, select

from app.errors import ApiError
from app.extensions import db
from app.models.practice import AnswerSession, SessionQuestion
from app.models.user import User
from app.services import bank as bank_service
from app.services.bank_columns import resolve_columns
from app.utils import utcnow

from .core import (
    practice_guard,
    _practice_serialized,
    _question_targets,
    _refresh_session_or_404,
    _require_active_competition_participant,
)

@_practice_serialized
def create_session(
    user: User,
    bank_uuid: str,
    preview: bool = False,
    competition=None,
    column_keys=None,
    commit: bool = True,
) -> dict:
    """Start a practice session (or return a non-scored preview).

    The owner can practice their own bank in any review state (including
    ready/pending/rejected) and regardless of visibility (banks default to
    private).  Other users can only practice approved public banks.  The owner
    may also preview their unapproved bank without creating a scored session.
    ``column_keys`` selects the columns to practise; omitted means all.  When
    ``competition`` is supplied the session snapshots its thresholds and is
    linked to that competition.
    """
    bank = bank_service.find_bank_by_uuid(bank_uuid) if isinstance(bank_uuid, str) else None
    # A competition attempt is authorized by the participant row (checked by
    # the competition service), so a participant may answer the competition's
    # own private bank without being able to view that bank elsewhere.
    is_competition_attempt = (
        competition is not None and bank is not None and competition.bank_id == bank.id
    )
    if bank is None or not (bank_service.can_view(bank, user) or is_competition_attempt):
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)

    bank_columns = [dict(column) for column in (bank.columns or [])]
    selected_columns = resolve_columns(bank_columns, column_keys)
    selected_keys = [column["key"] for column in selected_columns]
    questions = sorted(bank.questions, key=lambda q: q.seq)
    question_rows = [
        {
            "seq": question.seq,
            "values": _question_targets(question, bank_columns, selected_keys),
        }
        for question in questions
    ]

    if preview:
        # Public approved banks are visible to everyone and may be previewed
        # without creating a scored session; owners/admins may preview any.
        return {
            "preview": True,
            "bank": bank.to_dict(include_owner=True),
            "columns": selected_columns,
            "questions": question_rows,
        }

    if competition is None:
        if bank.status != "approved" and bank.owner_id != user.id:
            raise ApiError(
                "BANK_NOT_APPROVED", "题库尚未通过审核，仅创建者可以练习", 409
            )
        if bank.visibility != "public" and bank.owner_id != user.id:
            raise ApiError("BANK_NOT_APPROVED", "题库未公开，不能开始练习", 409)
    if not questions:
        raise ApiError("EMPTY_BANK", "题库没有题目", 409)

    now = utcnow()
    if competition is not None and competition.status != "running":
        raise ApiError("COMPETITION_NOT_RUNNING", "比赛当前不在进行中", 409)

    # Quota checks happen before any row is inserted.  Stale ordinary practice
    # sessions are auto-abandoned so users cannot permanently fill their quota.
    config = current_app.config
    stale_hours = config["STALE_SESSION_HOURS"]
    if stale_hours and stale_hours > 0:
        db.session.execute(
            AnswerSession.__table__.update()
            .where(
                AnswerSession.user_id == user.id,
                AnswerSession.status == "in_progress",
                AnswerSession.competition_id.is_(None),
                AnswerSession.started_at < now - timedelta(hours=stale_hours),
            )
            .values(status="abandoned", finished_at=now)
        )
    active = db.session.scalar(
        select(func.count(AnswerSession.id)).where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "in_progress",
        )
    ) or 0
    max_active = config["MAX_ACTIVE_SESSIONS"]
    if active >= max_active:
        raise ApiError(
            "QUOTA_EXCEEDED",
            f"未完成的练习过多（最多 {max_active} 个），请先结束已有练习",
            429,
        )
    total_sessions = db.session.scalar(
        select(func.count(AnswerSession.id)).where(AnswerSession.user_id == user.id)
    ) or 0
    max_total = config["MAX_SESSIONS_PER_USER"]
    if total_sessions >= max_total:
        raise ApiError(
            "QUOTA_EXCEEDED", f"练习记录数量已达上限（{max_total} 条）", 429
        )

    session = AnswerSession(
        user_id=user.id,
        bank_id=bank.id,
        bank_name=bank.name,
        columns=selected_columns,
        competition_id=competition.id if competition is not None else None,
        min_speed_cpm=competition.min_speed_cpm if competition is not None else None,
        min_accuracy=competition.min_accuracy if competition is not None else None,
        min_completion_rate=(
            competition.min_completion_rate if competition is not None else None
        ),
        # Cell-based scoring: total_cells is questions × selected columns.
        total_cells=len(questions) * len(selected_columns),
        status="in_progress",
        started_at=now,
        created_at=now,
    )
    db.session.add(session)
    db.session.flush()
    # Snapshot every selected target now so later bank edits/deletes cannot
    # change the outcome of an in-flight session.
    for question, row in zip(questions, question_rows):
        session.questions.append(
            SessionQuestion(
                question_id=question.id,
                seq=question.seq,
                target_values=row["values"],
                input_values=None,
                created_at=now,
            )
        )
    if commit:
        db.session.commit()
    else:
        db.session.flush()

    return {
        "preview": False,
        "session": session.to_dict(),
        "columns": selected_columns,
        "questions": question_rows,
    }


def mark_session_shown(session: AnswerSession, user: User) -> AnswerSession:
    """Record the server receipt of the client's "questions are on screen" ack.

    The first accepted receipt sets the authoritative timing origin.  Repeated
    calls (page refresh, retried request after a lost response) are idempotent
    and never reset the clock.
    """
    if session.competition_id is not None:
        from app.services import competition

        with competition.competition_guard():
            _refresh_session_or_404(session)
            return _mark_session_shown_locked(session, user)
    with practice_guard():
        _refresh_session_or_404(session)
        return _mark_session_shown_locked(session, user)


def _mark_session_shown_locked(session: AnswerSession, user: User) -> AnswerSession:
    if session.user_id != user.id:
        raise ApiError("FORBIDDEN", "只能操作自己的练习", 403)
    if session.status != "in_progress":
        raise ApiError("SESSION_FINISHED", "该练习已结束，不能开始计时", 409)
    _require_active_competition_participant(session)
    if session.timing_started_at is None:
        session.timing_started_at = utcnow()
        db.session.commit()
    return session

def discard_session(session: AnswerSession, user: User) -> None:
    """Discard an unfinished ordinary practice session completely.

    Cancelled practice leaves no history record and releases the active-session
    quota.  Competition attempts are single-use and cannot be cancelled.
    """
    with practice_guard():
        _refresh_session_or_404(session)
        if session.user_id != user.id:
            raise ApiError("FORBIDDEN", "只能取消自己的练习", 403)
        if session.competition_id is not None:
            raise ApiError("COMPETITION_SESSION", "比赛答题不能取消，请结束答题并提交", 409)
        if session.status != "in_progress":
            raise ApiError("SESSION_FINISHED", "已完成的练习不能取消", 409)
        db.session.delete(session)
        db.session.commit()
