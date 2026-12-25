"""Expected values are worked out by hand."""

import pytest

from benchmarks.metrics import Confusion, latency, median_latency, wilson


def test_confusion_matrix_by_hand() -> None:
    found = Confusion(true_positive=8, false_positive=2, true_negative=88, false_negative=2)
    assert found.precision == pytest.approx(0.8)
    assert found.recall == pytest.approx(0.8)
    assert found.f1 == pytest.approx(0.8)
    assert found.false_positive_rate == pytest.approx(2 / 90)


def test_no_alarms_leaves_precision_undefined() -> None:
    silent = Confusion(true_positive=0, false_positive=0, true_negative=10, false_negative=10)
    assert silent.precision is None
    assert silent.f1 is None
    assert silent.recall == 0
    assert silent.false_positive_rate == 0


def test_only_false_alarms_gives_zero_not_undefined() -> None:
    wrong = Confusion(true_positive=0, false_positive=5, true_negative=5, false_negative=10)
    assert wrong.precision == 0
    assert wrong.f1 == 0


@pytest.mark.parametrize(
    ("successes", "low", "high"), [(0, 0.0, 0.2775), (5, 0.2366, 0.7634), (10, 0.7225, 1.0)]
)
def test_wilson_interval(successes: int, low: float, high: float) -> None:
    found = wilson(successes, 10)
    assert found == pytest.approx((low, high), abs=5e-5)
    assert 0 <= found[0] <= found[1] <= 1


def batches(*alarms: int, total: int = 30) -> list[bool]:
    return [number in alarms for number in range(1, total + 1)]


def test_latency_counts_from_the_change_and_notes_the_early_alarm() -> None:
    assert latency(batches(3, 13), change_at=11) == (3, True)


def test_an_alarm_in_the_first_changed_batch_has_latency_one() -> None:
    assert latency(batches(11), change_at=11) == (1, False)


def test_no_alarm_after_the_change_is_never_detected() -> None:
    assert latency(batches(10), change_at=11) == (None, True)


def test_median_ranks_never_detected_above_every_number() -> None:
    assert median_latency([1, 2, None]) == 2
    assert median_latency([1, 3, 4, None]) == 3.5
    assert median_latency([1, None, None]) is None
    assert median_latency([1, 2, None, None]) is None
