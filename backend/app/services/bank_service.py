"""Question bank lifecycle, visibility and permission rules.

Routes stay thin: they parse the request, call one of these functions and
serialize the result.  All state transitions are enforced here so the same
rules apply to HTTP, CLI and the scheduled competition lifecycle.
"""

from __future__ import annotations

import threading
from functools import wraps

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from flask import current_app

from app.extensions import db
from app.models.bank import BANK_STATUSES, BANK_VISIBILITIES, Question, QuestionBank
from app.models.competition import Competition
from app.models.practice import AnswerSession
from app.models.user import User
from app.services import audit_service
from app.utils import (
    ApiError,
    clean_columns,
    clean_question_values,
    clean_text,
    paginated,
    utcnow,
)


# Bank mutations and their quota checks are serialized in this worker.  It is a
# separate lock from competition_guard; functions that need both always acquire
# the bank lock first and then the competition lock (never the reverse).
_BANK_LOCK = threading.RLock()


def _bank_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _BANK_LOCK:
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


def list_competition_sets() -> list[dict]:
    """Approved public banks designated by an admin as competition sets."""
    stmt = (
        select(QuestionBank)
        .where(
            QuestionBank.status == "approved",
            QuestionBank.visibility == "public",
            QuestionBank.is_competition_set.is_(True),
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


# ---------------------------------------------------------------------------
# Create / update / delete
# ---------------------------------------------------------------------------

def _clean_name(value) -> str:
    return clean_text(value, "题库名称", 1, 64)


def _clean_description(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "描述必须是字符串", 400)
    if len(value) > 500:
        raise ApiError("VALIDATION_ERROR", "描述长度不能超过 500 个字符", 400)
    return value.strip()


def _clean_visibility(value) -> str:
    if value is None:
        return "private"
    if value not in BANK_VISIBILITIES:
        raise ApiError("VALIDATION_ERROR", "visibility 只能是 public 或 private", 400)
    return value


@_bank_serialized
def create_bank(
    user: User, *, name, description=None, visibility=None, columns=None
) -> QuestionBank:
    quota = current_app.config.get("MAX_BANKS_PER_USER", 20)
    current = db.session.scalar(
        select(func.count(QuestionBank.id)).where(QuestionBank.owner_id == user.id)
    ) or 0
    if current >= quota:
        raise ApiError(
            "QUOTA_EXCEEDED", f"每位用户最多创建 {quota} 个题库", 429
        )
    bank = QuestionBank(
        name=_clean_name(name),
        description=_clean_description(description),
        visibility=_clean_visibility(visibility),
        columns=clean_columns(columns),
        owner_id=user.id,
        status="draft",
    )
    db.session.add(bank)
    db.session.commit()
    return bank


@_bank_serialized
def update_bank(bank: QuestionBank, user: User, data: dict) -> QuestionBank:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以修改题库", 403)
    has_content_changes = any(key in data for key in ("name", "description"))
    if has_content_changes and bank.status not in ("draft", "rejected"):
        raise ApiError("BANK_LOCKED", "只有草稿或已驳回的题库可以编辑", 409)
    if "name" in data:
        bank.name = _clean_name(data["name"])
    if "description" in data:
        bank.description = _clean_description(data["description"])
    if "visibility" in data:
        visibility = _clean_visibility(data["visibility"])
        if visibility == "private" and bank.visibility != "private":
            # Changing visibility never re-opens content review, but it must
            # not pull a bank out from under a published/running competition.
            from app.services.competition_service import competition_guard

            with competition_guard():
                db.session.refresh(bank)
                if bank.owner_id != user.id:
                    raise ApiError("FORBIDDEN", "只有创建者可以修改题库", 403)
                if _live_competition_count(bank.id):
                    raise ApiError(
                        "BANK_IN_USE",
                        "该题库正被已发布或进行中的比赛使用，暂时不能设为私有",
                        409,
                    )
                bank.visibility = visibility
                # A private bank can no longer be selected for new
                # competitions; the admin may designate it again when public.
                bank.is_competition_set = False
                bank.updated_at = utcnow()
        else:
            bank.visibility = visibility
    db.session.commit()
    return bank


@_bank_serialized
def delete_bank(bank: QuestionBank, user: User) -> None:
    from app.services.competition_service import competition_guard

    with competition_guard():
        db.session.refresh(bank)
        if bank.owner_id != user.id and not user.is_admin:
            raise ApiError("FORBIDDEN", "只有创建者或管理员可以删除题库", 403)
        if _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE", "该题库仍被已发布或进行中的比赛使用，暂时不能删除", 409
            )
        # Keep history readable: detach sessions/competitions but leave the
        # bank_name snapshots and the participants' answer snapshots intact.
        db.session.execute(
            AnswerSession.__table__.update()
            .where(AnswerSession.bank_id == bank.id)
            .values(bank_id=None)
        )
        db.session.execute(
            Competition.__table__.update()
            .where(Competition.bank_id == bank.id)
            .values(bank_id=None)
        )
        if user.is_admin and user.id != bank.owner_id:
            audit_service.record(
                user,
                "bank.delete",
                "bank",
                bank.uuid,
                {"name": bank.name, "owner_id": bank.owner_id},
            )
        db.session.delete(bank)
        db.session.commit()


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


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

@_bank_serialized
def replace_questions(
    bank: QuestionBank, user: User, raw_columns, raw_questions
) -> QuestionBank:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以修改题目", 403)
    if bank.status not in ("draft", "rejected"):
        raise ApiError("BANK_LOCKED", "只有草稿或已驳回的题库可以编辑题目", 409)
    if not isinstance(raw_questions, list):
        raise ApiError("VALIDATION_ERROR", "questions 必须是数组", 400)
    if len(raw_questions) == 0:
        raise ApiError("VALIDATION_ERROR", "题库至少需要 1 道题", 400)
    if len(raw_questions) > 1000:
        raise ApiError("VALIDATION_ERROR", "题库最多 1000 道题", 400)

    # Validate the layout and every row before changing any persisted state.
    columns = clean_columns(raw_columns)
    rows = []
    for seq, item in enumerate(raw_questions, start=1):
        if not isinstance(item, dict) or "values" not in item:
            raise ApiError("VALIDATION_ERROR", f"第 {seq} 题格式不合法", 400)
        rows.append(clean_question_values(item["values"], len(columns), seq))

    try:
        # Whole-list replacement happens in one transaction: either all new
        # rows are in place or the previous list survives.
        bank.columns = columns
        bank.questions.clear()
        db.session.flush()
        for seq, row in enumerate(rows, start=1):
            bank.questions.append(Question(seq=seq, values=row))
        bank.updated_at = utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return bank


# ---------------------------------------------------------------------------
# Lifecycle transitions
# ---------------------------------------------------------------------------

def _require_owner(bank: QuestionBank, user: User) -> None:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以执行此操作", 403)


@_bank_serialized
def submit_bank(bank: QuestionBank, user: User) -> QuestionBank:
    _require_owner(bank, user)
    if bank.status not in ("draft", "rejected"):
        raise ApiError("INVALID_STATUS", "只有草稿或已驳回的题库可以提交审核", 409)
    if not bank.questions:
        raise ApiError("EMPTY_BANK", "题库至少需要 1 道题才能提交", 409)
    bank.status = "pending"
    bank.reject_reason = None
    bank.reviewed_by = None
    bank.reviewed_at = None
    bank.updated_at = utcnow()
    db.session.commit()
    return bank


@_bank_serialized
def withdraw_bank(bank: QuestionBank, user: User) -> QuestionBank:
    from app.services.competition_service import competition_guard

    with competition_guard():
        db.session.refresh(bank)
        _require_owner(bank, user)
        if bank.status not in ("pending", "approved"):
            raise ApiError("INVALID_STATUS", "只有待审核或已通过的题库可以撤回", 409)
        if _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE", "该题库仍被已发布或进行中的比赛使用，暂时不能撤回", 409
            )
        bank.status = "draft"
        # A withdrawn bank is no longer usable as a competition set until an
        # admin designates it again after re-approval.
        bank.is_competition_set = False
        bank.updated_at = utcnow()
        db.session.commit()
        return bank


@_bank_serialized
def set_competition_set(bank: QuestionBank, reviewer: User, value) -> QuestionBank:
    """Reviewer/admin: mark/unmark an approved public bank as a competition set."""
    from app.services.competition_service import competition_guard

    with competition_guard():
        db.session.refresh(bank)
        if not reviewer.can_review:
            raise ApiError("FORBIDDEN", "需要审核员或管理员权限", 403)
        if not isinstance(value, bool):
            raise ApiError("VALIDATION_ERROR", "is_competition_set 必须是布尔值", 400)
        if value and not is_available(bank):
            raise ApiError(
                "BANK_NOT_AVAILABLE", "只有已通过审核且公开的题库可以设为比赛套题", 409
            )
        if not value and _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE", "该套题仍被已发布或进行中的比赛使用，暂时不能取消套题", 409
            )
        bank.is_competition_set = value
        bank.updated_at = utcnow()
        audit_service.record(
            reviewer,
            "competition_set.update",
            "bank",
            bank.uuid,
            {"name": bank.name, "is_competition_set": value},
        )
        db.session.commit()
        return bank


@_bank_serialized
def review_bank(bank: QuestionBank, reviewer: User, action, reason=None) -> QuestionBank:
    if not reviewer.can_review:
        raise ApiError("FORBIDDEN", "需要审核员或管理员权限", 403)
    if bank.status != "pending":
        raise ApiError("INVALID_STATUS", "只有待审核的题库可以审核", 409)
    if action not in ("approve", "reject"):
        raise ApiError("VALIDATION_ERROR", "action 只能是 approve 或 reject", 400)
    if action == "reject":
        if not isinstance(reason, str) or not reason.strip():
            raise ApiError("REASON_REQUIRED", "驳回必须填写原因", 400)
        reason = reason.strip()
        if len(reason) > 500:
            raise ApiError("VALIDATION_ERROR", "驳回原因不能超过 500 个字符", 400)
        bank.status = "rejected"
        bank.reject_reason = reason
    else:
        bank.status = "approved"
        bank.reject_reason = None
    bank.reviewed_by = reviewer.id
    bank.reviewed_at = utcnow()
    bank.updated_at = utcnow()
    audit_service.record(
        reviewer,
        "bank.review",
        "bank",
        bank.uuid,
        {"name": bank.name, "action": action, "reason": reason},
    )
    db.session.commit()
    return bank
