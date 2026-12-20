"""Final scoring and deadline force-submit."""

from __future__ import annotations

from app.extensions import db
from app.models.competition import CompetitionParticipant
from app.models.practice import AnswerSession, SessionCheckpoint
from app.services import scoring
from app.errors import ApiError

from .checkpoints import (
    _checkpoint_hash,
    _checkpoint_stats,
    _clean_answer_inputs,
)
from .core import _clean_elapsed, _server_elapsed_ms

def _finalize_session_locked(
    session: AnswerSession,
    participant: CompetitionParticipant | None,
    submitted: dict[int, tuple[list[str], int | None]],
    duration_ms: int,
    now,
    *,
    auto_submitted: bool,
) -> None:
    """Score a validated answer set and mark the attempt finished.

    Shared by the ordinary client finish and the server-side deadline
    force-submit path so both apply exactly the same scoring rules.
    """
    # Judge the whole attempt in row order.  Unsubmitted rows are included as
    # blank placeholders so missing earlier cells count as wrong, while cells
    # after the final entered content are unfinished and excluded from accuracy.
    results: list[dict] = []
    for answer in sorted(session.questions, key=lambda row: row.seq):
        targets = list(answer.target_values or [])
        inputs, elapsed = submitted.get(answer.seq, ([""] * len(targets), None))
        results.append(scoring.evaluate(answer.seq, targets, inputs, elapsed))

    # Correctness is judged per cell, then aggregated into the whole-attempt
    # net correct-work score from the snapshotted rows and selected columns.
    # Wrong, blank, and unfinished cells contribute no productive work.
    total_cells = len(session.questions) * len(session.columns or [])
    summary = scoring.summarize(results, total_cells, duration_ms)
    thresholds_met = True
    effective_score = summary["raw_score"]
    if session.competition_id is not None:
        decision = scoring.apply_thresholds(
            summary,
            session.min_speed_cpm,
            session.min_accuracy,
            session.min_completion_rate,
        )
        thresholds_met = decision["thresholds_met"]
        effective_score = decision["score"]

    for key in (
        "total_cells",
        "counted_cells",
        "completed_cells",
        "correct_cells",
        "wrong_cells",
        "accuracy",
        "completion_rate",
        "speed_cpm",
        "total_chars",
        "weighted_speed_cpm",
        "speed_factor",
    ):
        setattr(session, key, summary[key])
    session.raw_score = summary["raw_score"]
    session.score = effective_score
    session.thresholds_met = thresholds_met
    session.duration_ms = duration_ms
    session.status = "finished"
    session.finished_at = now
    session.auto_submitted = auto_submitted

    if session.competition_id is not None and participant is not None:
        participant.status = "finished"
        participant.copy_scoring_from_session(session)
    db.session.commit()


def force_finish_session_locked(
    session: AnswerSession,
    participant: CompetitionParticipant | None,
    *,
    now,
    max_duration_ms: int | None = None,
) -> AnswerSession:
    """Finalize an in-progress attempt from its latest stored checkpoint.

    The caller must hold ``competition_guard``.  The draft row (partially typed
    next row, or an in-progress edit) is included as a submitted answer, and a
    terminal checkpoint extends the hash chain exactly like a client finish.
    """
    if session.status != "in_progress":
        return session
    snapshot = session.latest_snapshot or {}
    raw_entries = snapshot.get("entries") if isinstance(snapshot, dict) else None
    if not isinstance(raw_entries, list):
        raw_entries = []
    raw_draft = snapshot.get("draft") if isinstance(snapshot, dict) else None

    answers_by_seq = {answer.seq: answer for answer in session.questions}
    merged: dict[int, dict] = {}
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        seq = item.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq not in answers_by_seq:
            continue
        merged[seq] = item
    if isinstance(raw_draft, dict):
        seq = raw_draft.get("seq")
        if not isinstance(seq, bool) and isinstance(seq, int) and seq in answers_by_seq:
            # A live draft may be the partially typed next row or an edit of an
            # already committed row; it always supersedes the stored entry.
            merged[seq] = raw_draft

    duration_ms = 0 if session.timing_started_at is None else _server_elapsed_ms(session, now)
    if max_duration_ms is not None:
        duration_ms = min(duration_ms, max(0, max_duration_ms))

    submitted: dict[int, tuple[list[str], int | None]] = {}
    for seq in sorted(merged):
        answer = answers_by_seq[seq]
        targets = list(answer.target_values or [])
        entry = merged[seq]
        try:
            inputs = _clean_answer_inputs(entry.get("inputs"), targets, seq)
            elapsed = _clean_elapsed(entry.get("elapsed_ms"))
        except ApiError:
            # A malformed cached row must not block force-submitting the rest.
            continue
        if elapsed is not None:
            elapsed = min(elapsed, duration_ms)
        submitted[seq] = (inputs, elapsed)
        answer.input_values = inputs
        answer.elapsed_ms = elapsed

    terminal_entries = [
        {
            "seq": seq,
            "inputs": list(inputs),
            "elapsed_ms": elapsed,
        }
        for seq, (inputs, elapsed) in sorted(submitted.items())
    ]
    terminal_snapshot = {"entries": terminal_entries, "draft": None}
    terminal_seq = session.checkpoint_seq + 1
    terminal_hash = _checkpoint_hash(
        session, terminal_seq, session.checkpoint_hash, terminal_snapshot
    )
    char_count, row_count = _checkpoint_stats(session, terminal_snapshot)
    db.session.add(
        SessionCheckpoint(
            session_id=session.id,
            seq=terminal_seq,
            received_at=now,
            content_hash=terminal_hash,
            char_count=char_count,
            row_count=row_count,
        )
    )
    session.checkpoint_seq = terminal_seq
    session.checkpoint_hash = terminal_hash
    session.latest_snapshot = terminal_snapshot

    _finalize_session_locked(
        session,
        participant,
        submitted,
        duration_ms,
        now,
        auto_submitted=True,
    )
    return session
