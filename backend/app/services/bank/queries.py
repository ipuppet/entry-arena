"""Question bank list and admin query scopes."""

from __future__ import annotations

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from app.errors import ApiError
from app.extensions import db
from app.models.bank import BANK_STATUSES, QuestionBank
from app.models.user import User
from app.utils import paginated

def _paginate_banks(stmt, page: int, page_size: int, *, include_owner: bool):
    if include_owner:
        # to_dict(include_owner=True) reads ``bank.owner`` for every row; load
        # them all in one query rather than one SELECT per bank.
        stmt = stmt.options(selectinload(QuestionBank.owner))
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = [
        b.to_dict(include_owner=include_owner) for b in rows
    ]
    return paginated(items, page, page_size, total)


def list_available(page: int, page_size: int) -> dict:
    stmt = (
        select(QuestionBank)
        .where(QuestionBank.status == "approved", QuestionBank.visibility == "public")
        .order_by(QuestionBank.updated_at.desc(), QuestionBank.id.desc())
    )
    return _paginate_banks(stmt, page, page_size, include_owner=True)


def list_mine(user: User, page: int, page_size: int) -> dict:
    stmt = (
        select(QuestionBank)
        .where(QuestionBank.owner_id == user.id)
        .order_by(QuestionBank.updated_at.desc(), QuestionBank.id.desc())
    )
    return _paginate_banks(stmt, page, page_size, include_owner=False)


def list_visible(user: User, page: int, page_size: int) -> dict:
    """All public approved banks plus every bank owned by the current user."""
    stmt = (
        select(QuestionBank)
        .where(
            or_(
                QuestionBank.owner_id == user.id,
                and_(
                    QuestionBank.status == "approved",
                    QuestionBank.visibility == "public",
                ),
            )
        )
        .order_by(QuestionBank.updated_at.desc(), QuestionBank.id.desc())
    )
    return _paginate_banks(stmt, page, page_size, include_owner=True)


def list_competition_sets(user: User) -> list[dict]:
    """Sets the current user may choose when creating a competition.

    This is every admin-designated approved public set plus every bank the
    user owns (private banks included).  Empty banks are left out because a
    competition cannot start an attempt without questions.
    """
    stmt = (
        select(QuestionBank)
        .where(
            QuestionBank.question_count > 0,
            or_(
                QuestionBank.owner_id == user.id,
                and_(
                    QuestionBank.status == "approved",
                    QuestionBank.visibility == "public",
                    QuestionBank.is_competition_set.is_(True),
                ),
            ),
        )
        .options(selectinload(QuestionBank.owner))
        .order_by(QuestionBank.updated_at.desc(), QuestionBank.id.desc())
    )
    rows = db.session.scalars(stmt).all()
    return [b.to_dict(include_owner=True) for b in rows]


def list_for_admin(status: str | None, page: int, page_size: int) -> dict:
    stmt = select(QuestionBank)
    if status:
        if status not in BANK_STATUSES:
            raise ApiError("VALIDATION_ERROR", "status 参数不合法", 400)
        stmt = stmt.where(QuestionBank.status == status)
    stmt = stmt.order_by(QuestionBank.updated_at.desc(), QuestionBank.id.desc())
    return _paginate_banks(stmt, page, page_size, include_owner=True)
