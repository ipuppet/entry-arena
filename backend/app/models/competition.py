"""Competition (room match) and participant models."""

from __future__ import annotations

import uuid as uuid_lib

from app.extensions import db
from app.utils import to_iso, utcnow

COMPETITION_STATUSES = ("draft", "open", "running", "finished")
PARTICIPANT_STATUSES = ("joined", "in_progress", "finished", "abandoned")


class Competition(db.Model):
    __tablename__ = "competitions"
    __table_args__ = (
        db.Index("ix_competitions_status_created", "status", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(32), unique=True, nullable=False, default=lambda: uuid_lib.uuid4().hex)
    title = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(500), nullable=False, default="")
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    # Admin-designated set chosen by the creator.  If the bank is deleted the
    # snapshots in participants' answers keep their history readable.
    bank_id = db.Column(
        db.Integer, db.ForeignKey("question_banks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bank_name = db.Column(db.String(64), nullable=False, default="")
    # Columns the creator chose for this competition (all by default).
    columns = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(16), nullable=False, default="draft")
    # Public competitions are listed and can be joined directly; private ones
    # stay out of other users' lists and require the invite code.
    visibility = db.Column(db.String(16), nullable=False, default="public")
    join_code = db.Column(db.String(12), unique=True, nullable=False, index=True)
    # Thresholds: below either one the effective score is 0.
    min_speed_cpm = db.Column(db.Integer, nullable=False, default=0)
    min_accuracy = db.Column(db.Float, nullable=False, default=0.0)
    # None inherits each participant's personal preference; True/False is a
    # competition-wide override chosen by the creator.
    show_error_hints = db.Column(db.Boolean, nullable=True, default=None)
    # Same tri-state inheritance: None follows each participant's personal
    # preference, True/False lets the creator allow or forbid going back to
    # edit an already committed row.
    allow_answer_revision = db.Column(db.Boolean, nullable=True, default=None)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    creator = db.relationship("User", foreign_keys=[creator_id])
    bank = db.relationship("QuestionBank")
    participants = db.relationship(
        "CompetitionParticipant",
        back_populates="competition",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CompetitionParticipant.id",
        lazy="selectin",
    )
    sessions = db.relationship("PracticeSession", back_populates="competition")

    @property
    def participant_count(self) -> int:
        return len(self.participants)

    def to_dict(
        self, include_bank: bool = False, include_join_code: bool = False
    ) -> dict:
        creator = self.creator
        data = {
            "uuid": self.uuid,
            "title": self.title,
            "description": self.description or "",
            "status": self.status,
            "visibility": self.visibility,
            # Callers decide who may see the invite code.  It defaults to hidden
            # so a new serialization site cannot accidentally leak it.
            "join_code": self.join_code if include_join_code else None,
            "min_speed_cpm": self.min_speed_cpm,
            "min_accuracy": self.min_accuracy,
            "show_error_hints": self.show_error_hints,
            "allow_answer_revision": self.allow_answer_revision,
            "columns": [dict(column) for column in (self.columns or [])],
            "bank_uuid": self.bank.uuid if self.bank else None,
            "bank_name": self.bank_name,
            "participant_count": self.participant_count,
            "started_at": to_iso(self.started_at),
            "finished_at": to_iso(self.finished_at),
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
            "creator": (
                {
                    "uuid": creator.uuid,
                    "nickname": creator.nickname,
                    "username": creator.username,
                    "branch": creator.branch,
                }
                if creator
                else None
            ),
        }
        if include_bank:
            bank = self.bank
            data["bank"] = (
                {
                    "uuid": bank.uuid,
                    "name": bank.name,
                    "description": bank.description or "",
                    "columns": [dict(column) for column in (bank.columns or [])],
                    "question_count": bank.question_count,
                    "owner": {
                        "uuid": bank.owner.uuid,
                        "nickname": bank.owner.nickname,
                    }
                    if bank.owner
                    else None,
                }
                if bank
                else None
            )
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Competition {self.title} ({self.status})>"


class CompetitionParticipant(db.Model):
    __tablename__ = "competition_participants"
    __table_args__ = (
        db.UniqueConstraint("competition_id", "user_id", name="uq_competition_participants_user"),
        db.UniqueConstraint("session_id", name="uq_competition_participants_session"),
    )

    id = db.Column(db.Integer, primary_key=True)
    competition_id = db.Column(
        db.Integer,
        db.ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("practice_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    status = db.Column(db.String(16), nullable=False, default="joined")
    score = db.Column(db.Float, nullable=True)
    raw_score = db.Column(db.Float, nullable=True)
    speed_cpm = db.Column(db.Integer, nullable=True)
    accuracy = db.Column(db.Float, nullable=True)
    weighted_speed_cpm = db.Column(db.Float, nullable=True)
    speed_factor = db.Column(db.Float, nullable=True)
    accuracy_factor = db.Column(db.Float, nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    answered_count = db.Column(db.Integer, nullable=True)
    correct_count = db.Column(db.Integer, nullable=True)
    total_count = db.Column(db.Integer, nullable=True)
    joined_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    competition = db.relationship("Competition", back_populates="participants")
    user = db.relationship("User")
    session = db.relationship("PracticeSession")

    def to_dict(self, include_user: bool = False, rank: int | None = None) -> dict:
        data = {
            "status": self.status,
            "session_uuid": self.session.uuid if self.session else None,
            "score": self.score,
            "raw_score": self.raw_score,
            "speed_cpm": self.speed_cpm,
            "accuracy": self.accuracy,
            "weighted_speed_cpm": self.weighted_speed_cpm,
            "speed_factor": self.speed_factor,
            "accuracy_factor": self.accuracy_factor,
            "duration_ms": self.duration_ms,
            "answered_count": self.answered_count,
            "correct_count": self.correct_count,
            "total_count": self.total_count,
            "joined_at": to_iso(self.joined_at),
            "finished_at": to_iso(self.finished_at),
        }
        if rank is not None:
            data["rank"] = rank
        if include_user:
            data["user"] = {
                "uuid": self.user.uuid,
                "username": self.user.username,
                "nickname": self.user.nickname,
                "branch": self.user.branch,
            }
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<CompetitionParticipant competition={self.competition_id} user={self.user_id} {self.status}>"
