"""Countdown enforcement: per-attempt deadlines, grace and auto-finish."""

from __future__ import annotations

from datetime import timedelta

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.services import practice
from app.utils import utcnow

from .core import _deadline_grace_seconds, competition_guard

def _force_finish_due_attempts_locked(comp: Competition, now) -> bool:
    """Finalize attempts whose own countdown plus grace has elapsed.

    Unlike a manual host finish (which abandons unfinished attempts), a
    participant's countdown ends only their own attempt: whatever they had
    confirmed is scored.  Other participants, including people who have not
    started answering yet, keep their own untouched time budget.
    """
    participants = db.session.scalars(
        select(CompetitionParticipant)
        .where(CompetitionParticipant.competition_id == comp.id)
        .options(selectinload(CompetitionParticipant.session))
    ).all()
    changed = False
    grace = timedelta(seconds=_deadline_grace_seconds())
    for participant in participants:
        if participant.status != "in_progress":
            continue
        session = participant.session
        if session is None:
            continue
        deadline = session.attempt_deadline_at
        if deadline is None or now < deadline + grace:
            continue
        max_duration_ms = max(
            0,
            int((deadline - session.timing_started_at).total_seconds() * 1000),
        )
        practice.force_finish_session_locked(
            session,
            participant,
            now=now,
            max_duration_ms=max_duration_ms,
        )
        changed = True
    return changed


def finish_if_all_done_locked(comp: Competition, now=None) -> bool:
    """Close a running competition once every participant has submitted.

    This applies to both timed and untimed rooms.  A participant who joined
    but never began has not submitted and keeps the room open, so they can
    still start; the host can always finish the room manually and abandon
    those no-shows.  Untimed rooms have no deadline ticker, so the last
    participant's normal finish request is what closes them.
    """
    if comp is None or comp.status != "running":
        return False
    remaining = db.session.scalar(
        select(func.count())
        .select_from(CompetitionParticipant)
        .where(
            CompetitionParticipant.competition_id == comp.id,
            CompetitionParticipant.status.in_(("joined", "in_progress")),
        )
    )
    if remaining:
        return False
    now = now or utcnow()
    comp.status = "finished"
    comp.finished_at = now
    comp.updated_at = now
    db.session.commit()
    return True


def enforce_competition_deadline_locked(comp: Competition, now=None) -> bool:
    """Enforce every participant's own countdown for one running competition.

    Returns True when an attempt was finalized or the room was closed, which
    tells callers to broadcast a fresh snapshot.
    """
    if comp is None or comp.status != "running" or not comp.countdown_seconds:
        return False
    now = now or utcnow()
    attempt_finished = _force_finish_due_attempts_locked(comp, now)
    room_finished = finish_if_all_done_locked(comp, now)
    return attempt_finished or room_finished


def enforce_due_competitions(now=None) -> list[str]:
    """Finalize each timed attempt whose own deadline plus grace has passed.

    Safe to call from the background scheduler and from request paths; the
    competition lock plus a status re-check makes concurrent ticks harmless.
    Returns the UUIDs of competitions with a changed snapshot (an attempt or
    the room was finalized) so the caller can publish them over WebSocket.
    """
    now = now or utcnow()
    changed: list[str] = []
    with competition_guard():
        rows = db.session.scalars(
            select(Competition).where(
                Competition.status == "running",
                Competition.countdown_seconds > 0,
            )
        ).all()
        for comp in rows:
            try:
                if enforce_competition_deadline_locked(comp, now):
                    changed.append(comp.uuid)
            except Exception:  # pragma: no cover - keep the ticker alive
                db.session.rollback()
                current_app.logger.exception(
                    "Failed to enforce competition deadline for %s", comp.uuid
                )
    return changed
