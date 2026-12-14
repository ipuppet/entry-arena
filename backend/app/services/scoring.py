"""Pure scoring rules shared by practice and competition sessions.

Kept free of Flask/SQLAlchemy so HTTP routes, CLI and tests all exercise the
exact same judgement, speed and threshold calculation.

Scoring rules:
- Every cell is judged on its own; there is no row-level correct/wrong flag.
- A correct cell earns difficulty-weighted points for each non-whitespace
  character in its target.  The relative weights are 6 for digits/punctuation,
  7 for lowercase letters, 9 for uppercase letters/symbols, 14 for CJK and
  other letters and 7 for remaining characters; 10 weight units equal 1 point,
  so a character is worth 0.6 / 0.7 / 0.9 / 1.4 points respectively.
- A wrong or blank cell before the last entered content deducts the same
  difficulty-weighted points, so a score may become negative.
- Cells after the last non-whitespace input are unfinished and score 0
  (neither earn nor deduct).  A submitted row can therefore end with unscored
  trailing blanks.
"""

from __future__ import annotations

import unicodedata


# Relative weight units per character, grouped by input difficulty.  Scores
# are the weighted sum divided by ``SCORE_UNIT`` so the magnitudes stay small
# for long question sets while the ratios between character types are
# unchanged.  Working in integer units keeps one-decimal scores exact.
CHARACTER_WEIGHT_UNITS = {
    "digit": 6,        # 0-9 and other decimal digits: fast on a numeric row
    "lower": 7,        # lowercase letters
    "upper": 9,        # uppercase letters need Shift / Caps Lock
    "other_letter": 14,  # CJK, kana, hangul, etc.: input-method overhead
    "punctuation": 6,  # dots, commas, dashes, etc.
    "symbol": 9,       # currency/math/emoji symbols: extra keys or Shift
    "other": 7,
}

# Weight units per point.  Scores are reported with one decimal place
# (0.6 / 0.7 / 0.9 / 1.4 points per character).
SCORE_UNIT = 10


def _count_chars(value) -> int:
    """Count typed non-whitespace Unicode characters."""
    return len("".join(str(value or "").split()))


def _has_content(value) -> bool:
    """Whitespace-only input is treated as blank when finding the cutoff."""
    return bool(str(value or "").strip())


def _char_weight_units(char: str) -> int:
    """Relative weight units for one character (see SCORE_UNIT)."""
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


def units_to_points(units: int) -> float:
    """Convert integer weight units into the displayed one-decimal score."""
    return round(units / SCORE_UNIT, 1)


def char_points(char: str) -> float:
    """Points for one character, based on how hard it is to type.

    Classification uses Unicode general categories so full-width digits and
    non-CJK scripts are handled consistently instead of relying on a hard-coded
    range of Chinese characters.  Whitespace adds no points.
    """
    return units_to_points(_char_weight_units(char))


def cell_points(target) -> float:
    """Points earned by a fully correct cell, weighted by typing difficulty.

    Each non-whitespace character is scored individually (see
    :func:`char_points`); the target must be entered exactly to earn points.
    The same amount is deducted when an in-scope cell is wrong or blank.
    """
    units = sum(_char_weight_units(char) for char in str(target or ""))
    return units_to_points(units)


def _field_points_to_units(field_points: list) -> list[int]:
    return [int(round(float(points or 0) * SCORE_UNIT)) for points in field_points]


def apply_attempt_scope(results: list[dict]) -> list[dict]:
    """Apply the last-entered cutoff and signed scoring to per-row results.

    ``results`` are ordered by ``seq``.  Locate the final non-whitespace input
    across all rows/cells.  Every cell up to and including it is in scope:
    correct earns its field value, wrong or blank deducts it.  Every cell after
    it is unfinished and contributes exactly 0.  This function updates each
    result with ``fields_scored`` and signed ``earned_points``, then returns
    the results in sequence order.
    """
    ordered = sorted(results, key=lambda item: item.get("seq", 0))
    last_row = -1
    last_field = -1
    for row_index, result in enumerate(ordered):
        field_points = result.get("field_points") or []
        inputs = result.get("input_values") or []
        width = max(len(field_points), len(inputs))
        for field_index in range(width):
            value = inputs[field_index] if field_index < len(inputs) else ""
            if _has_content(value):
                last_row = row_index
                last_field = field_index

    for row_index, result in enumerate(ordered):
        field_points = list(result.get("field_points") or [])
        correct = list(result.get("fields_correct") or [])
        width = len(field_points)
        if len(correct) < width:
            correct.extend([False] * (width - len(correct)))
        if row_index < last_row:
            scored = [True] * width
        elif row_index == last_row:
            scored = [index <= last_field for index in range(width)]
        else:
            scored = [False] * width

        earned_units: list[int] = []
        for index, units in enumerate(_field_points_to_units(field_points)):
            if not scored[index]:
                earned_units.append(0)
            elif index < len(correct) and correct[index]:
                earned_units.append(units)
            else:
                earned_units.append(-units)

        result["fields_scored"] = scored
        result["earned_points"] = [units_to_points(units) for units in earned_units]
        result["points"] = units_to_points(sum(earned_units))
    return ordered


def evaluate(seq: int, targets: list, inputs: list, elapsed_ms: int | None = None) -> dict:
    """Judge the cells of one question row independently.

    There is deliberately no row-level correct/wrong result.  ``fields_correct``
    records each cell; ``field_points`` is the difficulty-weighted value a
    correct cell is worth; ``fields_scored`` marks the cells at or before the
    last non-whitespace input in this row.  In-scope wrong/blank cells earn the
    negative of ``field_points``; trailing blank cells earn 0.  String
    comparison keeps leading zeros and letter case.  ``chars`` counts the
    non-whitespace characters typed in the row and feeds characters-per-minute.
    For each cell the counted characters are capped at the target's
    non-whitespace length, so submitting an overlong wrong value is allowed but
    cannot inflate speed.
    """
    target_values = [str(value or "") for value in (targets or [])]
    input_values = [str(value or "") for value in (inputs or [])]
    fields_correct = [
        index < len(input_values) and input_values[index] == target
        for index, target in enumerate(target_values)
    ]
    field_units = [
        sum(_char_weight_units(char) for char in target) for target in target_values
    ]
    field_points = [units_to_points(units) for units in field_units]
    chars = sum(
        min(_count_chars(value), _count_chars(target))
        for value, target in zip(input_values, target_values)
    )
    result = {
        "seq": seq,
        "fields_correct": fields_correct,
        "field_points": field_points,
        "fields_scored": [],
        "earned_points": [],
        "points": 0.0,
        "elapsed_ms": elapsed_ms,
        "chars": chars,
        "input_values": input_values,
    }
    apply_attempt_scope([result])
    return result


def summarize(
    results: list[dict],
    total_count: int,
    duration_ms: int = 0,
) -> dict:
    """Aggregate cell results into session counters.

    ``results`` should cover every session answer row (unsubmitted rows may
    use blank inputs) so the last-entered cutoff is computed over the whole
    attempt.  Scoring and statistics are per cell, never per row.
    ``total_count`` is the total number of answer cells.  ``answered_count``
    counts cells inside the scoring scope (through the last entered content);
    trailing unfinished cells are excluded from both accuracy and score.
    ``wrong_count`` includes wrong and blank in-scope cells, so
    ``answered_count = correct_count + wrong_count``.  Accuracy is correct
    cells divided by in-scope cells.  Signed ``earned_points`` may make
    ``raw_score`` negative.  Speed is non-whitespace typed characters per
    minute, rounded to the nearest integer, using a server-derived duration.
    """
    ordered = apply_attempt_scope([dict(result) for result in results])
    correct = 0
    answered = 0
    raw_units = 0
    for result in ordered:
        scored = result.get("fields_scored") or []
        fields = result.get("fields_correct") or []
        answered += sum(1 for flag in scored if flag)
        correct += sum(
            1
            for index, ok in enumerate(fields)
            if index < len(scored) and scored[index] and ok
        )
        raw_units += sum(
            int(round(points * SCORE_UNIT)) for points in result["earned_points"]
        )
    wrong = answered - correct
    accuracy = round(correct / answered, 4) if answered else 0.0
    total_chars = sum(int(result.get("chars", 0)) for result in ordered)
    speed_cpm = int(round(total_chars * 60000 / duration_ms)) if duration_ms > 0 else 0
    raw_score = units_to_points(raw_units)
    return {
        "total_count": total_count,
        "answered_count": answered,
        "correct_count": correct,
        "wrong_count": wrong,
        "score": raw_score,
        "raw_score": raw_score,
        "accuracy": accuracy,
        "accuracy_denominator": answered,
        "speed_cpm": speed_cpm,
        "total_chars": total_chars,
    }


def apply_thresholds(summary: dict, min_speed_cpm, min_accuracy) -> dict:
    """Competition gate: below either threshold the effective score is 0.

    ``raw_score`` is preserved so results can still explain what was earned
    (or deducted) before the gate.  Missing thresholds are treated as 0
    (always met).  A negative raw score is still valid when the thresholds are
    met.
    """
    speed = int(summary.get("speed_cpm") or 0)
    accuracy = float(summary.get("accuracy") or 0.0)
    required_speed = int(min_speed_cpm or 0)
    required_accuracy = float(min_accuracy or 0.0)
    met = speed >= required_speed and accuracy >= required_accuracy
    raw_score = round(float(summary["raw_score"]), 1)
    return {
        "threshold_met": met,
        "score": raw_score if met else 0.0,
        "raw_score": raw_score,
    }
