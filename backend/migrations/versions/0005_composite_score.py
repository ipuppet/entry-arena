"""Composite speed × accuracy score fields and history recompute.

Revision ID: 0005_composite_score
Revises: 0004_profile_and_private_defaults

Stores the weighted speed and the two score factors so results and history can
explain the composite score ``100 × speed_factor × accuracy_factor``.

Existing finished attempts and finished competition participants are
recomputed in place from the stored answer snapshots and the server-measured
duration, so old history and leaderboards move to the composite scale without
manual steps.  Attempts still in progress get their composite score when they
are submitted.  Recompute helpers below are a frozen copy of
``app/services/scoring.py`` (variant A) so later scoring changes cannot alter
what this migration produces.
"""
from __future__ import annotations

import json
import math
import unicodedata

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0005_composite_score'
down_revision = '0004_profile_and_private_defaults'
branch_labels = None
depends_on = None

_NEW_SESSION_COLUMNS = (
    'weighted_speed_cpm',
    'speed_factor',
    'accuracy_factor',
)
_NEW_PARTICIPANT_COLUMNS = (
    'weighted_speed_cpm',
    'speed_factor',
    'accuracy_factor',
)

# ---- Frozen copy of app/services/scoring.py (variant A) --------------------
_SPEED_SCALE_UNITS = 800.0
_MAX_SCORE = 100.0
_ACCURACY_ANCHORS = (
    (0.00, 0.00),
    (0.50, 0.00),
    (0.60, 0.06),
    (0.70, 0.22),
    (0.80, 0.45),
    (0.90, 0.70),
    (0.95, 0.85),
    (0.98, 0.95),
    (1.00, 1.00),
)


def _count_chars(value) -> int:
    return len("".join(str(value or "").split()))


def _weight_units(value) -> int:
    total = 0
    for char in str(value or ""):
        if char.isspace():
            continue
        category = unicodedata.category(char)
        if category == "Nd":
            total += 6
        elif category == "Ll":
            total += 7
        elif category == "Lu":
            total += 9
        elif category.startswith("L"):
            total += 14
        elif category.startswith("P"):
            total += 6
        elif category.startswith("S"):
            total += 9
        else:
            total += 7
    return total


def _accuracy_factor(accuracy) -> float:
    a = max(0.0, min(1.0, float(accuracy or 0.0)))
    anchors = _ACCURACY_ANCHORS
    if a <= anchors[0][0]:
        return anchors[0][1]
    for (a0, f0), (a1, f1) in zip(anchors, anchors[1:]):
        if a <= a1:
            if a1 <= a0:
                return f1
            return f0 + (f1 - f0) * (a - a0) / (a1 - a0)
    return anchors[-1][1]


def _recompute(rows, duration_ms: int) -> dict:
    """Mirror ``scoring.evaluate`` + ``scoring.summarize`` for stored rows.

    ``rows`` is an iterable of ``(seq, targets, inputs)`` with already decoded
    string lists; rows without stored inputs are passed as blank strings.
    """
    ordered = sorted(rows, key=lambda item: item[0])
    last_row = -1
    last_field = -1
    for row_index, (_seq, _targets, inputs) in enumerate(ordered):
        for field_index, value in enumerate(inputs):
            if str(value or "").strip():
                last_row = row_index
                last_field = field_index

    correct = 0
    answered = 0
    total_chars = 0
    weighted_units = 0
    for row_index, (_seq, targets, inputs) in enumerate(ordered):
        fields_correct = [
            index < len(inputs) and inputs[index] == target
            for index, target in enumerate(targets)
        ]
        width = max(len(fields_correct), len(inputs))
        if row_index < last_row:
            scored = [True] * width
        elif row_index == last_row:
            scored = [index <= last_field for index in range(width)]
        else:
            scored = [False] * width
        answered += sum(1 for flag in scored if flag)
        correct += sum(
            1
            for index, ok in enumerate(fields_correct)
            if index < len(scored) and scored[index] and ok
        )
        for value, target in zip(inputs, targets):
            total_chars += min(_count_chars(value), _count_chars(target))
            weighted_units += min(_weight_units(value), _weight_units(target))

    accuracy = round(correct / answered, 4) if answered else 0.0
    if duration_ms > 0:
        speed_cpm = int(round(total_chars * 60000 / duration_ms))
        weighted_speed_cpm = round(weighted_units * 60000 / duration_ms, 1)
    else:
        speed_cpm = 0
        weighted_speed_cpm = 0.0
    speed_f = round(
        1.0 - math.exp(-max(0.0, float(weighted_speed_cpm)) / _SPEED_SCALE_UNITS),
        4,
    )
    accuracy_f = round(_accuracy_factor(accuracy), 4)
    raw_score = round(_MAX_SCORE * speed_f * accuracy_f, 1)
    return {
        "answered_count": answered,
        "correct_count": correct,
        "wrong_count": answered - correct,
        "accuracy": accuracy,
        "speed_cpm": speed_cpm,
        "total_chars": total_chars,
        "weighted_speed_cpm": weighted_speed_cpm,
        "speed_factor": speed_f,
        "accuracy_factor": accuracy_f,
        "raw_score": raw_score,
    }


def _decode_list(value) -> list:
    """Decode a JSON list column read through a driver-level connection."""
    if value is None:
        return []
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return list(value)


def _backfill_finished_sessions(bind) -> None:
    sessions = bind.execute(
        sa.text(
            "SELECT id, duration_ms, competition_id, min_speed_cpm, min_accuracy "
            "FROM practice_sessions WHERE status = 'finished'"
        )
    ).fetchall()
    for session_id, duration_ms, competition_id, min_speed, min_accuracy in sessions:
        answer_rows = bind.execute(
            sa.text(
                "SELECT seq, target_values, input_values FROM practice_answers "
                "WHERE session_id = :sid ORDER BY seq"
            ),
            {"sid": session_id},
        ).fetchall()
        rows = []
        for seq, targets_raw, inputs_raw in answer_rows:
            targets = [str(value or "") for value in _decode_list(targets_raw)]
            if inputs_raw is None:
                inputs = [""] * len(targets)
            else:
                inputs = [str(value or "") for value in _decode_list(inputs_raw)]
            rows.append((seq, targets, inputs))
        summary = _recompute(rows, int(duration_ms or 0))

        threshold_met = True
        score = summary["raw_score"]
        if competition_id is not None:
            speed = int(summary["speed_cpm"] or 0)
            accuracy = float(summary["accuracy"] or 0.0)
            threshold_met = (
                speed >= int(min_speed or 0)
                and accuracy >= float(min_accuracy or 0.0)
            )
            score = summary["raw_score"] if threshold_met else 0.0

        params = dict(summary)
        params.update(
            session_id=session_id,
            score=score,
            threshold_met=threshold_met,
        )
        bind.execute(
            sa.text(
                "UPDATE practice_sessions SET "
                "answered_count = :answered_count, correct_count = :correct_count, "
                "wrong_count = :wrong_count, accuracy = :accuracy, "
                "speed_cpm = :speed_cpm, total_chars = :total_chars, "
                "weighted_speed_cpm = :weighted_speed_cpm, "
                "speed_factor = :speed_factor, accuracy_factor = :accuracy_factor, "
                "raw_score = :raw_score, score = :score, "
                "threshold_met = :threshold_met WHERE id = :session_id"
            ),
            params,
        )


def _sync_finished_participants(bind) -> None:
    """Copy the recomputed session summary onto linked finished participants.

    Finished participants whose session row was deleted (``session_id IS
    NULL``) have nothing to recompute from and keep their legacy values.
    """
    bind.execute(
        sa.text(
            "UPDATE competition_participants SET "
            "score = (SELECT s.score FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "raw_score = (SELECT s.raw_score FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "accuracy = (SELECT s.accuracy FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "speed_cpm = (SELECT s.speed_cpm FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "weighted_speed_cpm = (SELECT s.weighted_speed_cpm FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "speed_factor = (SELECT s.speed_factor FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "accuracy_factor = (SELECT s.accuracy_factor FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "duration_ms = (SELECT s.duration_ms FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "answered_count = (SELECT s.answered_count FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "correct_count = (SELECT s.correct_count FROM practice_sessions s WHERE s.id = competition_participants.session_id), "
            "total_count = (SELECT s.total_count FROM practice_sessions s WHERE s.id = competition_participants.session_id) "
            "WHERE status = 'finished' AND session_id IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM practice_sessions s "
            "WHERE s.id = competition_participants.session_id AND s.status = 'finished')"
        )
    )


# ---- End frozen scoring copy ----------------------------------------------


def upgrade():
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.add_column(
            sa.Column('weighted_speed_cpm', sa.Float(), nullable=False, server_default='0')
        )
        batch_op.add_column(
            sa.Column('speed_factor', sa.Float(), nullable=False, server_default='0')
        )
        batch_op.add_column(
            sa.Column('accuracy_factor', sa.Float(), nullable=False, server_default='0')
        )
    with op.batch_alter_table('competition_participants') as batch_op:
        batch_op.add_column(sa.Column('weighted_speed_cpm', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('speed_factor', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('accuracy_factor', sa.Float(), nullable=True))

    bind = op.get_bind()
    _backfill_finished_sessions(bind)
    _sync_finished_participants(bind)


def downgrade():
    # Column-only rollback: the recomputed composite scores stay in place
    # (the legacy per-cell point totals are not restored).
    with op.batch_alter_table('competition_participants') as batch_op:
        for column in _NEW_PARTICIPANT_COLUMNS:
            batch_op.drop_column(column)
    with op.batch_alter_table('practice_sessions') as batch_op:
        for column in _NEW_SESSION_COLUMNS:
            batch_op.drop_column(column)
