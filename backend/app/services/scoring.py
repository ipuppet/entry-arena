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
- Wrong or unanswered cells earn 0 points.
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
    """
    units = sum(_char_weight_units(char) for char in str(target or ""))
    return units_to_points(units)


def evaluate(seq: int, targets: list, inputs: list, elapsed_ms: int | None = None) -> dict:
    """Judge the cells of one question row independently.

    There is deliberately no row-level correct/wrong result.  ``fields_correct``
    records each cell; ``field_points`` is the difficulty-weighted value a correct
    cell is worth; ``earned_points`` is that
    value only when the cell is correct.  String comparison keeps leading
    zeros and letter case.  ``chars`` counts the non-whitespace characters
    typed in the row and feeds characters-per-minute.  For each cell the
    counted characters are capped at the target's non-whitespace length, so
    submitting an overlong wrong value is allowed but cannot inflate speed.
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
    earned_units = [
        units if correct else 0
        for units, correct in zip(field_units, fields_correct)
    ]
    earned_points = [
        units_to_points(units) for units in earned_units
    ]
    chars = sum(
        min(_count_chars(value), _count_chars(target))
        for value, target in zip(input_values, target_values)
    )
    return {
        "seq": seq,
        "fields_correct": fields_correct,
        "field_points": field_points,
        "earned_points": earned_points,
        "points": units_to_points(sum(earned_units)),
        "elapsed_ms": elapsed_ms,
        "chars": chars,
    }


def summarize(
    results: list[dict],
    total_count: int,
    duration_ms: int = 0,
) -> dict:
    """Aggregate submitted cell results into session counters.

    ``results`` only contains submitted rows.  Scoring and statistics are per
    cell, never per row: a row with one wrong cell still earns points for its
    correct cells.  ``total_count`` is the total number of answer cells;
    ``correct_count`` and ``wrong_count`` are cell counts, and accuracy is
    correct cells divided by answered cells.  Unanswered cells are excluded
    from accuracy and score.  Each correct cell contributes its difficulty-weighted
    ``earned_points``.  Practice and competition sessions share these exact
    rules.  Speed is non-whitespace typed characters per minute, rounded to the
    nearest integer, using a server-derived duration.
    """
    correct = 0
    answered = 0
    raw_units = 0
    for result in results:
        fields = result["fields_correct"]
        answered += len(fields)
        correct += sum(1 for ok in fields if ok)
        raw_units += sum(
            int(round(points * SCORE_UNIT)) for points in result["earned_points"]
        )
    wrong = answered - correct
    accuracy = round(correct / answered, 4) if answered else 0.0
    total_chars = sum(int(result.get("chars", 0)) for result in results)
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
    before the gate.  Missing thresholds are treated as 0 (always met).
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
