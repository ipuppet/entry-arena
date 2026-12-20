"""Practice history, lookup and aggregate stats."""

from __future__ import annotations

from sqlalchemy import func, select

from app.extensions import db
from app.models.practice import AnswerSession, SessionQuestion
from app.models.user import User
from app.utils import paginated
from app.errors import ApiError

def list_sessions(user: User, page: int, page_size: int, status: str | None = None) -> dict:
    stmt = select(AnswerSession).where(AnswerSession.user_id == user.id)
    if status:
        if status not in ("in_progress", "finished", "abandoned"):
            raise ApiError("VALIDATION_ERROR", "status 参数不合法", 400)
        stmt = stmt.where(AnswerSession.status == status)
    stmt = stmt.order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = [session.to_dict() for session in rows]
    return paginated(items, page, page_size, total)


def require_session(uuid: str, user: User) -> AnswerSession:
    session = db.session.scalar(select(AnswerSession).where(AnswerSession.uuid == uuid))
    if session is None or (session.user_id != user.id and not user.is_admin):
        # Hide other users' sessions behind 404 to avoid leaking ids.
        raise ApiError("SESSION_NOT_FOUND", "练习记录不存在", 404)
    return session


def practice_stats_for(user: User, recent: int = 5) -> dict:
    total_questions = db.session.scalar(
        select(func.count(SessionQuestion.id))
        .join(AnswerSession, SessionQuestion.session_id == AnswerSession.id)
        .where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "finished",
        )
    ) or 0
    totals = db.session.execute(
        select(
            func.count(AnswerSession.id),
            func.coalesce(func.sum(AnswerSession.correct_cells), 0),
            func.coalesce(func.avg(AnswerSession.score), 0.0),
            func.coalesce(func.avg(AnswerSession.accuracy), 0.0),
            func.coalesce(func.max(AnswerSession.score), 0),
            func.coalesce(func.avg(AnswerSession.speed_cpm), 0.0),
        ).where(
            AnswerSession.user_id == user.id, AnswerSession.status == "finished"
        )
    ).one()
    session_count = int(totals[0] or 0)
    # In-progress attempts always appear in the home recent list so users can
    # re-enter after leaving the practice page.  Completed sessions fill the
    # remaining slots; abandoned and cancelled sessions are not shown here.
    active_rows = db.session.scalars(
        select(AnswerSession)
        .where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "in_progress",
        )
        .order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
        .limit(recent)
    ).all()
    remaining = max(0, recent - len(active_rows))
    finished_rows = []
    if remaining:
        finished_rows = db.session.scalars(
            select(AnswerSession)
            .where(
                AnswerSession.user_id == user.id,
                AnswerSession.status == "finished",
            )
            .order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
            .limit(remaining)
        ).all()
    recent_rows = list(active_rows) + list(finished_rows)
    return {
        "session_count": session_count,
        "total_questions": int(total_questions or 0),
        "total_correct": int(totals[1] or 0),
        "avg_score": round(float(totals[2] or 0.0), 2),
        "avg_accuracy": round(float(totals[3] or 0.0), 4),
        "best_score": round(float(totals[4] or 0.0), 1),
        "avg_speed_cpm": round(float(totals[5] or 0.0), 1),
        "recent": [session.to_dict() for session in recent_rows],
    }
