"""Pure scoring rules shared by practice and competition sessions.

Kept free of Flask/SQLAlchemy so HTTP routes, CLI and tests all exercise the
exact same judgement, speed and threshold calculation.

Scoring rules:
- Every cell is judged on its own; there is no row-level correct/wrong flag.
- A correct cell earns difficulty-weighted points for each non-whitespace
  character in its target: digits/punctuation 6, lowercase letters 7,
  uppercase letters/symbols 9, CJK and other letters 14, other characters 7.
- Wrong or unanswered cells earn 0 points.
"""

from __future__ import annotations

import unicodedata


# Points per character, grouped by input difficulty.  The values are integer
# so cell scores stay deterministic and are easy to explain in the UI.
CHARACTER_POINTS = {
    "digit": 6,        # 0-9 and other decimal digits: fast on a numeric row
    "lower": 7,        # lowercase letters
    "upper": 9,        # uppercase letters need Shift / Caps Lock
    "other_letter": 14,  # CJK, kana, hangul, etc.: input-method overhead
    "punctuation": 6,  # dots, commas, dashes, etc.
    "symbol": 9,       # currency/math/emoji symbols: extra keys or Shift
    "other": 7,
}


def _count_chars(value) -> int:
    """Count typed non-whitespace Unicode characters."""
    return len("".join(str(value or "").split()))


def char_points(char: str) -> int:
    """Points for one character, based on how hard it is to type.

    Classification uses Unicode general categories so full-width digits and
    non-CJK scripts are handled consistently instead of relying on a hard-coded
    range of Chinese characters.  Whitespace adds no points.
    """
    if not char or char.isspace():
        return 0
    category = unicodedata.category(char)
    if category == "Nd":
        return CHARACTER_POINTS["digit"]
    if category == "Ll":
        return CHARACTER_POINTS["lower"]
    if category == "Lu":
        return CHARACTER_POINTS["upper"]
    if category.startswith("L"):
        return CHARACTER_POINTS["other_letter"]
    if category.startswith("P"):
        return CHARACTER_POINTS["punctuation"]
    if category.startswith("S"):
        return CHARACTER_POINTS["symbol"]
    return CHARACTER_POINTS["other"]


def cell_points(target) -> int:
    """Points earned by a fully correct cell, weighted by typing difficulty.

    Each non-whitespace character is scored individually (see
    :func:`char_points`); the target must be entered exactly to earn points.
    """
    return sum(char_points(char) for char in str(target or ""))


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
    field_points = [cell_points(target) for target in target_values]
    earned_points = [
        points if correct else 0
        for points, correct in zip(field_points, fields_correct)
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
        "points": sum(earned_points),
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
    raw_score = 0
    for result in results:
        fields = result["fields_correct"]
        answered += len(fields)
        correct += sum(1 for ok in fields if ok)
        raw_score += sum(result["earned_points"])
    wrong = answered - correct
    accuracy = round(correct / answered, 4) if answered else 0.0
    total_chars = sum(int(result.get("chars", 0)) for result in results)
    speed_cpm = int(round(total_chars * 60000 / duration_ms)) if duration_ms > 0 else 0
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
    raw_score = int(summary["raw_score"])
    return {"threshold_met": met, "score": raw_score if met else 0, "raw_score": raw_score}
