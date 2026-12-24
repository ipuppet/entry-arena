"""Finishing and discarding practice attempts (including auto-submit paths)."""

from __future__ import annotations

from sqlalchemy import select

from app.errors import ApiError
from app.extensions import db
from app.models.competition import Competition
from app.models.practice import AnswerSession, SessionCheckpoint
from app.models.user import User
from app.utils import utcnow

from .checkpoints import (
    _checkpoint_hash,
    _checkpoint_stats,
    _clean_answer_inputs,
    _normalize_checkpoint_snapshot,
)
from .core import (
    practice_guard,
    _clean_elapsed,
    _refresh_session_or_404,
    _require_active_competition_participant,
    _server_elapsed_ms,
)
from .finalize import _finalize_session_locked

def finish_session(session: AnswerSession, user: User, data: dict) -> AnswerSession:
    # Competition state transitions are serialized by the competition lock
    # together with finish_competition()/start_attempt().  Ordinary practice
    # sessions use the practice lock so the single-finish invariant holds.
    # Never acquire competition lock while holding the practice lock.
    if session.competition_id is not None:
        from app.services import competition as competition_service

        with competition_service.competition_guard():
            _refresh_session_or_404(session)
            comp = db.session.get(Competition, session.competition_id)
            if comp is not None:
                competition_service.enforce_competition_deadline_locked(comp)
                _refresh_session_or_404(session)
            finished = _finish_session_locked(session, user, data)
            if comp is not None:
                competition_service.finish_if_all_done_locked(comp)
            return finished
    with practice_guard():
        _refresh_session_or_404(session)
        return _finish_session_locked(session, user, data)


def _finish_session_locked(
    session: AnswerSession, user: User, data: dict
) -> AnswerSession:
    if session.user_id != user.id:
        raise ApiError("FORBIDDEN", "只能提交自己的练习，管理员也不能代交", 403)
    # The finish endpoint is idempotent for the attempt's owner.  If the
    # original response was lost, a retry returns the already recorded result
    # without rescoring, mutating answers, or rejecting a legitimate offline
    # recovery.
    if session.status == "finished":
        return session
    if session.status != "in_progress":
        raise ApiError("SESSION_FINISHED", "该练习已结束，不能重复提交", 409)

    now = utcnow()
    participant = _require_active_competition_participant(session, allow_deadline=True)
    if session.timing_started_at is None:
        raise ApiError("TIMING_NOT_STARTED", "题目尚未确认显示，计时还未开始", 409)
    raw_answers = data.get("answers")
    if not isinstance(raw_answers, list):
        raise ApiError("VALIDATION_ERROR", "answers 必须是数组", 400)
    answers_by_seq = {answer.seq: answer for answer in session.questions}
    seen: set[int] = set()
    submitted: dict[int, tuple[list[str], int | None]] = {}
    for item in raw_answers:
        if not isinstance(item, dict):
            raise ApiError("VALIDATION_ERROR", "answers 的每一项必须是对象", 400)
        seq = item.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise ApiError("VALIDATION_ERROR", "seq 必须是整数", 400)
        if seq in seen:
            raise ApiError("DUPLICATE_SEQ", f"题目 seq={seq} 重复提交", 400)
        answer = answers_by_seq.get(seq)
        if answer is None:
            raise ApiError("INVALID_SEQ", f"题目 seq={seq} 不存在", 400)
        seen.add(seq)
        targets = list(answer.target_values or [])
        inputs = _clean_answer_inputs(item.get("inputs"), targets, seq)
        elapsed = _clean_elapsed(item.get("elapsed_ms"))
        submitted[seq] = (inputs, elapsed)

    raw_checkpoint = data.get("checkpoint")
    if not isinstance(raw_checkpoint, dict):
        raise ApiError("VALIDATION_ERROR", "checkpoint 必须是对象", 400)
    checkpoint_seq = raw_checkpoint.get("seq")
    if (
        isinstance(checkpoint_seq, bool)
        or not isinstance(checkpoint_seq, int)
        or checkpoint_seq < 1
    ):
        raise ApiError("VALIDATION_ERROR", "checkpoint.seq 必须是正整数", 400)
    checkpoint_prev = raw_checkpoint.get("prev_hash")
    if not isinstance(checkpoint_prev, str):
        raise ApiError("VALIDATION_ERROR", "checkpoint.prev_hash 必须是字符串", 400)
    if (
        checkpoint_seq != session.checkpoint_seq + 1
        or checkpoint_prev != session.checkpoint_hash
    ):
        raise ApiError(
            "CHECKPOINT_OUT_OF_ORDER",
            "提交前的分段确认已过期，请先重新同步进度",
            409,
        )
    snapshot = _normalize_checkpoint_snapshot(
        session, raw_checkpoint.get("snapshot")
    )
    if snapshot["draft"] is not None:
        raise ApiError("VALIDATION_ERROR", "最终确认不能包含未提交草稿", 400)
    entries_by_seq = {entry["seq"]: entry for entry in snapshot["entries"]}
    if set(entries_by_seq) != set(submitted):
        raise ApiError(
            "CHECKPOINT_MISMATCH", "最终确认的进度与 answers 不一致，请重新同步", 409
        )
    for seq, (inputs, _elapsed) in submitted.items():
        if entries_by_seq[seq]["inputs"] != inputs:
            raise ApiError(
                "CHECKPOINT_MISMATCH", "最终确认的内容与 answers 不一致，请重新同步", 409
            )

    deadline_ms = None
    if session.competition_id is not None:
        competition = db.session.get(Competition, session.competition_id)
        deadline = session.attempt_deadline_at if competition is not None else None
        if deadline is not None:
            deadline_ms = max(
                0,
                int((deadline - session.timing_started_at).total_seconds() * 1000),
            )

    def cap_duration(value: int) -> int:
        # A finish accepted during the deadline grace window is capped at the
        # scheduled countdown length, never at the late receive time.
        return min(value, deadline_ms) if deadline_ms is not None else value

    # The client sends a completed checkpoint immediately after its last
    # input, then a separate finish request. If that finish request is slowed
    # down or retried, charging the network/server delay to the user would
    # lower an already-earned speed. When the latest server-received
    # checkpoint already contains exactly the final answers (no draft), use
    # its server receipt time as the attempt end. This remains server
    # authoritative: a client can only pick an earlier time by having already
    # sent the exact final answers, which yields a longer (not faster) duration.
    duration_ms = _server_elapsed_ms(session, now)
    latest_snapshot = session.latest_snapshot
    if (
        session.checkpoint_seq > 0
        and isinstance(latest_snapshot, dict)
        and latest_snapshot.get("draft") is None
        and isinstance(latest_snapshot.get("entries"), list)
    ):
        latest_entries = latest_snapshot["entries"]
        matches_final = len(latest_entries) == len(submitted) and all(
            isinstance(entry, dict)
            and entry.get("seq") in submitted
            and entry.get("inputs") == submitted[entry["seq"]][0]
            for entry in latest_entries
        )
        if matches_final:
            completed_checkpoint = db.session.scalar(
                select(SessionCheckpoint).where(
                    SessionCheckpoint.session_id == session.id,
                    SessionCheckpoint.seq == session.checkpoint_seq,
                )
            )
            if completed_checkpoint is not None and completed_checkpoint.received_at < now:
                duration_ms = _server_elapsed_ms(
                    session, completed_checkpoint.received_at
                )
    duration_ms = cap_duration(duration_ms)

    # Per-question timing is informational and cannot exceed the
    # server-measured session duration.
    for seq, (inputs, elapsed) in list(submitted.items()):
        capped_elapsed = min(elapsed, duration_ms) if elapsed is not None else None
        submitted[seq] = (inputs, capped_elapsed)
        answer = answers_by_seq[seq]
        answer.input_values = inputs
        answer.elapsed_ms = capped_elapsed

    checkpoint_digest = _checkpoint_hash(
        session, checkpoint_seq, checkpoint_prev, snapshot
    )
    char_count, row_count = _checkpoint_stats(session, snapshot)
    db.session.add(
        SessionCheckpoint(
            session_id=session.id,
            seq=checkpoint_seq,
            received_at=now,
            content_hash=checkpoint_digest,
            char_count=char_count,
            row_count=row_count,
        )
    )
    session.checkpoint_seq = checkpoint_seq
    session.checkpoint_hash = checkpoint_digest
    session.latest_snapshot = snapshot

    _finalize_session_locked(
        session,
        participant,
        submitted,
        duration_ms,
        now,
        auto_submitted=False,
    )
    return session
