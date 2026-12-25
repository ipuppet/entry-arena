"""Question bank and question models."""

from __future__ import annotations

import uuid as uuid_lib

from sqlalchemy import func, select
from sqlalchemy.orm import column_property

from app.extensions import db
from app.utils import to_iso, utcnow

BANK_STATUSES = ("ready", "pending", "approved", "rejected")
BANK_VISIBILITIES = ("public", "private")


class QuestionBank(db.Model):
    __tablename__ = "question_banks"
    __table_args__ = (
        db.Index("ix_question_banks_status_visibility", "status", "visibility"),
    )

    id = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(32), unique=True, nullable=False, default=lambda: uuid_lib.uuid4().hex)
    name = db.Column(db.String(64), nullable=False)
    description = db.Column(db.String(500), nullable=False, default="")
    # Custom column layout: [{"key": "...", "header": "..."}].
    columns = db.Column(db.JSON, nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    status = db.Column(db.String(16), nullable=False, default="ready")
    visibility = db.Column(
        db.String(16), nullable=False, default="private", server_default="private"
    )
    # Admin-designated "套题": approved public banks that may be chosen by
    # any creator.  A creator may also choose any bank they own, including a
    # private one, without this flag.
    is_competition_set = db.Column(db.Boolean, nullable=False, default=False)
    reject_reason = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    owner = db.relationship(
        "User", foreign_keys=[owner_id], backref=db.backref("question_banks", lazy="dynamic")
    )
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    questions = db.relationship(
        "Question",
        back_populates="bank",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Question.seq",
    )

    def to_dict(
        self,
        include_questions: bool = False,
        include_owner: bool = False,
        include_review: bool = False,
    ) -> dict:
        data = {
            "uuid": self.uuid,
            "name": self.name,
            "description": self.description or "",
            "columns": [dict(column) for column in (self.columns or [])],
            "status": self.status,
            "visibility": self.visibility,
            "is_competition_set": bool(self.is_competition_set),
            "question_count": self.question_count,
            "reject_reason": self.reject_reason,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }
        if include_owner:
            data["owner"] = {
                "uuid": self.owner.uuid,
                "nickname": self.owner.nickname,
                "username": self.owner.username,
                "branch": self.owner.branch,
            }
        if include_review:
            data["reviewed_at"] = to_iso(self.reviewed_at)
            data["reviewer"] = (
                {
                    "uuid": self.reviewer.uuid,
                    "nickname": self.reviewer.nickname,
                }
                if self.reviewer
                else None
            )
        if include_questions:
            data["questions"] = [q.to_dict() for q in self.questions]
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<QuestionBank {self.name} ({self.status})>"


class Question(db.Model):
    __tablename__ = "questions"
    __table_args__ = (
        db.UniqueConstraint("bank_id", "seq", name="uq_questions_bank_seq"),
    )

    id = db.Column(db.Integer, primary_key=True)
    bank_id = db.Column(
        db.Integer,
        db.ForeignKey("question_banks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq = db.Column(db.Integer, nullable=False)
    # A question is one row of strings aligned positionally with bank.columns.
    values = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    bank = db.relationship("QuestionBank", back_populates="questions")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "seq": self.seq,
            "values": list(self.values or []),
            "created_at": to_iso(self.created_at),
        }


# A correlated COUNT subquery keeps the "how many questions?" answer available
# on every bank without loading the questions themselves.  The previous
# `len(self.questions)` property forced the selectin loader to hydrate every
# question row (and its JSON values) just to render a bank list page.
QuestionBank.question_count = column_property(
    select(func.count(Question.id))
    .where(Question.bank_id == QuestionBank.id)
    .correlate_except(Question)
    .scalar_subquery()
)
