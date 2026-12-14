"""Pure scoring rules."""

from __future__ import annotations

from app.services import scoring


def test_evaluate_and_summarize():
    correct = scoring.evaluate(1, ["张三", "001"], ["张三", "001"])
    wrong = scoring.evaluate(2, ["李四", "0.99"], ["李四", "1.00"])
    assert "is_correct" not in correct
    assert correct["chars"] == 5
    assert correct["fields_correct"] == [True, True]
    assert correct["field_points"] == [2.8, 1.8]
    assert correct["earned_points"] == [2.8, 1.8]
    assert correct["points"] == 4.6
    assert wrong["fields_correct"] == [True, False]
    assert wrong["field_points"] == [2.8, 2.4]
    assert wrong["earned_points"] == [2.8, 0]
    assert wrong["points"] == 2.8
    assert wrong["chars"] == 6

    # A partially-correct row is not a row-level result; its correct cell
    # still earns difficulty-weighted points.
    summary = scoring.summarize([correct, wrong], total_count=6, duration_ms=60000)
    assert summary["raw_score"] == 7.4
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


def test_thresholds_zero_the_effective_score():
    summary = {"raw_score": 2.7, "speed_cpm": 100, "accuracy": 0.9}
    assert scoring.apply_thresholds(summary, 100, 0.9)["score"] == 2.7
    assert scoring.apply_thresholds(summary, 101, 0.9)["score"] == 0
    assert scoring.apply_thresholds(summary, 100, 0.91)["score"] == 0
    missed = scoring.apply_thresholds(summary, 100, 0.91)
    assert missed["raw_score"] == 2.7
    assert missed["threshold_met"] is False
