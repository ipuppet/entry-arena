"""Practice session and per-question answer models."""

from __future__ import annotations

import uuid as uuid_lib
from datetime import timedelta

from app.extensions import db
from app.services import scoring
from app.utils import to_iso, to_iso_ms, utcnow

class AnswerSession(db.Model):
    __tablename__ = "answer_sessions"
    __table_args__ = (
        db.Index("ix_answer_sessions_user_started", "user_id", "started_at"),
        # History / stats / quota queries all filter user_id + status and order
        # by started_at; the single-column index above only covers user_id.
        db.Index(
            "ix_answer_sessions_user_status_started",
            "user_id",
            "status",
            "started_at",
        ),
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
    # ungated net-correct-work score (0–100); `score` is 0 when a competition
    # threshold is missed.
    competition_id = db.Column(
        db.Integer,
        db.ForeignKey("competitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    min_speed_cpm = db.Column(db.Integer, nullable=True)
    min_accuracy = db.Column(db.Float, nullable=True)
    min_completion_rate = db.Column(db.Float, nullable=True)
    total_cells = db.Column(db.Integer, nullable=False, default=0)
    counted_cells = db.Column(db.Integer, nullable=False, default=0)
    completed_cells = db.Column(db.Integer, nullable=False, default=0)
    correct_cells = db.Column(db.Integer, nullable=False, default=0)
    wrong_cells = db.Column(db.Integer, nullable=False, default=0)
    score = db.Column(db.Float, nullable=False, default=0)
    raw_score = db.Column(db.Float, nullable=False, default=0)
    accuracy = db.Column(db.Float, nullable=False, default=0.0)
    completion_rate = db.Column(db.Float, nullable=False, default=0.0)
    speed_cpm = db.Column(db.Integer, nullable=False, default=0)
    total_chars = db.Column(db.Integer, nullable=False, default=0)
    weighted_speed_cpm = db.Column(db.Float, nullable=False, default=0.0)
    speed_factor = db.Column(db.Float, nullable=False, default=0.0)
    accuracy_factor = db.Column(db.Float, nullable=False, default=0.0)
    thresholds_met = db.Column(db.Boolean, nullable=False, default=True)
    duration_ms = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(16), nullable=False, default="in_progress")
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # Authoritative timing origin: set when the server receives the client's
    # `shown` acknowledgement, never when the session was created.  The end is
    # the server receive time of the accepted finish request.
    timing_started_at = db.Column(db.DateTime, nullable=True)
    checkpoint_seq = db.Column(db.Integer, nullable=False, default=0)
    checkpoint_hash = db.Column(db.String(64), nullable=False, default="")
    # Latest canonical checkpoint snapshot.  Retained server-side so a timed
    # competition can force-submit an unfinished attempt at its deadline even
    # when the participant's browser is gone or offline.
    latest_snapshot = db.Column(db.JSON, nullable=True)
    # True when the competition deadline finalized this attempt for the user.
    auto_submitted = db.Column(db.Boolean, nullable=False, default=False)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", backref=db.backref("answer_sessions", lazy="dynamic"))
    bank = db.relationship("QuestionBank")
    competition = db.relationship("Competition", back_populates="sessions")
    questions = db.relationship(
        "SessionQuestion",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SessionQuestion.seq",
        lazy="selectin",
    )
    checkpoints = db.relationship(
        "SessionCheckpoint",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def attempt_deadline_at(self):
        """Countdown deadline for this participant, starting when they see the task.

        The room clock does not consume a participant's allotted time.  Before
        ``shown`` records the authoritative start there is no deadline yet.
        """
        competition = self.competition
        if competition is None or self.timing_started_at is None:
            return None
        seconds = int(competition.countdown_seconds or 0)
        if seconds <= 0:
            return None
        return self.timing_started_at + timedelta(seconds=seconds)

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
        if self.status == "finished":
            server_elapsed_ms = self.duration_ms
        elif self.timing_started_at is not None:
            server_elapsed_ms = max(
                0, int((utcnow() - self.timing_started_at).total_seconds() * 1000)
            )
        else:
            server_elapsed_ms = None
        data = {
            "uuid": self.uuid,
            "bank_uuid": self.bank.uuid if self.bank else None,
            "bank_name": self.bank_name,
            "columns": [dict(column) for column in (self.columns or [])],
            # Scoring counts are answer cells (rows × selected columns).
            "total_cells": self.total_cells,
            "counted_cells": self.counted_cells,
            "completed_cells": self.completed_cells,
            "correct_cells": self.correct_cells,
            "wrong_cells": self.wrong_cells,
            "score": self.score,
            "raw_score": self.raw_score,
            "accuracy": self.accuracy,
            # Whole-attempt accuracy (not the in-scope threshold metric) for
            # explaining how much of the full task was completed correctly.
            "overall_accuracy": (
                round(self.correct_cells / self.total_cells, 4)
                if self.total_cells
                else 0.0
            ),
            "completion_rate": self.completion_rate,
            "speed_cpm": self.speed_cpm,
            "total_chars": self.total_chars,
            "weighted_speed_cpm": self.weighted_speed_cpm,
            "speed_factor": self.speed_factor,
            "speed_plausible": scoring.is_speed_plausible(
                self.weighted_speed_cpm, self.duration_ms
            ),
            "accuracy_factor": self.accuracy_factor,
            "thresholds_met": bool(self.thresholds_met),
            "min_speed_cpm": self.min_speed_cpm,
            "min_accuracy": self.min_accuracy,
            "min_completion_rate": self.min_completion_rate,
            "duration_ms": self.duration_ms,
            "show_error_hints": effective_hints,
            "allow_answer_revision": effective_revision,
            "timing_started_at": to_iso_ms(self.timing_started_at),
            "server_elapsed_ms": server_elapsed_ms,
            "checkpoint_seq": self.checkpoint_seq,
            "checkpoint_hash": self.checkpoint_hash,
            "auto_submitted": bool(self.auto_submitted),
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
                    "countdown_seconds": self.competition.countdown_seconds or 0,
                    # Nested under the session, this is the participant's own
                    # deadline rather than a room-wide cutoff.
                    "deadline_at": to_iso_ms(self.attempt_deadline_at),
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
            ordered_answers = list(self.questions)
            scoring_results: list[dict] = []
            for answer in ordered_answers:
                targets = list(answer.target_values or [])
                inputs = (
                    list(answer.input_values)
                    if answer.input_values is not None
                    else [""] * len(targets)
                )
                scoring_results.append(
                    scoring.evaluate(answer.seq, targets, inputs, answer.elapsed_ms)
                )
            by_seq = {
                result["seq"]: result
                for result in scoring.mark_fields_in_scope(scoring_results)
            }
            data["answers"] = [
                answer.to_dict(by_seq[answer.seq]) for answer in ordered_answers
            ]
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<AnswerSession {self.uuid} {self.status}>"


class SessionQuestion(db.Model):
    __tablename__ = "session_questions"
    __table_args__ = (
        db.UniqueConstraint("session_id", "seq", name="uq_session_questions_session_seq"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("answer_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_id = db.Column(
        db.Integer,
        db.ForeignKey("questions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    seq = db.Column(db.Integer, nullable=False)
    # Snapshot of the selected target values at session creation time.
    target_values = db.Column(db.JSON, nullable=False, default=list)
    # Snapshot of what the user entered (NULL = not answered / not attempted).
    input_values = db.Column(db.JSON, nullable=True)
    elapsed_ms = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    session = db.relationship("AnswerSession", back_populates="questions")

    def to_dict(self, scoring_result: dict) -> dict:
        targets = list(self.target_values or [])
        inputs = list(self.input_values) if self.input_values is not None else None
        return {
            "seq": self.seq,
            "target_values": targets,
            "input_values": inputs,
            "elapsed_ms": self.elapsed_ms,
            "answered": inputs is not None,
            "fields_correct": list(scoring_result.get("fields_correct") or []),
            "fields_in_scope": list(scoring_result.get("fields_in_scope") or []),
        }


class SessionCheckpoint(db.Model):
    """Receipt-anchored progress checkpoint for one timed attempt.

    Each checkpoint row stores only a hash of the canonical progress snapshot;
    the latest canonical snapshot (including the current draft) is kept
    separately on the session for the countdown force-submit.  Keeping the
    receive timeline lets reviewers distinguish gradual server-observed
    progress from an answer delivered in one instantaneous burst.
    """

    __tablename__ = "session_checkpoints"
    __table_args__ = (
        db.UniqueConstraint("session_id", "seq", name="uq_session_checkpoints_session_seq"),
        db.Index("ix_session_checkpoints_session_received", "session_id", "received_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("answer_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq = db.Column(db.Integer, nullable=False)
    received_at = db.Column(db.DateTime, nullable=False)
    content_hash = db.Column(db.String(64), nullable=False)
    char_count = db.Column(db.Integer, nullable=False, default=0)
    row_count = db.Column(db.Integer, nullable=False, default=0)

    session = db.relationship("AnswerSession", back_populates="checkpoints")

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "received_at": to_iso_ms(self.received_at),
            "content_hash": self.content_hash,
            "char_count": self.char_count,
            "row_count": self.row_count,
        }
