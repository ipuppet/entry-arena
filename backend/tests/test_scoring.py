"""Pure composite scoring rules: score = 100 × speed_factor × accuracy_factor."""

from __future__ import annotations

import math

import pytest

from app.services import scoring


def test_evaluate_judges_cells_without_per_cell_points():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    assert "is_correct" not in correct
    assert correct["chars"] == 5
    assert correct["weighted_units"] == 46  # 张三 28 + 001 18
    assert correct["fields_correct"] == [True, True]
    assert correct["fields_in_scope"] == [True, True]
    assert wrong["fields_correct"] == [True, False]
    assert wrong["fields_in_scope"] == [True, True]
    assert wrong["chars"] == 6
    # Typed units are capped per cell at the target's units: "1.00" = 3 digits
    # + "." = 24, the same as the target "0.99".
    assert wrong["weighted_units"] == 52  # 李四 28 + 24


def test_summarize_composes_speed_and_accuracy_on_a_zero_to_hundred_scale():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    summary = scoring.summarize([correct, wrong], total_cells=6, duration_ms=60000)
    assert summary["correct_cells"] == 3
    assert summary["wrong_cells"] == 1
    assert summary["counted_cells"] == 4
    assert summary["accuracy"] == 0.75
    assert summary["accuracy_denominator"] == 4
    assert summary["total_cells"] == 6
    assert summary["total_chars"] == 11
    assert summary["speed_cpm"] == 11
    assert summary["weighted_units"] == 98
    assert summary["weighted_speed_cpm"] == 98.0
    assert summary["accuracy_factor"] == 0.335  # halfway between 0.7→0.22 and 0.8→0.45
    assert summary["speed_factor"] == 0.1153
    assert summary["raw_score"] == 3.9
    assert summary["score"] == 3.9  # matches the factored formula
    assert round(
        100 * scoring.speed_factor(summary["weighted_speed_cpm"])
        * scoring.accuracy_factor(summary["accuracy"]),
        1,
    ) == summary["raw_score"]
    assert 0 <= summary["score"] <= 100

    empty = scoring.summarize([], total_cells=6)
    assert empty["raw_score"] == 0
    assert empty["score"] == 0
    assert empty["counted_cells"] == 0
    assert empty["correct_cells"] == 0
    assert empty["accuracy"] == 0.0
    assert empty["speed_cpm"] == 0
    assert empty["weighted_speed_cpm"] == 0.0
    assert empty["speed_factor"] == 0.0
    assert empty["accuracy_factor"] == 0.0


def test_attempt_scope_keeps_blank_gaps_in_scope_and_excludes_trailing_cells():
    # A blank before the last entered cell is in scope and counts as wrong.
    gap = scoring.evaluate(1, ["张三", "001"], ["", "001"])
    assert gap["fields_correct"] == [False, True]
    assert gap["fields_in_scope"] == [True, True]
    assert gap["chars"] == 3
    assert gap["weighted_units"] == 18
    summary = scoring.summarize([gap], total_cells=2, duration_ms=60000)
    assert summary["accuracy"] == 0.5
    assert summary["accuracy_factor"] == 0.0
    assert summary["raw_score"] == 0.0  # 50% accuracy earns no score

    # Blank cells after the last non-whitespace input are unfinished: not part
    # of the accuracy denominator and not typed content for speed.
    trailing = scoring.evaluate(1, ["张三", "001"], ["张三", ""])
    assert trailing["fields_correct"] == [True, False]
    assert trailing["fields_in_scope"] == [True, False]
    whitespace_tail = scoring.evaluate(1, ["张三", "001"], ["张三", "   "])
    assert whitespace_tail["fields_in_scope"] == [True, False]
    assert whitespace_tail["chars"] == 2
    summary = scoring.summarize([trailing], total_cells=2, duration_ms=60000)
    assert summary["correct_cells"] == 1
    assert summary["wrong_cells"] == 0
    assert summary["counted_cells"] == 1
    assert summary["accuracy"] == 1.0
    assert summary["weighted_speed_cpm"] == 28.0
    assert summary["speed_factor"] == 0.0344
    assert summary["raw_score"] == 3.4

    # Earlier rows stay in scope in full; the rest of a partially filled row
    # is unfinished.
    first = scoring.evaluate(1, ["张三"], ["错误"])
    second = scoring.evaluate(2, ["001"], ["001", ""])
    summary = scoring.summarize([first, second], total_cells=3, duration_ms=60000)
    assert summary["wrong_cells"] == 1
    assert summary["correct_cells"] == 1
    assert summary["counted_cells"] == 2
    assert summary["accuracy"] == 0.5
    assert summary["accuracy_factor"] == 0.0
    assert summary["raw_score"] == 0.0

    # A blank row before a later entered row is a blank in scope and wrong.
    blank_first = scoring.evaluate(1, ["张三"], [""])
    later = scoring.evaluate(2, ["001"], ["001"])
    scoped = scoring.mark_fields_in_scope([blank_first, later])
    assert scoped[0]["fields_in_scope"] == [True]
    assert scoped[1]["fields_in_scope"] == [True]
    summary = scoring.summarize(scoped, total_cells=2, duration_ms=60000)
    assert summary["wrong_cells"] == 1
    assert summary["correct_cells"] == 1
    assert summary["accuracy"] == 0.5
    assert summary["raw_score"] == 0.0

    # No entered content at all means everything is unfinished.
    untouched = scoring.evaluate(1, ["张三"], [""])
    assert untouched["fields_in_scope"] == [False]
    assert untouched["chars"] == 0
    summary = scoring.summarize([untouched], total_cells=1, duration_ms=60000)
    assert summary["counted_cells"] == 0
    assert summary["score"] == 0.0


def test_implausibly_fast_attempt_gets_no_speed_credit():
    # Regression: one correct digit in 10 ms used to yield weighted speed
    # 36000 and a rounded speed factor of 1.0, i.e. a perfect 100.
    instant = scoring.summarize(
        [scoring.evaluate(1, ["0"], ["0"])], total_cells=1, duration_ms=10
    )
    assert instant["weighted_speed_cpm"] > scoring.MAX_WEIGHTED_SPEED_CPM
    assert instant["speed_plausible"] is False
    assert instant["speed_factor"] == 0.0
    assert instant["raw_score"] == 0.0

    normal = scoring.summarize(
        [scoring.evaluate(1, ["0"], ["0"])], total_cells=1, duration_ms=1000
    )
    assert normal["speed_plausible"] is True
    assert normal["speed_factor"] == 0.3624
    assert normal["raw_score"] == 36.2


def test_high_weight_wrong_characters_cannot_fill_a_low_weight_cell():
    # Regression: "字字" (28 units) used to be capped to target "0000"
    # (24 units), giving full speed credit for two wrong keystrokes.  Weight
    # is now compared position by position: each CJK glyph in a digit slot
    # earns only the digit's 6 units.
    substituted = scoring.evaluate(1, ["0000"], ["字字"])
    assert substituted["fields_correct"] == [False]
    assert substituted["chars"] == 2
    assert substituted["weighted_units"] == 12
    assert scoring.evaluate(1, ["0000"], ["字字字字"])["weighted_units"] == 24


def test_character_weights_feed_speed_only():
    # The difficulty model that used to produce "points" still exists, but as
    # weight units for the speed factor (never points, never deductions).
    assert scoring.weight_units("张三") == 28
    assert scoring.weight_units("001") == 18
    assert scoring.weight_units("1250.50") == 42
    assert scoring.weight_units("11010119900307651X") == 111
    assert scoring.weight_units("12 34") == 24
    assert scoring.weight_units("   ") == 0
    assert scoring.weight_units("Abc") == 23
    assert scoring.weight_units("A-1") == 21
    assert scoring.weight_units("¥100") == 27
    assert scoring.weight_units("１２３") == 18
    assert scoring.weight_units("あ") == 14

    # Same duration, more typed characters but easier content: the CJK cell
    # (28 units in 2 chars) is faster in weighted terms than 3 digits (18).
    cjk = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["张三"])], total_cells=1, duration_ms=60000
    )
    digits = scoring.summarize(
        [scoring.evaluate(1, ["000"], ["000"])], total_cells=1, duration_ms=60000
    )
    assert digits["total_chars"] == 3 and cjk["total_chars"] == 2
    assert cjk["weighted_speed_cpm"] == 28.0
    assert digits["weighted_speed_cpm"] == 18.0
    assert cjk["speed_factor"] > digits["speed_factor"]
    assert cjk["raw_score"] > digits["raw_score"]
    assert cjk["raw_score"] == 3.4
    assert digits["raw_score"] == 2.2


def test_overlong_input_cannot_inflate_weighted_speed():
    overlong = scoring.evaluate(1, ["张三", "001"], ["张" * 50, "001"])
    assert overlong["fields_correct"] == [False, True]
    assert overlong["chars"] == 5
    assert overlong["weighted_units"] == 46  # capped: 28 + 18
    summary = scoring.summarize([overlong], total_cells=2, duration_ms=60000)
    assert summary["accuracy"] == 0.5
    assert summary["accuracy_factor"] == 0.0
    assert summary["raw_score"] == 0.0
    assert summary["speed_cpm"] == 5
    assert summary["weighted_speed_cpm"] == 46.0


def test_accuracy_factor_curve_is_piecewise_linear_and_zero_at_half():
    assert scoring.accuracy_factor(0.0) == 0.0
    assert scoring.accuracy_factor(0.25) == 0.0
    assert scoring.accuracy_factor(0.5) == 0.0
    assert scoring.accuracy_factor(0.6) == pytest.approx(0.06)
    assert scoring.accuracy_factor(0.7) == pytest.approx(0.22)
    assert scoring.accuracy_factor(0.75) == pytest.approx(0.335)
    assert scoring.accuracy_factor(0.8) == pytest.approx(0.45)
    assert scoring.accuracy_factor(0.9) == pytest.approx(0.70)
    assert scoring.accuracy_factor(0.95) == pytest.approx(0.85)
    assert scoring.accuracy_factor(0.98) == pytest.approx(0.95)
    assert scoring.accuracy_factor(1.0) == pytest.approx(1.0)
    # Clamped outside [0, 1] and monotonic across the whole range.
    assert scoring.accuracy_factor(-1) == 0.0
    assert scoring.accuracy_factor(2) == 1.0
    values = [scoring.accuracy_factor(i / 100) for i in range(101)]
    assert all(later >= earlier for earlier, later in zip(values, values[1:]))
    # The 0.9 → 1.0 climb (0.70 → 1.00) must outweigh the 0.5 → 0.9 climb.
    assert scoring.accuracy_factor(1.0) - scoring.accuracy_factor(0.9) == pytest.approx(0.30)


def test_speed_factor_saturates_and_never_exceeds_one():
    assert scoring.speed_factor(0) == 0.0
    assert scoring.speed_factor(-10) == 0.0
    assert scoring.speed_factor(800) == pytest.approx(1 - math.exp(-1))
    assert scoring.speed_factor(1600) > scoring.speed_factor(800)
    assert scoring.speed_factor(800) == pytest.approx(0.6321, abs=1e-4)
    assert scoring.speed_factor(1_000_000) == pytest.approx(1.0)
    # The curve is strictly increasing over practical speeds.
    speeds = [0, 100, 200, 400, 800, 1600, 3200]
    factors = [scoring.speed_factor(speed) for speed in speeds]
    assert all(later > earlier for earlier, later in zip(factors, factors[1:]))

    # Score is bounded and can never go negative, even with wrong answers.
    everything_wrong = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["李四"])], total_cells=1, duration_ms=60000
    )
    assert everything_wrong["accuracy"] == 0.0
    assert everything_wrong["raw_score"] == 0.0
    assert everything_wrong["score"] == 0.0

    # Zero duration (no measurable speed) cannot produce a score.
    zero_duration = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["张三"])], total_cells=1, duration_ms=0
    )
    assert zero_duration["speed_cpm"] == 0
    assert zero_duration["weighted_speed_cpm"] == 0.0
    assert zero_duration["speed_factor"] == 0.0
    assert zero_duration["accuracy_factor"] == 1.0
    assert zero_duration["raw_score"] == 0.0


def test_thresholds_zero_the_effective_score_but_keep_the_ungated_raw_score():
    summary = {
        "raw_score": 2.7,
        "speed_cpm": 100,
        "accuracy": 0.9,
        "completion_rate": 0.8,
    }
    met = scoring.apply_thresholds(summary, 100, 0.9)
    assert met == {"thresholds_met": True, "score": 2.7, "raw_score": 2.7}
    assert scoring.apply_thresholds(summary, 101, 0.9)["score"] == 0
    assert scoring.apply_thresholds(summary, 100, 0.91)["score"] == 0
    missed = scoring.apply_thresholds(summary, 100, 0.91)
    assert missed["raw_score"] == 2.7
    assert missed["thresholds_met"] is False
    # Missing thresholds do not block when both are zero/unset.
    assert scoring.apply_thresholds(summary, 0, 0)["thresholds_met"] is True
    # The composite raw score is never negative, so a gated score is too.
    gated_zero = scoring.apply_thresholds(
        {"raw_score": 0.0, "speed_cpm": 0, "accuracy": 0.0}, 1, 0.9
    )
    assert gated_zero == {"thresholds_met": False, "score": 0, "raw_score": 0.0}
    # Completion is an independent hard gate, inclusive at the boundary.
    assert scoring.apply_thresholds(summary, 100, 0.9, 0.8)["thresholds_met"] is True
    missed_completion = scoring.apply_thresholds(summary, 100, 0.9, 0.81)
    assert missed_completion == {
        "thresholds_met": False,
        "score": 0,
        "raw_score": 2.7,
    }


def test_completion_rate_counts_non_whitespace_cells_out_of_all_cells():
    results = [
        scoring.evaluate(1, ["张三", "1250.50"], ["张三", "   "], 1000),
        scoring.evaluate(2, ["李四", "0.99"], ["", "0.99"], 1000),
    ]
    summary = scoring.summarize(results, total_cells=4, duration_ms=60000)
    assert summary["completed_cells"] == 2
    assert summary["completion_rate"] == 0.5
    assert summary["total_cells"] == 4
    assert scoring.summarize([], total_cells=0, duration_ms=60000)["completion_rate"] == 0.0
