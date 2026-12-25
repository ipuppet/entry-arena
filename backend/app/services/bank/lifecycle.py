"""Creating, updating and deleting question banks."""

from __future__ import annotations

from flask import current_app
from sqlalchemy import func, select

from app.errors import ApiError
from app.extensions import db
from app.models.bank import BANK_VISIBILITIES, QuestionBank
from app.models.competition import Competition
from app.models.practice import AnswerSession
from app.models.user import User
from app.services import audit_service
from app.services.bank_columns import clean_columns
from app.utils import clean_text, utcnow

from .core import _bank_serialized, _live_competition_count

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
    quota = current_app.config["MAX_BANKS_PER_USER"]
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
        status="ready",
    )
    db.session.add(bank)
    db.session.commit()
    return bank


@_bank_serialized
def update_bank(bank: QuestionBank, user: User, data: dict) -> QuestionBank:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以修改题库", 403)
    has_content_changes = any(key in data for key in ("name", "description"))
    if has_content_changes and bank.status not in ("ready", "rejected"):
        raise ApiError("BANK_LOCKED", "只有已就绪或已驳回的题库可以编辑", 409)
    if has_content_changes:
        # A ready private bank chosen by an open/running competition must
        # stay stable until that competition ends.
        from app.services.competition import competition_guard

        with competition_guard():
            if _live_competition_count(bank.id):
                raise ApiError(
                    "BANK_IN_USE",
                    "该题库正被报名中或进行中的比赛使用，暂时不能修改",
                    409,
                )
    if "name" in data:
        bank.name = _clean_name(data["name"])
    if "description" in data:
        bank.description = _clean_description(data["description"])
    if "visibility" in data:
        visibility = _clean_visibility(data["visibility"])
        if visibility == "private" and bank.visibility != "private":
            # Changing visibility never re-opens content review, but it must
            # not pull a bank out from under an open/running competition.
            from app.services.competition import competition_guard

            with competition_guard():
                db.session.refresh(bank)
                if bank.owner_id != user.id:
                    raise ApiError("FORBIDDEN", "只有创建者可以修改题库", 403)
                if _live_competition_count(bank.id):
                    raise ApiError(
                        "BANK_IN_USE",
                        "该题库正被报名中或进行中的比赛使用，暂时不能设为私有",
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
    from app.services.competition import competition_guard

    with competition_guard():
        db.session.refresh(bank)
        if bank.owner_id != user.id and not user.is_admin:
            raise ApiError("FORBIDDEN", "只有创建者或管理员可以删除题库", 403)
        if _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE", "该题库仍被报名中或进行中的比赛使用，暂时不能删除", 409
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
