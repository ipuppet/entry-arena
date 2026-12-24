"""Checkpoint validation, hashing and idempotent acknowledgement."""

from __future__ import annotations

import hashlib
import hmac
import json

from sqlalchemy import select

from app.extensions import db
from app.models.practice import AnswerSession, SessionCheckpoint
from app.models.user import User
from app.services import scoring
from app.utils import to_iso_ms, utcnow
from app.errors import ApiError

from .core import (
    practice_guard,
    _clean_elapsed,
    _clean_input,
    _refresh_session_or_404,
    _require_active_competition_participant,
    _server_elapsed_ms,
)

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


def save_checkpoint(session: AnswerSession, user: User, data: dict) -> dict:
    """Append one server-received progress checkpoint and return its ack.

    Retrying the exact same ``seq`` + ``prev_hash`` + snapshot is idempotent:
    if the original response was lost, the server returns the already stored
    receipt instead of appending a duplicate or rejecting the retry.
    """
    if session.competition_id is not None:
        from app.services import competition

        with competition.competition_guard():
            _refresh_session_or_404(session)
            return _save_checkpoint_locked(session, user, data)
    with practice_guard():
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
