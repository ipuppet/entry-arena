"""Shared bank lock, visibility rules and live-usage checks."""

from __future__ import annotations

from functools import wraps

from sqlalchemy import func, select

from app.extensions import db
from app.errors import ApiError
from app.models.bank import QuestionBank
from app.models.competition import Competition
from app.models.user import User
from app.infra.locks import distributed_lock

# Bank mutations and their quota checks are serialized by a shared Redis lock.
# It is a separate lock from competition_guard; functions that need both always
# acquire the bank lock first and then the competition lock (never the reverse).
def _bank_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with distributed_lock("bank"):
            return func(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Lookup / visibility
# ---------------------------------------------------------------------------

def find_bank_by_uuid(uuid: str) -> QuestionBank | None:
    return db.session.scalar(select(QuestionBank).where(QuestionBank.uuid == uuid))


def can_view(bank: QuestionBank, user: User) -> bool:
    if user.is_admin or bank.owner_id == user.id:
        return True
    return bank.status == "approved" and bank.visibility == "public"


def is_available(bank: QuestionBank) -> bool:
    return bank.status == "approved" and bank.visibility == "public"


def require_visible_bank(uuid: str, user: User) -> QuestionBank:
    bank = find_bank_by_uuid(uuid)
    # 404 rather than 403 so private/foreign pools do not leak their existence.
    if bank is None or not can_view(bank, user):
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)
    return bank

def _live_competition_count(bank_id: int) -> int:
    """Published or running competitions must keep their chosen set usable."""
    return int(
        db.session.scalar(
            select(func.count(Competition.id)).where(
                Competition.bank_id == bank_id,
                Competition.status.in_(("open", "running")),
            )
        )
        or 0
    )

def _require_owner(bank: QuestionBank, user: User) -> None:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以执行此操作", 403)
