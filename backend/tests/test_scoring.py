"""Pure scoring rules."""

from __future__ import annotations

from app.services import scoring


def test_evaluate_and_summarize_penalizes_wrong_cells():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    assert "is_correct" not in correct
    assert correct["chars"] == 5
    assert correct["fields_correct"] == [True, True]
    assert correct["fields_scored"] == [True, True]
    assert correct["field_points"] == [2.8, 1.8]
    assert correct["earned_points"] == [2.8, 1.8]
    assert correct["points"] == 4.6
    assert wrong["fields_correct"] == [True, False]
    assert wrong["fields_scored"] == [True, True]
    assert wrong["field_points"] == [2.8, 2.4]
    # The wrong cell deducts the same weighted value as its correct value.
    assert wrong["earned_points"] == [2.8, -2.4]
    assert wrong["points"] == 0.4
    assert wrong["chars"] == 6

    # A partially-correct row is not a row-level result; its correct cell
    # earns points and its wrong cell deducts its own difficulty weight.
    summary = scoring.summarize([correct, wrong], total_count=6, duration_ms=60000)
    assert summary["raw_score"] == 5.0
    assert summary["correct_count"] == 3
    assert summary["wrong_count"] == 1
    assert summary["answered_count"] == 4
    assert summary["accuracy"] == 0.75
    assert summary["total_count"] == 6
    assert summary["total_chars"] == 11
    assert summary["speed_cpm"] == 11
    empty = scoring.summarize([], total_count=6)
    assert empty["raw_score"] == 0
    assert empty["answered_count"] == 0
    assert empty["correct_count"] == 0
    assert empty["accuracy"] == 0.0
    assert empty["speed_cpm"] == 0


def test_blank_in_scope_deducts_and_trailing_unfinished_cells_are_zero():
    # A blank before the last entered cell is in scope and deducts its value.
    gap = scoring.evaluate(1, ["张三", "001"], ["", "001"])
    assert gap["fields_correct"] == [False, True]
    assert gap["fields_scored"] == [True, True]
    assert gap["earned_points"] == [-2.8, 1.8]
    assert gap["points"] == -1.0

    # Blank cells after the last non-whitespace input are unfinished: no
    # deduction, no earning, and not part of the accuracy denominator.
    trailing = scoring.evaluate(1, ["张三", "001"], ["张三", ""])
    assert trailing["fields_correct"] == [True, False]
    assert trailing["fields_scored"] == [True, False]
    assert trailing["earned_points"] == [2.8, 0]
    assert trailing["points"] == 2.8
    whitespace_tail = scoring.evaluate(1, ["张三", "001"], ["张三", "   "])
    assert whitespace_tail["fields_scored"] == [True, False]
    assert whitespace_tail["earned_points"] == [2.8, 0]

    summary = scoring.summarize([trailing], total_count=2)
    assert summary["correct_count"] == 1
    assert summary["wrong_count"] == 0
    assert summary["answered_count"] == 1
    assert summary["accuracy"] == 1.0
    assert summary["raw_score"] == 2.8

    # The rest of a partially filled row is unfinished, but earlier rows stay
    # in scope in full.  Wrong entries can make the overall score negative.
    first = scoring.evaluate(1, ["张三"], ["错误"])
    second = scoring.evaluate(2, ["001"], ["001", ""])
    summary = scoring.summarize([first, second], total_count=3)
    assert first["earned_points"] == [-2.8]
    assert summary["wrong_count"] == 1
    assert summary["correct_count"] == 1
    assert summary["answered_count"] == 2
    assert summary["accuracy"] == 0.5
    assert summary["raw_score"] == -1.0

    # A blank row before a later entered row is a blank in scope and deducts.
    blank_first = scoring.evaluate(1, ["张三"], [""])
    later = scoring.evaluate(2, ["001"], ["001"])
    scoped = scoring.apply_attempt_scope([blank_first, later])
    assert scoped[0]["fields_scored"] == [True]
    assert scoped[0]["earned_points"] == [-2.8]
    summary = scoring.summarize(scoped, total_count=2)
    assert summary["wrong_count"] == 1
    assert summary["correct_count"] == 1
    assert summary["accuracy"] == 0.5
    assert summary["raw_score"] == -1.0

    # No entered content at all means everything is unfinished, never billed.
    untouched = scoring.evaluate(1, ["张三"], [""])
    assert untouched["fields_scored"] == [False]
    assert untouched["earned_points"] == [0]
    assert scoring.summarize([untouched], total_count=1)["raw_score"] == 0


def test_cell_points_are_weighted_by_character_difficulty():
    # CJK characters are worth more than easy numeric/punctuation input.
    assert scoring.cell_points("张三") == 2.8
    assert scoring.cell_points("001") == 1.8
    assert scoring.cell_points("1250.50") == 4.2
    assert scoring.cell_points("11010119900307651X") == 11.1
    assert scoring.cell_points("12 34") == 2.4
    assert scoring.cell_points("   ") == 0
    # Case and symbol handling follows Unicode categories.
    assert scoring.cell_points("Abc") == 2.3
    assert scoring.cell_points("A-1") == 2.1
    assert scoring.cell_points("¥100") == 2.7
    assert scoring.cell_points("１２３") == 1.8
    assert scoring.cell_points("あ") == 1.4


def test_thresholds_zero_the_effective_score_and_allow_negative_raw():
    summary = {"raw_score": 2.7, "speed_cpm": 100, "accuracy": 0.9}
    assert scoring.apply_thresholds(summary, 100, 0.9)["score"] == 2.7
    assert scoring.apply_thresholds(summary, 101, 0.9)["score"] == 0
    assert scoring.apply_thresholds(summary, 100, 0.91)["score"] == 0
    missed = scoring.apply_thresholds(summary, 100, 0.91)
    assert missed["raw_score"] == 2.7
    assert missed["threshold_met"] is False
    negative = {"raw_score": -3.5, "speed_cpm": 100, "accuracy": 0.9}
    assert scoring.apply_thresholds(negative, 100, 0.9)["score"] == -3.5
    assert scoring.apply_thresholds(negative, 101, 0.9)["score"] == 0
