"""Practice session and per-question answer models."""

from __future__ import annotations

import uuid as uuid_lib

from app.extensions import db
from app.services import scoring
from app.utils import to_iso, utcnow

SESSION_STATUSES = ("in_progress", "finished", "abandoned")


class PracticeSession(db.Model):
    __tablename__ = "practice_sessions"
    __table_args__ = (
        db.Index("ix_practice_sessions_user_started", "user_id", "started_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(32), unique=True, nullable=False, default=lambda: uuid_lib.uuid4().hex)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    # Question banks can be deleted; history must stay readable via bank_name.
    bank_id = db.Column(
        db.Integer,
        db.ForeignKey("question_banks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    bank_name = db.Column(db.String(64), nullable=False, default="")
    # Snapshot of the selected column definitions for this attempt.
    columns = db.Column(db.JSON, nullable=False, default=list)
    # Set when this session is a competition attempt.  `raw_score` keeps the
    # pre-threshold score; `score` is 0 when a competition threshold is missed.
    competition_id = db.Column(
        db.Integer,
        db.ForeignKey("competitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    min_speed_cpm = db.Column(db.Integer, nullable=True)
    min_accuracy = db.Column(db.Float, nullable=True)
    total_count = db.Column(db.Integer, nullable=False, default=0)
    answered_count = db.Column(db.Integer, nullable=False, default=0)
    correct_count = db.Column(db.Integer, nullable=False, default=0)
    wrong_count = db.Column(db.Integer, nullable=False, default=0)
    score = db.Column(db.Float, nullable=False, default=0)
    raw_score = db.Column(db.Float, nullable=False, default=0)
    accuracy = db.Column(db.Float, nullable=False, default=0.0)
    speed_cpm = db.Column(db.Integer, nullable=False, default=0)
    total_chars = db.Column(db.Integer, nullable=False, default=0)
    threshold_met = db.Column(db.Boolean, nullable=False, default=True)
    duration_ms = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(16), nullable=False, default="in_progress")
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", backref=db.backref("practice_sessions", lazy="dynamic"))
    bank = db.relationship("QuestionBank")
    competition = db.relationship("Competition", back_populates="sessions")
    answers = db.relationship(
        "PracticeAnswer",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="PracticeAnswer.seq",
        lazy="selectin",
    )

    def to_dict(self, include_answers: bool = False, include_user: bool = False) -> dict:
        competition_override = (
            self.competition.show_error_hints if self.competition is not None else None
        )
        if competition_override is not None:
            effective_hints = bool(competition_override)
        else:
            effective_hints = bool(self.user.show_error_hints) if self.user else True
        revision_override = (
            self.competition.allow_answer_revision
            if self.competition is not None
            else None
        )
        if revision_override is not None:
            effective_revision = bool(revision_override)
        else:
            effective_revision = (
                bool(self.user.allow_answer_revision) if self.user else False
            )
        data = {
            "uuid": self.uuid,
            "bank_uuid": self.bank.uuid if self.bank else None,
            "bank_name": self.bank_name,
            "columns": [dict(column) for column in (self.columns or [])],
            # Scoring counts are answer cells (rows × selected columns).
            "total_count": self.total_count,
            "answered_count": self.answered_count,
            "correct_count": self.correct_count,
            "wrong_count": self.wrong_count,
            "score": self.score,
            "raw_score": self.raw_score,
            "accuracy": self.accuracy,
            "speed_cpm": self.speed_cpm,
            "total_chars": self.total_chars,
            "threshold_met": bool(self.threshold_met),
            "min_speed_cpm": self.min_speed_cpm,
            "min_accuracy": self.min_accuracy,
            "duration_ms": self.duration_ms,
            "show_error_hints": effective_hints,
            "allow_answer_revision": effective_revision,
            "status": self.status,
            "started_at": to_iso(self.started_at),
            "finished_at": to_iso(self.finished_at),
            "created_at": to_iso(self.created_at),
            "competition": (
                {
                    "uuid": self.competition.uuid,
                    "title": self.competition.title,
                    "status": self.competition.status,
                    "show_error_hints": self.competition.show_error_hints,
                    "allow_answer_revision": self.competition.allow_answer_revision,
                }
                if self.competition
                else None
            ),
        }
        if include_user:
            data["user"] = {
                "uuid": self.user.uuid,
                "nickname": self.user.nickname,
                "username": self.user.username,
            }
        if include_answers:
            data["answers"] = [a.to_dict() for a in sorted(self.answers, key=lambda a: a.seq)]
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<PracticeSession {self.uuid} {self.status}>"


class PracticeAnswer(db.Model):
    __tablename__ = "practice_answers"
    __table_args__ = (
        db.UniqueConstraint("session_id", "seq", name="uq_practice_answers_session_seq"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("practice_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_id = db.Column(
        db.Integer, db.ForeignKey("questions.id", ondelete="SET NULL"), nullable=True
    )
    seq = db.Column(db.Integer, nullable=False)
    # Snapshot of the selected target values at session creation time.
    target_values = db.Column(db.JSON, nullable=False, default=list)
    # Snapshot of what the user entered (NULL = not answered / not attempted).
    input_values = db.Column(db.JSON, nullable=True)
    elapsed_ms = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    session = db.relationship("PracticeSession", back_populates="answers")

    def to_dict(self) -> dict:
        targets = list(self.target_values or [])
        inputs = list(self.input_values) if self.input_values is not None else None
        fields_correct = (
            [index < len(inputs) and inputs[index] == target for index, target in enumerate(targets)]
            if inputs is not None
            else []
        )
        field_points = [scoring.cell_points(target) for target in targets]
        earned_points = [
            points if correct else 0
            for points, correct in zip(field_points, fields_correct)
        ]
        return {
            "seq": self.seq,
            "target_values": targets,
            "input_values": inputs,
            "elapsed_ms": self.elapsed_ms,
            "answered": inputs is not None,
            "fields_correct": fields_correct,
            "field_points": field_points,
            "earned_points": earned_points,
        }
