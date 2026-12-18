"""Net correct-work scoring shared by practice and competition.

The score measures productive, correct data-entry work per minute:

* Only **fully correct cells** contribute.  A correct cell contributes its
  target's difficulty-weighted units; a wrong, blank, or unfinished cell
  contributes zero.
* ``weighted_speed_cpm`` is the weighted units of correct cells per minute.
  ``speed_cpm`` is the plain non-whitespace character rate of correct cells
  per minute.
* ``score = 100 × (1 − e^(−weighted_speed_cpm / 800))``.  The result is
  bounded in ``[0, 100]`` and rewards both faster and more complete correct
  work: doing more correct cells at the same duration always increases the
  score, while extra wrong typing consumes time and cannot earn units.
* Speeds above :data:`MAX_WEIGHTED_SPEED_CPM` are not physically plausible
  human typing and get a zero speed factor (for example an API client
  submitting an entire correct answer set in a few milliseconds).

``min_speed_cpm`` / ``min_accuracy`` / ``min_completion_rate`` remain
additional hard gates for competitions in :func:`apply_thresholds`: missing
any makes the effective ``score`` 0 while ``raw_score`` keeps the ungated
net-work score.  ``accuracy`` is the conditional accuracy within the
in-scope range through the last non-whitespace input, and ``completion_rate``
is filled non-whitespace cells ÷ total cells; both are diagnostics and
threshold inputs.  A trailing input that is only a non-empty proper prefix of
its target is an unfinished correct entry and is ignored by both, while a
trailing partial input with an error stays in scope and counts as wrong.
"""
from __future__ import annotations

import math
import unicodedata


# Relative weight units per character, grouped by input difficulty.  These
# units measure typing work for the speed factor; keeping them as integers
# avoids float drift.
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

# Generous ceiling above any realistic human typing speed: 6000 weighted
# units/minute is roughly 1000 lowercase characters/min (200 WPM) or 428 CJK
# characters/min.  Speeds above this are treated as timing manipulation and
# receive no speed credit.  The ceiling also makes an immediate scripted
# finish score zero instead of 100.
MAX_WEIGHTED_SPEED_CPM = 6000.0

MAX_SCORE = 100.0


def count_chars(value) -> int:
    """Count typed non-whitespace Unicode characters."""
    return len("".join(str(value or "").split()))


def _has_content(value) -> bool:
    """Whitespace-only input is treated as blank when finding the cutoff."""
    return bool(str(value or "").strip())


def _is_incomplete_prefix(value, target) -> bool:
    """Whether ``value`` is a non-empty proper prefix of ``target``.

    Such a cell was being typed correctly but had not been finished when the
    attempt ended, so it is treated as unfinished and ignored.  Any other
    non-empty partial value (a wrong character, extra character, or whitespace)
    is an ordinary wrong entry.
    """
    text = str(value or "")
    expected = str(target or "")
    return (
        bool(_has_content(text))
        and len(text) < len(expected)
        and expected.startswith(text)
    )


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


def speed_factor(weighted_speed_cpm: float) -> float:
    """Saturating speed factor in ``[0, 1)`` for weighted units per minute."""
    value = max(0.0, float(weighted_speed_cpm or 0.0))
    return 1.0 - math.exp(-value / SPEED_SCALE_UNITS)


def is_speed_plausible(weighted_speed_cpm, duration_ms) -> bool:
    """Whether a measured speed can be credited as human typing.

    A non-positive duration gives no usable speed.  Values above the generous
    ceiling are treated as impossible and score zero; this is the server-side
    guard against an API client submitting a completed answer burst in a few
    milliseconds.
    """
    return (
        duration_ms is not None
        and int(duration_ms) > 0
        and float(weighted_speed_cpm or 0.0) <= MAX_WEIGHTED_SPEED_CPM
    )


def mark_fields_in_scope(results: list[dict]) -> list[dict]:
    """Apply the last-entered cutoff to per-row results.

    ``results`` are ordered by ``seq``.  Locate the final non-whitespace input
    across all rows/cells.  A trailing input that is a non-empty proper prefix
    of its target is an unfinished correct entry and is ignored; an unfinished
    input containing an error is not a prefix, so it stays in scope and counts
    as wrong.  Every cell up to and
    including the remaining final non-whitespace input is in scope
    (``fields_in_scope=True``); every cell after it is marked unfinished and
    excluded from the accuracy denominator by :func:`summarize`.  A blank
    before later entered content stays in scope and counts as wrong.
    This function updates each result with ``fields_in_scope`` and returns the
    results in sequence order.
    """
    ordered = sorted(results, key=lambda item: item.get("seq", 0))
    entered: list[tuple[int, int, bool]] = []
    for row_index, result in enumerate(ordered):
        inputs = result.get("input_values") or []
        targets = result.get("_target_values") or result.get("target_values") or []
        for field_index, value in enumerate(inputs):
            if not _has_content(value):
                continue
            target = targets[field_index] if field_index < len(targets) else ""
            entered.append(
                (row_index, field_index, _is_incomplete_prefix(value, target))
            )
    # Only the trailing run of unfinished-correct cells is excluded.  An
    # incomplete-correct cell followed by other content stays in scope and is
    # judged by the usual strict equality as wrong.
    while entered and entered[-1][2]:
        entered.pop()
    last_row, last_field = (entered[-1][0], entered[-1][1]) if entered else (-1, -1)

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

    ``fields_correct`` records each cell (strict string equality,
    keeping leading zeros and case); ``fields_in_scope`` marks the cells at
    or before the last non-whitespace input in the whole attempt (filled in
    by :func:`mark_fields_in_scope`), excluding a trailing incomplete-correct
    prefix.  ``chars`` and ``weighted_units`` are
    the productive work from **correct** cells only: they equal the target's
    non-whitespace character count and difficulty weight for a correct cell,
    and zero for a wrong/blank cell.  Wrong or overlong input therefore
    cannot inflate the score.
    """
    target_values = [str(value or "") for value in (targets or [])]
    input_values = [str(value or "") for value in (inputs or [])]
    fields_correct = [
        index < len(input_values) and input_values[index] == target
        for index, target in enumerate(target_values)
    ]
    chars = sum(
        count_chars(target)
        for target, correct in zip(target_values, fields_correct)
        if correct
    )
    weighted_units = sum(
        weight_units(target)
        for target, correct in zip(target_values, fields_correct)
        if correct
    )
    result = {
        "seq": seq,
        "fields_correct": fields_correct,
        "fields_in_scope": [],
        "elapsed_ms": elapsed_ms,
        "chars": chars,
        "weighted_units": weighted_units,
        "input_values": input_values,
        "_target_values": target_values,
    }
    mark_fields_in_scope([result])
    return result


def summarize(
    results: list[dict],
    total_cells: int,
    duration_ms: int = 0,
) -> dict:
    """Aggregate row results into the whole-attempt net-work score.

    ``results`` should cover every session answer row (unsubmitted rows may
    use blank inputs) so the last-entered cutoff is computed over the whole
    attempt.  ``counted_cells`` counts in-scope cells (through the last
    non-whitespace input); trailing unfinished cells, including a trailing
    incomplete-correct proper prefix, are excluded from the conditional
    accuracy denominator and from ``completed_cells``.  ``accuracy =
    correct_cells / counted_cells`` and ``completion_rate = completed_cells /
    total_cells`` are diagnostics and competition threshold inputs.

    ``chars`` / ``weighted_units`` summed from :func:`evaluate` include only
    correct cells.  ``speed_cpm`` is plain correct non-whitespace characters
    per minute; ``weighted_speed_cpm`` is the difficulty-weighted correct-work
    rate used by the speed factor.  Durations are server-derived; a zero
    duration yields a zero speed factor and score 0.  Speeds above
    :data:`MAX_WEIGHTED_SPEED_CPM` are marked implausible and also score 0.
    """
    ordered = mark_fields_in_scope([dict(result) for result in results])
    correct = 0
    in_scope_cells = 0
    completed_cells = 0
    total_chars = 0
    weighted_units = 0
    for result in ordered:
        fields = result.get("fields_correct") or []
        scope = result.get("fields_in_scope") or []
        inputs = result.get("input_values") or []
        in_scope_cells += sum(1 for included in scope[: len(fields)] if included)
        correct += sum(
            1 for ok, included in zip(fields, scope) if ok and included
        )
        completed_cells += sum(
            1
            for index, value in enumerate(inputs)
            if _has_content(value)
            and (index >= len(scope) or bool(scope[index]))
        )
        total_chars += int(result.get("chars", 0))
        weighted_units += int(result.get("weighted_units", 0))
    # total_cells comes from the session (rows × columns) and is authoritative.
    total_cells = int(total_cells or 0)
    counted = min(total_cells, in_scope_cells) if total_cells else in_scope_cells
    completed_cells = min(completed_cells, total_cells) if total_cells else 0
    completion_rate = round(completed_cells / total_cells, 4) if total_cells else 0.0
    correct = min(correct, counted)
    wrong = counted - correct
    accuracy = round(correct / counted, 4) if counted else 0.0
    overall_accuracy = round(correct / total_cells, 4) if total_cells else 0.0
    speed_cpm = int(round(total_chars * 60000 / duration_ms)) if duration_ms > 0 else 0
    weighted_speed_cpm = (
        round(weighted_units * 60000 / duration_ms, 1) if duration_ms > 0 else 0.0
    )
    speed_plausible = is_speed_plausible(weighted_speed_cpm, duration_ms)
    speed_f = (
        round(speed_factor(weighted_speed_cpm), 4) if speed_plausible else 0.0
    )
    raw_score = round(MAX_SCORE * speed_f, 1)
    return {
        "total_cells": total_cells,
        "counted_cells": counted,
        "completed_cells": completed_cells,
        "completion_rate": completion_rate,
        "correct_cells": correct,
        "wrong_cells": wrong,
        "score": raw_score,
        "raw_score": raw_score,
        "accuracy": accuracy,
        "overall_accuracy": overall_accuracy,
        "speed_cpm": speed_cpm,
        "total_chars": total_chars,
        "weighted_units": weighted_units,
        "weighted_speed_cpm": weighted_speed_cpm,
        "speed_factor": speed_f,
        "speed_plausible": speed_plausible,
    }


def apply_thresholds(
    summary: dict, min_speed_cpm, min_accuracy, min_completion_rate=0.0
) -> dict:
    """Competition gate: below any threshold the effective score is 0.

    ``raw_score`` is the ungated net-work score (already in [0, 100]) and is
    preserved so results can still explain what the formula produced before
    the gate.  Missing thresholds are treated as 0 (always met).  Speed is the
    net correct-character rate, accuracy is conditional on in-scope cells,
    and completion is filled cells ÷ total cells.
    """
    speed = int(summary.get("speed_cpm") or 0)
    accuracy = float(summary.get("accuracy") or 0.0)
    completion_rate = float(summary.get("completion_rate") or 0.0)
    required_speed = int(min_speed_cpm or 0)
    required_accuracy = float(min_accuracy or 0.0)
    required_completion = float(min_completion_rate or 0.0)
    met = (
        bool(summary.get("speed_plausible", True))
        and speed >= required_speed
        and accuracy >= required_accuracy
        and completion_rate >= required_completion
    )
    raw_score = round(float(summary["raw_score"]), 1)
    return {
        "thresholds_met": met,
        "score": raw_score if met else 0.0,
        "raw_score": raw_score,
    }
