"""Competition (room match) and participant models."""

from __future__ import annotations

import uuid as uuid_lib
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import column_property

from app.extensions import db
from app.services import scoring
from app.utils import to_iso, utcnow

# Scoring fields mirrored from the linked AnswerSession when an attempt is
# finalized.  Keeping the list in one place means a newly added scoring column
# can never be copied in one write path and forgotten in another.
PARTICIPANT_SCORING_FIELDS = (
    "score",
    "raw_score",
    "speed_cpm",
    "accuracy",
    "weighted_speed_cpm",
    "speed_factor",
    "accuracy_factor",
    "duration_ms",
    "counted_cells",
    "completed_cells",
    "correct_cells",
    "total_cells",
    "completion_rate",
)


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
    # Thresholds: below any one the effective score is 0.
    min_speed_cpm = db.Column(db.Integer, nullable=False, default=0)
    min_accuracy = db.Column(db.Float, nullable=False, default=0.0)
    # Share of all answer cells that must contain a non-whitespace input.
    min_completion_rate = db.Column(db.Float, nullable=False, default=0.8)
    # None inherits each participant's personal preference; True/False is a
    # competition-wide override chosen by the creator.
    show_error_hints = db.Column(db.Boolean, nullable=True, default=None)
    # Same tri-state inheritance: None follows each participant's personal
    # preference, True/False lets the creator allow or forbid going back to
    # edit an already committed row.
    allow_answer_revision = db.Column(db.Boolean, nullable=True, default=None)
    # Countdown in seconds from ``started_at``.  0 means the room has no time
    # limit.  When the deadline is reached the server force-submits every
    # in-progress attempt and closes the competition.
    countdown_seconds = db.Column(db.Integer, nullable=False, default=0)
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
    )
    sessions = db.relationship("AnswerSession", back_populates="competition")

    @property
    def deadline_at(self):
        """Scheduled end of the countdown, or None when the room is untimed."""
        if not self.countdown_seconds or self.started_at is None:
            return None
        return self.started_at + timedelta(seconds=int(self.countdown_seconds))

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
            "min_completion_rate": self.min_completion_rate,
            "show_error_hints": self.show_error_hints,
            "allow_answer_revision": self.allow_answer_revision,
            "countdown_seconds": self.countdown_seconds or 0,
            "deadline_at": to_iso(self.deadline_at),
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
        db.ForeignKey("answer_sessions.id", ondelete="SET NULL"),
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
    counted_cells = db.Column(db.Integer, nullable=True)
    completed_cells = db.Column(db.Integer, nullable=True)
    correct_cells = db.Column(db.Integer, nullable=True)
    total_cells = db.Column(db.Integer, nullable=True)
    completion_rate = db.Column(db.Float, nullable=True)
    joined_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    competition = db.relationship("Competition", back_populates="participants")
    user = db.relationship("User")
    session = db.relationship("AnswerSession")

    def to_dict(self, include_user: bool = False, rank: int | None = None) -> dict:
        data = {
            "status": self.status,
            "session_uuid": self.session.uuid if self.session else None,
            "score": self.score,
            "raw_score": self.raw_score,
            "speed_cpm": self.speed_cpm,
            "accuracy": self.accuracy,
            "overall_accuracy": (
                round(self.correct_cells / self.total_cells, 4)
                if self.total_cells and self.correct_cells is not None
                else None
            ),
            "weighted_speed_cpm": self.weighted_speed_cpm,
            "speed_factor": self.speed_factor,
            "speed_plausible": scoring.is_speed_plausible(
                self.weighted_speed_cpm, self.duration_ms
            ),
            "accuracy_factor": self.accuracy_factor,
            "duration_ms": self.duration_ms,
            "counted_cells": self.counted_cells,
            "completed_cells": self.completed_cells,
            "correct_cells": self.correct_cells,
            "total_cells": self.total_cells,
            "completion_rate": self.completion_rate,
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

    def copy_scoring_from_session(self, session) -> None:
        """Mirror the finalized attempt's scoring snapshot onto this participant.

        Single write path for the denormalized leaderboard columns: callers
        never assign these fields one by one.
        """
        for name in PARTICIPANT_SCORING_FIELDS:
            setattr(self, name, getattr(session, name))
        self.finished_at = session.finished_at

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<CompetitionParticipant competition={self.competition_id} user={self.user_id} {self.status}>"


# Correlated COUNT subquery: competition lists need the participant total but
# never the participant rows themselves.  `len(self.participants)` would make
# the selectin loader hydrate every participant for every listed competition.
Competition.participant_count = column_property(
    select(func.count(CompetitionParticipant.id))
    .where(CompetitionParticipant.competition_id == Competition.id)
    .correlate_except(CompetitionParticipant)
    .scalar_subquery()
)
