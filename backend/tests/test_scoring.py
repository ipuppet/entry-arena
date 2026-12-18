"""Pure net-correct-work scoring rules.

score = 100 × (1 − e^(−net weighted units per minute / 800)).
Only fully correct cells contribute units; wrong, blank, and unfinished cells
contribute zero.  Thresholds are hard gates.
"""

from __future__ import annotations

import math

import pytest

from app.services import scoring


def test_evaluate_judges_cells_and_counts_only_correct_work():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    assert correct["chars"] == 5
    assert correct["weighted_units"] == 46  # 张三 28 + 001 18
    assert correct["fields_correct"] == [True, True]
    assert correct["fields_in_scope"] == [True, True]
    assert wrong["fields_correct"] == [True, False]
    assert wrong["fields_in_scope"] == [True, True]
    # The wrong "0.99" cell contributes no characters or units.
    assert wrong["chars"] == 2
    assert wrong["weighted_units"] == 28
    # Extra wrong typing is never productive work.
    assert scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])[
        "weighted_units"
    ] == 28


def test_summarize_scores_net_correct_work_on_zero_to_hundred_scale():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    summary = scoring.summarize([correct, wrong], total_cells=6, duration_ms=60000)
    assert summary["correct_cells"] == 3
    assert summary["wrong_cells"] == 1
    assert summary["counted_cells"] == 4
    assert summary["accuracy"] == 0.75
    assert summary["overall_accuracy"] == 0.5
    assert summary["total_cells"] == 6
    # 5 correct chars ("张三001") + 2 correct chars ("李四"); wrong/extra is 0.
    assert summary["total_chars"] == 7
    assert summary["speed_cpm"] == 7
    assert summary["weighted_units"] == 74
    assert summary["weighted_speed_cpm"] == 74.0
    assert summary["speed_factor"] == 0.0884
    assert summary["raw_score"] == 8.8
    assert summary["score"] == 8.8
    assert summary["raw_score"] == round(
        100 * scoring.speed_factor(summary["weighted_speed_cpm"]), 1
    )
    assert 0 <= summary["score"] <= 100

    empty = scoring.summarize([], total_cells=6)
    assert empty["raw_score"] == 0
    assert empty["score"] == 0
    assert empty["counted_cells"] == 0
    assert empty["correct_cells"] == 0
    assert empty["accuracy"] == 0.0
    assert empty["overall_accuracy"] == 0.0
    assert empty["speed_cpm"] == 0
    assert empty["weighted_speed_cpm"] == 0.0
    assert empty["speed_factor"] == 0.0


def test_attempt_scope_keeps_blank_gaps_in_scope_and_excludes_trailing_cells():
    gap = scoring.evaluate(1, ["张三", "001"], ["", "001"])
    assert gap["fields_correct"] == [False, True]
    assert gap["fields_in_scope"] == [True, True]
    assert gap["chars"] == 3
    assert gap["weighted_units"] == 18
    summary = scoring.summarize([gap], total_cells=2, duration_ms=60000)
    assert summary["accuracy"] == 0.5
    assert summary["overall_accuracy"] == 0.5
    assert summary["weighted_speed_cpm"] == 18.0
    assert summary["raw_score"] == 2.2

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
    assert summary["completion_rate"] == 0.5
    assert summary["weighted_speed_cpm"] == 28.0
    assert summary["speed_factor"] == 0.0344
    assert summary["raw_score"] == 3.4

    first = scoring.evaluate(1, ["张三"], ["错误"])
    second = scoring.evaluate(2, ["001"], ["001", ""])
    summary = scoring.summarize([first, second], total_cells=3, duration_ms=60000)
    assert summary["wrong_cells"] == 1
    assert summary["correct_cells"] == 1
    assert summary["counted_cells"] == 2
    assert summary["accuracy"] == 0.5
    assert summary["weighted_speed_cpm"] == 18.0
    assert summary["raw_score"] == 2.2

    blank_first = scoring.evaluate(1, ["张三"], [""])
    later = scoring.evaluate(2, ["001"], ["001"])
    scoped = scoring.mark_fields_in_scope([blank_first, later])
    assert scoped[0]["fields_in_scope"] == [True]
    assert scoped[1]["fields_in_scope"] == [True]
    summary = scoring.summarize(scoped, total_cells=2, duration_ms=60000)
    assert summary["wrong_cells"] == 1
    assert summary["correct_cells"] == 1
    assert summary["accuracy"] == 0.5
    assert summary["raw_score"] == 2.2

    untouched = scoring.evaluate(1, ["张三"], [""])
    assert untouched["fields_in_scope"] == [False]
    assert untouched["chars"] == 0
    summary = scoring.summarize([untouched], total_cells=1, duration_ms=60000)
    assert summary["counted_cells"] == 0
    assert summary["score"] == 0.0


def test_trailing_incomplete_correct_prefix_is_unscored_but_errors_are_wrong():
    # "00" is a correct start toward "001" but was not finished: it is ignored
    # just like an empty trailing cell.
    partial = scoring.evaluate(1, ["张三", "001"], ["张三", "00"])
    assert partial["fields_correct"] == [True, False]
    assert partial["fields_in_scope"] == [True, False]
    summary = scoring.summarize([partial], total_cells=2, duration_ms=60000)
    assert summary["counted_cells"] == 1
    assert summary["correct_cells"] == 1
    assert summary["wrong_cells"] == 0
    assert summary["completed_cells"] == 1
    assert summary["completion_rate"] == 0.5
    assert summary["accuracy"] == 1.0
    assert summary["weighted_speed_cpm"] == 28.0
    assert summary["raw_score"] == 3.4

    # An unfinished entry containing an error is not a prefix, so it remains
    # in scope and counts as wrong; whitespace similarly breaks correctness.
    for value in ("0a", "0 ", "000"):
        wrong = scoring.evaluate(1, ["张三", "001"], ["张三", value])
        assert wrong["fields_correct"] == [True, False]
        assert wrong["fields_in_scope"] == [True, True]
        result = scoring.summarize([wrong], total_cells=2, duration_ms=60000)
        assert result["counted_cells"] == 2
        assert result["correct_cells"] == 1
        assert result["wrong_cells"] == 1
        assert result["completed_cells"] == 2
        assert result["accuracy"] == 0.5

    only_wrong_partial = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["李"])], total_cells=1, duration_ms=60000
    )
    assert only_wrong_partial["counted_cells"] == 1
    assert only_wrong_partial["wrong_cells"] == 1
    assert only_wrong_partial["accuracy"] == 0.0
    assert only_wrong_partial["raw_score"] == 0.0

    # An incomplete prefix followed by later content is no longer trailing,
    # so it stays in scope and is judged by strict equality (wrong).
    followed = scoring.summarize(
        [
            scoring.evaluate(1, ["张三"], ["张"]),
            scoring.evaluate(2, ["001"], ["001"]),
        ],
        total_cells=2,
        duration_ms=60000,
    )
    assert followed["counted_cells"] == 2
    assert followed["correct_cells"] == 1
    assert followed["wrong_cells"] == 1
    assert followed["accuracy"] == 0.5
    assert followed["completion_rate"] == 1.0

    # A trailing prefix in a later row is ignored while the earlier completed
    # row remains counted.
    multi_row = scoring.summarize(
        [
            scoring.evaluate(1, ["张三"], ["张三"]),
            scoring.evaluate(2, ["李四"], ["李"]),
        ],
        total_cells=2,
        duration_ms=60000,
    )
    assert multi_row["counted_cells"] == 1
    assert multi_row["correct_cells"] == 1
    assert multi_row["wrong_cells"] == 0
    assert multi_row["completed_cells"] == 1
    assert multi_row["completion_rate"] == 0.5
    assert multi_row["accuracy"] == 1.0


def test_more_correct_work_at_the_same_duration_always_scores_higher():
    one = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["张三"])], total_cells=2, duration_ms=60000
    )
    two = scoring.summarize(
        [
            scoring.evaluate(1, ["张三"], ["张三"]),
            scoring.evaluate(2, ["李四"], ["李四"]),
        ],
        total_cells=2,
        duration_ms=60000,
    )
    assert one["weighted_speed_cpm"] == 28.0
    assert two["weighted_speed_cpm"] == 56.0
    assert one["raw_score"] < two["raw_score"]
    # The score difference comes from the amount of correct work at the same
    # duration.
    assert two["raw_score"] == round(100 * scoring.speed_factor(56.0), 1)
    assert one["completion_rate"] == 0.5
    assert two["completion_rate"] == 1.0
    # Replacing the second correct cell with a wrong one adds no productive
    # work, even though it fills the completion-rate denominator.
    replaced = scoring.summarize(
        [
            scoring.evaluate(1, ["张三"], ["张三"]),
            scoring.evaluate(2, ["李四"], ["王五"]),
        ],
        total_cells=2,
        duration_ms=60000,
    )
    assert replaced["completion_rate"] == two["completion_rate"]
    assert replaced["raw_score"] == one["raw_score"]


def test_implausibly_fast_attempt_gets_no_speed_credit():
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


def test_wrong_characters_never_earn_weight_units():
    substituted = scoring.evaluate(1, ["0000"], ["字字"])
    assert substituted["fields_correct"] == [False]
    assert substituted["chars"] == 0
    assert substituted["weighted_units"] == 0
    assert scoring.evaluate(1, ["0000"], ["字字字字"])["weighted_units"] == 0
    overlong_wrong = scoring.evaluate(1, ["张三", "001"], ["张" * 50, "001"])
    assert overlong_wrong["fields_correct"] == [False, True]
    assert overlong_wrong["chars"] == 3
    assert overlong_wrong["weighted_units"] == 18
    summary = scoring.summarize([overlong_wrong], total_cells=2, duration_ms=60000)
    assert summary["accuracy"] == 0.5
    assert summary["raw_score"] == 2.2
    assert summary["speed_cpm"] == 3
    assert summary["weighted_speed_cpm"] == 18.0


def test_character_weights_measure_correct_work_only():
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


def test_speed_factor_saturates_and_never_exceeds_one():
    assert scoring.speed_factor(0) == 0.0
    assert scoring.speed_factor(-10) == 0.0
    assert scoring.speed_factor(800) == pytest.approx(1 - math.exp(-1))
    assert scoring.speed_factor(1600) > scoring.speed_factor(800)
    assert scoring.speed_factor(800) == pytest.approx(0.6321, abs=1e-4)
    assert scoring.speed_factor(1_000_000) == pytest.approx(1.0)
    speeds = [0, 100, 200, 400, 800, 1600, 3200]
    factors = [scoring.speed_factor(speed) for speed in speeds]
    assert all(later > earlier for earlier, later in zip(factors, factors[1:]))

    everything_wrong = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["李四"])], total_cells=1, duration_ms=60000
    )
    assert everything_wrong["accuracy"] == 0.0
    assert everything_wrong["raw_score"] == 0.0
    assert everything_wrong["score"] == 0.0

    zero_duration = scoring.summarize(
        [scoring.evaluate(1, ["张三"], ["张三"])], total_cells=1, duration_ms=0
    )
    assert zero_duration["speed_cpm"] == 0
    assert zero_duration["weighted_speed_cpm"] == 0.0
    assert zero_duration["speed_factor"] == 0.0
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
    assert scoring.apply_thresholds(summary, 0, 0)["thresholds_met"] is True
    gated_zero = scoring.apply_thresholds(
        {"raw_score": 0.0, "speed_cpm": 0, "accuracy": 0.0}, 1, 0.9
    )
    assert gated_zero == {"thresholds_met": False, "score": 0, "raw_score": 0.0}
    assert scoring.apply_thresholds(summary, 100, 0.9, 0.8)["thresholds_met"] is True
    missed_completion = scoring.apply_thresholds(summary, 100, 0.9, 0.81)
    assert missed_completion == {
        "thresholds_met": False,
        "score": 0,
        "raw_score": 2.7,
    }
    assert scoring.apply_thresholds(
        {"raw_score": 50.0, "speed_cpm": 100, "accuracy": 1.0,
         "completion_rate": 1.0, "speed_plausible": False},
        0,
        0,
        0,
    )["score"] == 0


def test_completion_is_an_input_to_net_work_and_a_gate():
    results = [
        scoring.evaluate(1, ["张三", "1250.50"], ["张三", "   "], 1000),
        scoring.evaluate(2, ["李四", "0.99"], ["", "0.99"], 1000),
    ]
    summary = scoring.summarize(results, total_cells=4, duration_ms=60000)
    assert summary["completed_cells"] == 2
    assert summary["completion_rate"] == 0.5
    assert summary["total_cells"] == 4
    assert summary["accuracy"] == 0.5
    assert summary["overall_accuracy"] == 0.5
    assert summary["weighted_speed_cpm"] == 52.0
    assert summary["raw_score"] == round(100 * scoring.speed_factor(52.0), 1)
    assert scoring.summarize(
        [], total_cells=0, duration_ms=60000
    )["completion_rate"] == 0.0

    # Fully correct work at the same duration scores more than half-finished
    # work.  Filling the remaining cells with wrong content raises completion
    # but adds no productive work, so the score does not change.
    full = scoring.summarize(
        [
            scoring.evaluate(1, ["张三", "1250.50"], ["张三", "1250.50"]),
            scoring.evaluate(2, ["李四", "0.99"], ["李四", "0.99"]),
        ],
        total_cells=4,
        duration_ms=60000,
    )
    half_wrong = scoring.summarize(
        [
            scoring.evaluate(1, ["张三", "1250.50"], ["张三", "错误"]),
            scoring.evaluate(2, ["李四", "0.99"], ["错误", "0.99"]),
        ],
        total_cells=4,
        duration_ms=60000,
    )
    assert full["completion_rate"] == 1.0
    assert half_wrong["completion_rate"] == 1.0
    assert full["raw_score"] > half_wrong["raw_score"]
    assert half_wrong["raw_score"] == summary["raw_score"]
    assert summary["raw_score"] == round(100 * summary["speed_factor"], 1)

    empty = scoring.summarize(
        [scoring.evaluate(1, ["张三"], [""])], total_cells=1, duration_ms=60000
    )
    assert empty["completion_rate"] == 0.0
    assert empty["raw_score"] == 0.0
