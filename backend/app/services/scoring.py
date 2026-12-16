"""Composite speed × accuracy scoring shared by practice and competition.

Kept free of Flask/SQLAlchemy so HTTP routes, CLI and tests all exercise the
exact same judgement, speed and score calculation.

Score model (variant A)::

    score = 100 × S × F(accuracy)

* ``accuracy`` is cell-based: correct cells ÷ in-scope cells.  Cells up to and
  including the last cell containing non-whitespace input are in scope; the
  trailing unfinished cells are excluded (the same cutoff as before).
* ``F`` is a piecewise-linear *accuracy factor* (:data:`ACCURACY_FACTOR_ANCHORS`).
  It stays close to 1 for near-perfect attempts, falls sharply below that and
  reaches 0 at 50% accuracy.
* ``S`` is a saturating *speed factor*: ``1 − exp(−weighted_speed / SPEED_SCALE)``.
  ``weighted_speed`` is the number of difficulty-weighted characters typed per
  minute.  It reuses the character difficulty weights (digit/punctuation 6,
  lowercase 7, uppercase/symbol 9, CJK/other letters 14, remaining 7) so
  numeric and CJK content are measured on one scale.  Each cell counts at most
  the target's weight units, so overlong garbage cannot inflate speed.
* There is deliberately **no per-cell or per-row score** any more.  The weight
  units only feed the speed factor; the whole attempt gets one composite score
  in ``[0, 100]`` and can never be negative.

Competition thresholds (``min_speed_cpm`` / ``min_accuracy``) remain as an
additional hard gate in :func:`apply_thresholds`: missing either makes the
effective ``score`` 0 while ``raw_score`` keeps the ungated composite score.
"""

from __future__ import annotations

import math
import unicodedata


# Relative weight units per character, grouped by input difficulty.  These
# units now only measure typing work for the speed factor (they are no longer
# converted to points); keeping them as integers avoids float drift.
CHARACTER_WEIGHT_UNITS = {
    "digit": 6,        # 0-9 and other decimal digits: fast on a numeric row
    "lower": 7,        # lowercase letters
    "upper": 9,        # uppercase letters need Shift / Caps Lock
    "other_letter": 14,  # CJK, kana, hangul, etc.: input-method overhead
    "punctuation": 6,  # dots, commas, dashes, etc.
    "symbol": 9,       # currency/math/emoji symbols: extra keys or Shift
    "other": 7,
}

# Speed factor saturation scale, in weighted units per minute.  At
# ``SPEED_SCALE_UNITS`` the factor is 1 − 1/e ≈ 0.632; it approaches 1 for
# faster attempts (800 units/min ≈ 133 digits/min or ~57 CJK chars/min).
SPEED_SCALE_UNITS = 800.0

# Piecewise-linear accuracy-factor anchors (accuracy → factor), sorted by
# accuracy.  Accuracy below 0.5 scores 0; 0.9 keeps 70%; only near-perfect
# attempts keep (almost) the full speed factor.
ACCURACY_FACTOR_ANCHORS = (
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

MAX_SCORE = 100.0


def count_chars(value) -> int:
    """Count typed non-whitespace Unicode characters."""
    return len("".join(str(value or "").split()))


def _has_content(value) -> bool:
    """Whitespace-only input is treated as blank when finding the cutoff."""
    return bool(str(value or "").strip())


def _char_weight_units(char: str) -> int:
    """Relative typing-difficulty weight units for one character."""
    if not char or char.isspace():
        return 0
    category = unicodedata.category(char)
    if category == "Nd":
        return CHARACTER_WEIGHT_UNITS["digit"]
    if category == "Ll":
        return CHARACTER_WEIGHT_UNITS["lower"]
    if category == "Lu":
        return CHARACTER_WEIGHT_UNITS["upper"]
    if category.startswith("L"):
        return CHARACTER_WEIGHT_UNITS["other_letter"]
    if category.startswith("P"):
        return CHARACTER_WEIGHT_UNITS["punctuation"]
    if category.startswith("S"):
        return CHARACTER_WEIGHT_UNITS["symbol"]
    return CHARACTER_WEIGHT_UNITS["other"]


def weight_units(value) -> int:
    """Sum of difficulty weight units of all non-whitespace characters."""
    return sum(_char_weight_units(char) for char in str(value or ""))


def accuracy_factor(accuracy: float) -> float:
    """Piecewise-linear accuracy factor in ``[0, 1]``.

    ``accuracy`` is clamped to ``[0, 1]``.  The function interpolates between
    :data:`ACCURACY_FACTOR_ANCHORS`, so it is continuous and monotonically
    non-decreasing; accuracy at or below 0.5 yields 0.
    """
    a = max(0.0, min(1.0, float(accuracy or 0.0)))
    anchors = ACCURACY_FACTOR_ANCHORS
    if a <= anchors[0][0]:
        return anchors[0][1]
    for (a0, f0), (a1, f1) in zip(anchors, anchors[1:]):
        if a <= a1:
            if a1 <= a0:
                return f1
            return f0 + (f1 - f0) * (a - a0) / (a1 - a0)
    return anchors[-1][1]


def speed_factor(weighted_speed_cpm: float) -> float:
    """Saturating speed factor in ``[0, 1)`` for weighted units per minute."""
    value = max(0.0, float(weighted_speed_cpm or 0.0))
    return 1.0 - math.exp(-value / SPEED_SCALE_UNITS)


def mark_fields_in_scope(results: list[dict]) -> list[dict]:
    """Apply the last-entered cutoff to per-row results.

    ``results`` are ordered by ``seq``.  Locate the final non-whitespace input
    across all rows/cells.  Every cell up to and including it is in scope
    (``fields_in_scope=True``); every cell after it is unfinished and excluded
    from accuracy.  This function updates each result with ``fields_in_scope``
    and returns the results in sequence order.
    """
    ordered = sorted(results, key=lambda item: item.get("seq", 0))
    last_row = -1
    last_field = -1
    for row_index, result in enumerate(ordered):
        inputs = result.get("input_values") or []
        for field_index, value in enumerate(inputs):
            if _has_content(value):
                last_row = row_index
                last_field = field_index

    for row_index, result in enumerate(ordered):
        fields = result.get("fields_correct") or []
        inputs = result.get("input_values") or []
        width = max(len(fields), len(inputs))
        if row_index < last_row:
            in_scope = [True] * width
        elif row_index == last_row:
            in_scope = [index <= last_field for index in range(width)]
        else:
            in_scope = [False] * width
        result["fields_in_scope"] = in_scope
    return ordered


def evaluate(seq: int, targets: list, inputs: list, elapsed_ms: int | None = None) -> dict:
    """Judge one question row's cells independently.

    There is deliberately no row-level correct/wrong result and no per-cell
    score any more.  ``fields_correct`` records each cell (strict string
    equality, keeping leading zeros and case); ``fields_in_scope`` marks the
    cells at or before the last non-whitespace input in the whole attempt
    (filled in by :func:`mark_fields_in_scope`).  ``chars`` counts typed
    non-whitespace characters and ``weighted_units`` their difficulty weight;
    both are capped per cell at the target's corresponding size so an overlong
    wrong value cannot inflate speed.
    """
    target_values = [str(value or "") for value in (targets or [])]
    input_values = [str(value or "") for value in (inputs or [])]
    fields_correct = [
        index < len(input_values) and input_values[index] == target
        for index, target in enumerate(target_values)
    ]
    chars = sum(
        min(count_chars(value), count_chars(target))
        for value, target in zip(input_values, target_values)
    )
    weighted_units = sum(
        min(weight_units(value), weight_units(target))
        for value, target in zip(input_values, target_values)
    )
    result = {
        "seq": seq,
        "fields_correct": fields_correct,
        "fields_in_scope": [],
        "elapsed_ms": elapsed_ms,
        "chars": chars,
        "weighted_units": weighted_units,
        "input_values": input_values,
    }
    mark_fields_in_scope([result])
    return result


def summarize(
    results: list[dict],
    total_cells: int,
    duration_ms: int = 0,
) -> dict:
    """Aggregate row results into the whole-attempt composite score.

    ``results`` should cover every session answer row (unsubmitted rows may
    use blank inputs) so the last-entered cutoff is computed over the whole
    attempt.  ``counted_cells`` counts in-scope cells (through the last
    entered content); trailing unfinished cells are excluded from accuracy.
    ``accuracy = correct_cells / counted_cells``.  ``speed_cpm`` is plain
    non-whitespace characters per minute; ``weighted_speed_cpm`` is the
    difficulty-weighted variant used by the speed factor.  Durations are
    server-derived; a zero duration yields a zero speed factor and score 0.
    """
    ordered = mark_fields_in_scope([dict(result) for result in results])
    correct = 0
    counted = 0
    total_chars = 0
    weighted_units = 0
    for result in ordered:
        in_scope = result.get("fields_in_scope") or []
        fields = result.get("fields_correct") or []
        counted += sum(1 for flag in in_scope if flag)
        correct += sum(
            1
            for index, ok in enumerate(fields)
            if index < len(in_scope) and in_scope[index] and ok
        )
        total_chars += int(result.get("chars", 0))
        # Cells outside the scoring scope have blank inputs, so their
        # weighted units are 0 and summing all rows is equivalent to summing
        # only in-scope cells.
        weighted_units += int(result.get("weighted_units", 0))
    wrong = counted - correct
    accuracy = round(correct / counted, 4) if counted else 0.0
    speed_cpm = int(round(total_chars * 60000 / duration_ms)) if duration_ms > 0 else 0
    weighted_speed_cpm = (
        round(weighted_units * 60000 / duration_ms, 1) if duration_ms > 0 else 0.0
    )
    speed_f = round(speed_factor(weighted_speed_cpm), 4)
    accuracy_f = round(accuracy_factor(accuracy), 4)
    raw_score = round(MAX_SCORE * speed_f * accuracy_f, 1)
    return {
        "total_cells": total_cells,
        "counted_cells": counted,
        "correct_cells": correct,
        "wrong_cells": wrong,
        "score": raw_score,
        "raw_score": raw_score,
        "accuracy": accuracy,
        "accuracy_denominator": counted,
        "speed_cpm": speed_cpm,
        "total_chars": total_chars,
        "weighted_units": weighted_units,
        "weighted_speed_cpm": weighted_speed_cpm,
        "speed_factor": speed_f,
        "accuracy_factor": accuracy_f,
    }


def apply_thresholds(summary: dict, min_speed_cpm, min_accuracy) -> dict:
    """Competition gate: below either threshold the effective score is 0.

    ``raw_score`` is the ungated composite score (already in [0, 100]) and is
    preserved so results can still explain what the formula produced before
    the gate.  Missing thresholds are treated as 0 (always met).
    """
    speed = int(summary.get("speed_cpm") or 0)
    accuracy = float(summary.get("accuracy") or 0.0)
    required_speed = int(min_speed_cpm or 0)
    required_accuracy = float(min_accuracy or 0.0)
    met = speed >= required_speed and accuracy >= required_accuracy
    raw_score = round(float(summary["raw_score"]), 1)
    return {
        "thresholds_met": met,
        "score": raw_score if met else 0.0,
        "raw_score": raw_score,
    }
