"""Bank review lifecycle: submit, withdraw, approve/reject, competition-set flag."""

from __future__ import annotations

from app.errors import ApiError
from app.extensions import db
from app.models.bank import QuestionBank
from app.models.user import User
from app.services import audit_service
from app.utils import utcnow

from .core import (
    _bank_serialized,
    _live_competition_count,
    _require_owner,
    is_available,
)

@_bank_serialized
def submit_bank(bank: QuestionBank, user: User) -> QuestionBank:
    _require_owner(bank, user)
    if bank.status not in ("ready", "rejected"):
        raise ApiError("INVALID_STATUS", "只有已就绪或已驳回的题库可以提交审核", 409)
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
    from app.services.competition import competition_guard

    with competition_guard():
        db.session.refresh(bank)
        _require_owner(bank, user)
        if bank.status not in ("pending", "approved"):
            raise ApiError("INVALID_STATUS", "只有审核中或已通过的题库可以撤回", 409)
        if _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE", "该题库仍被报名中或进行中的比赛使用，暂时不能撤回", 409
            )
        bank.status = "ready"
        # A withdrawn bank is no longer usable as a competition set until an
        # admin designates it again after re-approval.
        bank.is_competition_set = False
        bank.updated_at = utcnow()
        db.session.commit()
        return bank


@_bank_serialized
def set_competition_set(bank: QuestionBank, reviewer: User, value) -> QuestionBank:
    """Reviewer/admin: mark/unmark an approved public bank as a competition set."""
    from app.services.competition import competition_guard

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
                "BANK_IN_USE", "该套题仍被报名中或进行中的比赛使用，暂时不能取消套题", 409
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
        raise ApiError("INVALID_STATUS", "只有审核中的题库可以审核", 409)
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
