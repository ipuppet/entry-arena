"""Replacing a ready bank's columns and question rows."""

from __future__ import annotations

from app.errors import ApiError
from app.extensions import db
from app.models.bank import Question, QuestionBank
from app.models.user import User
from app.services.bank_columns import clean_columns, clean_question_values
from app.utils import utcnow

from .core import _bank_serialized, _live_competition_count

@_bank_serialized
def replace_questions(
    bank: QuestionBank, user: User, raw_columns, raw_questions
) -> QuestionBank:
    if bank.owner_id != user.id:
        raise ApiError("FORBIDDEN", "只有创建者可以修改题目", 403)
    if bank.status not in ("ready", "rejected"):
        raise ApiError("BANK_LOCKED", "只有已就绪或已驳回的题库可以编辑题目", 409)
    from app.services.competition import competition_guard

    with competition_guard():
        if _live_competition_count(bank.id):
            raise ApiError(
                "BANK_IN_USE",
                "该题库正被报名中或进行中的比赛使用，暂时不能修改题目",
                409,
            )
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
