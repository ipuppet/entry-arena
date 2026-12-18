"""Practice session creation, server-side scoring, history and stats."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import threading
from datetime import timedelta
from functools import wraps

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm.exc import ObjectDeletedError

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import SessionQuestion, SessionCheckpoint, AnswerSession
from app.models.user import User
from app.services import bank_service, scoring
from app.utils import ApiError, paginated, resolve_columns, to_iso_ms, utcnow

MAX_DURATION_MS = 24 * 60 * 60 * 1000  # 24 hours

# Serializes ordinary practice create/finish/cancel so quota checks and the
# single-finish invariant cannot race between worker threads.  Competition
# attempts are additionally serialized by competition_service.competition_guard;
# when both locks are needed the order is always competition -> practice.
_PRACTICE_LOCK = threading.RLock()


def _practice_serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _PRACTICE_LOCK:
            return func(*args, **kwargs)

    return wrapper


def _refresh_session_or_404(session: AnswerSession) -> None:
    try:
        db.session.refresh(session)
    except (InvalidRequestError, ObjectDeletedError):
        raise ApiError("SESSION_NOT_FOUND", "练习记录不存在", 404)


def _clean_input(value) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "input 必须是字符串", 400)
    return value


def _clean_elapsed(value, field: str = "elapsed_ms") -> int | None:
    if value is None:
        return None
    # performance.now() produces fractional milliseconds in the browser. Accept
    # any finite number and normalize to the integer millisecond API field so a
    # client rounding difference (or an older cached payload) cannot block the
    # whole checkpoint chain.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", f"{field} 必须是整数", 400)
    if not math.isfinite(value) or value < 0 or value > MAX_DURATION_MS:
        raise ApiError("VALIDATION_ERROR", f"{field} 超出范围", 400)
    return int(round(value))


def _question_targets(question, bank_columns, selected_keys) -> list[str]:
    values = question.values
    if not isinstance(values, list) or len(values) != len(bank_columns):
        raise ApiError("BANK_NOT_AVAILABLE", "题库数据不完整，请联系管理员", 409)
    index_by_key = {column["key"]: index for index, column in enumerate(bank_columns)}
    try:
        return [values[index_by_key[key]] for key in selected_keys]
    except (KeyError, IndexError):
        raise ApiError("BANK_NOT_AVAILABLE", "题库列配置已变化，请重新选择题目列", 409)


def _server_elapsed_ms(session: AnswerSession, now=None) -> int:
    """Authoritative elapsed time from server-observed start to ``now``.

    Before the ``shown`` receipt the value is 0 for internal arithmetic; API
    serialization returns ``None`` until timing has actually begun.
    """
    if session.timing_started_at is None:
        return 0
    now = now or utcnow()
    return max(0, int((now - session.timing_started_at).total_seconds() * 1000))


def _require_active_competition_participant(
    session: AnswerSession, *, allow_deadline: bool = False
) -> CompetitionParticipant | None:
    """Validate that a linked competition attempt may still make progress."""
    if session.competition_id is None:
        return None
    competition = db.session.get(Competition, session.competition_id)
    if competition is None or competition.status != "running":
        raise ApiError("COMPETITION_FINISHED", "比赛已结束，本次答题不能再提交", 409)
    if not allow_deadline:
        deadline = session.attempt_deadline_at
        if deadline is not None and utcnow() > deadline:
            raise ApiError("COMPETITION_FINISHED", "比赛倒计时已结束，本次答题不能再提交", 409)
    participant = db.session.scalar(
        select(CompetitionParticipant).where(
            CompetitionParticipant.session_id == session.id
        )
    )
    if participant is None or participant.status != "in_progress":
        raise ApiError("SESSION_NOT_ACTIVE", "本次比赛答题已失效，不能提交", 409)
    return participant


def _normalize_checkpoint_snapshot(session: AnswerSession, raw) -> dict:
    """Validate and canonicalize a client progress snapshot.

    The full typed draft is not persisted by checkpoints.  A canonical form is
    needed so identical retries hash identically while JSON key ordering or
    entry ordering from the client cannot make an idempotent retry look new.
    """
    if not isinstance(raw, dict):
        raise ApiError("VALIDATION_ERROR", "checkpoint.snapshot 必须是对象", 400)
    raw_entries = raw.get("entries")
    if not isinstance(raw_entries, list):
        raise ApiError("VALIDATION_ERROR", "checkpoint.snapshot.entries 必须是数组", 400)
    answers_by_seq = {answer.seq: answer for answer in session.questions}
    normalized_entries: list[dict] = []
    seen: set[int] = set()
    for item in raw_entries:
        if not isinstance(item, dict):
            raise ApiError("VALIDATION_ERROR", "entries 的每一项必须是对象", 400)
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
        normalized_entries.append(
            {"seq": seq, "inputs": inputs, "elapsed_ms": elapsed}
        )
    normalized_entries.sort(key=lambda entry: entry["seq"])

    raw_draft = raw.get("draft")
    normalized_draft = None
    if raw_draft is not None:
        if not isinstance(raw_draft, dict):
            raise ApiError("VALIDATION_ERROR", "checkpoint.snapshot.draft 必须是对象或 null", 400)
        seq = raw_draft.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise ApiError("VALIDATION_ERROR", "draft.seq 必须是整数", 400)
        answer = answers_by_seq.get(seq)
        if answer is None:
            raise ApiError("INVALID_SEQ", f"题目 seq={seq} 不存在", 400)
        targets = list(answer.target_values or [])
        inputs = _clean_answer_inputs(raw_draft.get("inputs"), targets, seq)
        normalized_draft = {"seq": seq, "inputs": inputs}
    return {"entries": normalized_entries, "draft": normalized_draft}


def _checkpoint_stats(session: AnswerSession, snapshot: dict) -> tuple[int, int]:
    """Return target-capped non-whitespace chars and committed row count."""
    answers_by_seq = {answer.seq: answer for answer in session.questions}
    chars = 0
    committed_rows = snapshot["entries"]
    rows = list(committed_rows)
    if snapshot["draft"] is not None:
        rows.append(snapshot["draft"])
    for row in rows:
        targets = list(answers_by_seq[row["seq"]].target_values or [])
        for value, target in zip(row["inputs"], targets):
            typed = scoring.count_chars(value)
            expected = scoring.count_chars(target)
            chars += min(typed, expected)
    return chars, len(committed_rows)


def _checkpoint_hash(
    session: AnswerSession, seq: int, prev_hash: str, snapshot: dict
) -> str:
    canonical = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    # Domain-separate per session and sequence so a digest from another attempt
    # can never be replayed as this attempt's chain head.
    material = f"{session.uuid}:{seq}:{prev_hash}\n{canonical}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@_practice_serialized
def create_session(
    user: User,
    bank_uuid: str,
    preview: bool = False,
    competition=None,
    column_keys=None,
    commit: bool = True,
) -> dict:
    """Start a practice session (or return a non-scored preview).

    The owner can practice their own bank in any review state (including
    draft/pending/rejected) and regardless of visibility (banks default to
    private).  Other users can only practice approved public banks.  The owner
    may also preview their unapproved bank without creating a scored session.
    ``column_keys`` selects the columns to practise; omitted means all.  When
    ``competition`` is supplied the session snapshots its thresholds and is
    linked to that competition.
    """
    bank = bank_service.find_bank_by_uuid(bank_uuid) if isinstance(bank_uuid, str) else None
    if bank is None or not bank_service.can_view(bank, user):
        raise ApiError("BANK_NOT_FOUND", "题库不存在", 404)

    bank_columns = [dict(column) for column in (bank.columns or [])]
    selected_columns = resolve_columns(bank_columns, column_keys)
    selected_keys = [column["key"] for column in selected_columns]
    questions = sorted(bank.questions, key=lambda q: q.seq)
    question_rows = [
        {
            "seq": question.seq,
            "values": _question_targets(question, bank_columns, selected_keys),
        }
        for question in questions
    ]

    if preview:
        # Public approved banks are visible to everyone and may be previewed
        # without creating a scored session; owners/admins may preview any.
        return {
            "preview": True,
            "bank": bank.to_dict(include_owner=True),
            "columns": selected_columns,
            "questions": question_rows,
        }

    if bank.status != "approved" and bank.owner_id != user.id:
        raise ApiError(
            "BANK_NOT_APPROVED", "题库尚未通过审核，仅创建者可以练习", 409
        )
    if bank.visibility != "public" and bank.owner_id != user.id:
        raise ApiError("BANK_NOT_APPROVED", "题库未公开，不能开始练习", 409)
    if not questions:
        raise ApiError("EMPTY_BANK", "题库没有题目", 409)

    now = utcnow()
    if competition is not None and competition.status != "running":
        raise ApiError("COMPETITION_NOT_RUNNING", "比赛当前不在进行中", 409)

    # Quota checks happen before any row is inserted.  Stale ordinary practice
    # sessions are auto-abandoned so users cannot permanently fill their quota.
    config = current_app.config
    stale_hours = config.get("STALE_SESSION_HOURS", 24)
    if stale_hours and stale_hours > 0:
        db.session.execute(
            AnswerSession.__table__.update()
            .where(
                AnswerSession.user_id == user.id,
                AnswerSession.status == "in_progress",
                AnswerSession.competition_id.is_(None),
                AnswerSession.started_at < now - timedelta(hours=stale_hours),
            )
            .values(status="abandoned", finished_at=now)
        )
    active = db.session.scalar(
        select(func.count(AnswerSession.id)).where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "in_progress",
        )
    ) or 0
    max_active = config.get("MAX_ACTIVE_SESSIONS", 10)
    if active >= max_active:
        raise ApiError(
            "QUOTA_EXCEEDED",
            f"未完成的练习过多（最多 {max_active} 个），请先结束已有练习",
            429,
        )
    total_sessions = db.session.scalar(
        select(func.count(AnswerSession.id)).where(AnswerSession.user_id == user.id)
    ) or 0
    max_total = config.get("MAX_SESSIONS_PER_USER", 5000)
    if total_sessions >= max_total:
        raise ApiError(
            "QUOTA_EXCEEDED", f"练习记录数量已达上限（{max_total} 条）", 429
        )

    session = AnswerSession(
        user_id=user.id,
        bank_id=bank.id,
        bank_name=bank.name,
        columns=selected_columns,
        competition_id=competition.id if competition is not None else None,
        min_speed_cpm=competition.min_speed_cpm if competition is not None else None,
        min_accuracy=competition.min_accuracy if competition is not None else None,
        min_completion_rate=(
            competition.min_completion_rate if competition is not None else None
        ),
        # Cell-based scoring: total_cells is questions × selected columns.
        total_cells=len(questions) * len(selected_columns),
        status="in_progress",
        started_at=now,
        created_at=now,
    )
    db.session.add(session)
    db.session.flush()
    # Snapshot every selected target now so later bank edits/deletes cannot
    # change the outcome of an in-flight session.
    for question, row in zip(questions, question_rows):
        session.questions.append(
            SessionQuestion(
                question_id=question.id,
                seq=question.seq,
                target_values=row["values"],
                input_values=None,
                created_at=now,
            )
        )
    if commit:
        db.session.commit()
    else:
        db.session.flush()

    return {
        "preview": False,
        "session": session.to_dict(),
        "columns": selected_columns,
        "questions": question_rows,
    }


def _clean_answer_inputs(raw, targets: list[str], seq: int) -> list[str]:
    expected = len(targets)
    if not isinstance(raw, list):
        raise ApiError("VALIDATION_ERROR", f"第 {seq} 题的 inputs 必须是数组", 400)
    if len(raw) != expected:
        raise ApiError(
            "VALIDATION_ERROR", f"第 {seq} 题需要 {expected} 个输入值，实际提供了 {len(raw)} 个", 400
        )
    cleaned: list[str] = []
    # Accept any text; an overlong or otherwise wrong cell is simply marked
    # incorrect.  Speed calculation caps each cell at the target length.
    # Values are only ever bound through SQLAlchemy, never interpolated into
    # SQL, so arbitrary user text is stored safely.
    for value in raw:
        cleaned.append(_clean_input(value))
    return cleaned


def mark_session_shown(session: AnswerSession, user: User) -> AnswerSession:
    """Record the server receipt of the client's "questions are on screen" ack.

    The first accepted receipt sets the authoritative timing origin.  Repeated
    calls (page refresh, retried request after a lost response) are idempotent
    and never reset the clock.
    """
    if session.competition_id is not None:
        from app.services import competition_service

        with competition_service.competition_guard():
            _refresh_session_or_404(session)
            return _mark_session_shown_locked(session, user)
    with _PRACTICE_LOCK:
        _refresh_session_or_404(session)
        return _mark_session_shown_locked(session, user)


def _mark_session_shown_locked(session: AnswerSession, user: User) -> AnswerSession:
    if session.user_id != user.id:
        raise ApiError("FORBIDDEN", "只能操作自己的练习", 403)
    if session.status != "in_progress":
        raise ApiError("SESSION_FINISHED", "该练习已结束，不能开始计时", 409)
    _require_active_competition_participant(session)
    if session.timing_started_at is None:
        session.timing_started_at = utcnow()
        db.session.commit()
    return session


def save_checkpoint(session: AnswerSession, user: User, data: dict) -> dict:
    """Append one server-received progress checkpoint and return its ack.

    Retrying the exact same ``seq`` + ``prev_hash`` + snapshot is idempotent:
    if the original response was lost, the server returns the already stored
    receipt instead of appending a duplicate or rejecting the retry.
    """
    if session.competition_id is not None:
        from app.services import competition_service

        with competition_service.competition_guard():
            _refresh_session_or_404(session)
            return _save_checkpoint_locked(session, user, data)
    with _PRACTICE_LOCK:
        _refresh_session_or_404(session)
        return _save_checkpoint_locked(session, user, data)


def _save_checkpoint_locked(
    session: AnswerSession, user: User, data: dict
) -> dict:
    if session.user_id != user.id:
        raise ApiError("FORBIDDEN", "只能操作自己的练习", 403)
    if session.status == "finished":
        raise ApiError("SESSION_FINISHED", "该练习已结束，不能继续保存进度", 409)
    if session.status != "in_progress":
        raise ApiError("SESSION_FINISHED", "该练习已失效，不能继续保存进度", 409)
    _require_active_competition_participant(session)
    if session.timing_started_at is None:
        raise ApiError("TIMING_NOT_STARTED", "题目尚未确认显示，计时还未开始", 409)

    seq = data.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise ApiError("VALIDATION_ERROR", "checkpoint.seq 必须是正整数", 400)
    prev_hash = data.get("prev_hash")
    if not isinstance(prev_hash, str):
        raise ApiError("VALIDATION_ERROR", "checkpoint.prev_hash 必须是字符串", 400)
    snapshot = _normalize_checkpoint_snapshot(session, data.get("snapshot"))
    digest = _checkpoint_hash(session, seq, prev_hash, snapshot)

    # Idempotent retry of the checkpoint currently at the head.  The digest
    # binds seq, prev_hash and snapshot, so a different payload conflicts.
    if seq == session.checkpoint_seq:
        existing = db.session.scalar(
            select(SessionCheckpoint).where(
                SessionCheckpoint.session_id == session.id,
                SessionCheckpoint.seq == seq,
            )
        )
        if existing is not None and hmac.compare_digest(existing.content_hash, digest):
            return _checkpoint_response(session, existing)
        raise ApiError(
            "CHECKPOINT_CONFLICT",
            "该分段确认序号已存在且内容不一致，请重新同步进度",
            409,
        )
    if seq != session.checkpoint_seq + 1 or prev_hash != session.checkpoint_hash:
        raise ApiError(
            "CHECKPOINT_OUT_OF_ORDER",
            "分段确认序号或前置确认不一致，请重新同步进度",
            409,
        )

    now = utcnow()
    char_count, row_count = _checkpoint_stats(session, snapshot)
    checkpoint = SessionCheckpoint(
        session_id=session.id,
        seq=seq,
        received_at=now,
        content_hash=digest,
        char_count=char_count,
        row_count=row_count,
    )
    db.session.add(checkpoint)
    session.checkpoint_seq = seq
    session.checkpoint_hash = digest
    # Keep the latest canonical progress payload so the competition deadline
    # worker can force-submit even after the browser has gone away.
    session.latest_snapshot = snapshot
    db.session.commit()
    return _checkpoint_response(session, checkpoint, now)


def _checkpoint_response(
    session: AnswerSession,
    checkpoint: SessionCheckpoint,
    now=None,
) -> dict:
    return {
        "ack": {
            "seq": checkpoint.seq,
            "hash": checkpoint.content_hash,
            "received_at": to_iso_ms(checkpoint.received_at),
            "char_count": checkpoint.char_count,
            "row_count": checkpoint.row_count,
            "server_elapsed_ms": _server_elapsed_ms(session, now),
        }
    }


def finish_session(session: AnswerSession, user: User, data: dict) -> AnswerSession:
    # Competition state transitions are serialized by the competition lock
    # together with finish_competition()/start_attempt().  Ordinary practice
    # sessions use the practice lock so the single-finish invariant holds.
    # Never acquire competition lock while holding the practice lock.
    if session.competition_id is not None:
        from app.services import competition_service

        with competition_service.competition_guard():
            _refresh_session_or_404(session)
            competition = db.session.get(Competition, session.competition_id)
            if competition is not None:
                competition_service.enforce_competition_deadline_locked(competition)
                _refresh_session_or_404(session)
            finished = _finish_session_locked(session, user, data)
            if competition is not None:
                competition_service.finish_if_all_done_locked(competition)
            return finished
    with _PRACTICE_LOCK:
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
    # Wrong, blank, and unfinished cells contribute no productive work, so
    # both practice and competition naturally reward accuracy and completion
    # without multiplying separate ratio factors.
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
        "accuracy_factor",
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


# ---------------------------------------------------------------------------
# History / detail / stats
# ---------------------------------------------------------------------------

def list_sessions(user: User, page: int, page_size: int, status: str | None = None) -> dict:
    stmt = select(AnswerSession).where(AnswerSession.user_id == user.id)
    if status:
        if status not in ("in_progress", "finished", "abandoned"):
            raise ApiError("VALIDATION_ERROR", "status 参数不合法", 400)
        stmt = stmt.where(AnswerSession.status == status)
    stmt = stmt.order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = [session.to_dict() for session in rows]
    return paginated(items, page, page_size, total)


def require_session(uuid: str, user: User) -> AnswerSession:
    session = db.session.scalar(select(AnswerSession).where(AnswerSession.uuid == uuid))
    if session is None or (session.user_id != user.id and not user.is_admin):
        # Hide other users' sessions behind 404 to avoid leaking ids.
        raise ApiError("SESSION_NOT_FOUND", "练习记录不存在", 404)
    return session


def discard_session(session: AnswerSession, user: User) -> None:
    """Discard an unfinished ordinary practice session completely.

    Cancelled practice leaves no history record and releases the active-session
    quota.  Competition attempts are single-use and cannot be cancelled.
    """
    with _PRACTICE_LOCK:
        _refresh_session_or_404(session)
        if session.user_id != user.id:
            raise ApiError("FORBIDDEN", "只能取消自己的练习", 403)
        if session.competition_id is not None:
            raise ApiError("COMPETITION_SESSION", "比赛答题不能取消，请结束答题并提交", 409)
        if session.status != "in_progress":
            raise ApiError("SESSION_FINISHED", "已完成的练习不能取消", 409)
        db.session.delete(session)
        db.session.commit()


def practice_stats_for(user: User, recent: int = 5) -> dict:
    total_questions = db.session.scalar(
        select(func.count(SessionQuestion.id))
        .join(AnswerSession, SessionQuestion.session_id == AnswerSession.id)
        .where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "finished",
        )
    ) or 0
    totals = db.session.execute(
        select(
            func.count(AnswerSession.id),
            func.coalesce(func.sum(AnswerSession.correct_cells), 0),
            func.coalesce(func.avg(AnswerSession.score), 0.0),
            func.coalesce(func.avg(AnswerSession.accuracy), 0.0),
            func.coalesce(func.max(AnswerSession.score), 0),
            func.coalesce(func.avg(AnswerSession.speed_cpm), 0.0),
        ).where(
            AnswerSession.user_id == user.id, AnswerSession.status == "finished"
        )
    ).one()
    session_count = int(totals[0] or 0)
    # In-progress attempts always appear in the home recent list so users can
    # re-enter after leaving the practice page.  Completed sessions fill the
    # remaining slots; abandoned and cancelled sessions are not shown here.
    active_rows = db.session.scalars(
        select(AnswerSession)
        .where(
            AnswerSession.user_id == user.id,
            AnswerSession.status == "in_progress",
        )
        .order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
        .limit(recent)
    ).all()
    remaining = max(0, recent - len(active_rows))
    finished_rows = []
    if remaining:
        finished_rows = db.session.scalars(
            select(AnswerSession)
            .where(
                AnswerSession.user_id == user.id,
                AnswerSession.status == "finished",
            )
            .order_by(AnswerSession.started_at.desc(), AnswerSession.id.desc())
            .limit(remaining)
        ).all()
    recent_rows = list(active_rows) + list(finished_rows)
    return {
        "session_count": session_count,
        "total_questions": int(total_questions or 0),
        "total_correct": int(totals[1] or 0),
        "avg_score": round(float(totals[2] or 0.0), 2),
        "avg_accuracy": round(float(totals[3] or 0.0), 4),
        "best_score": round(float(totals[4] or 0.0), 1),
        "avg_speed_cpm": round(float(totals[5] or 0.0), 1),
        "recent": [session.to_dict() for session in recent_rows],
    }
