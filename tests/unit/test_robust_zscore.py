import time
from dataclasses import astuple
from math import comb
from typing import Any

import numpy as np
import polars as pl
import pytest
from pydantic import ValidationError
from scipy import stats

from pipefault.detectors.base import Comparison, Outcome
from pipefault.detectors.robust_zscore import RobustZScore

# 1..100 has median 50.5 and median absolute deviation 25, so the limits are 50.5 +/- 129.73.
REFERENCE = [float(i) for i in range(1, 101)]
LOW, HIGH = 50.5 - 3.5 * 1.4826 * 25, 50.5 + 3.5 * 1.4826 * 25


def frame(values: Any) -> pl.DataFrame:
    return pl.DataFrame({"x": pl.Series(values, dtype=pl.Float64, strict=False)})


def compare(reference: Any, current: Any, **settings: Any) -> Comparison:
    return RobustZScore(columns=("x",), **settings).compare(frame(reference), frame(current), "x")


def with_outliers(count: int, value: float = 1000.0) -> list[float]:
    """100 values, of which ``count`` are ``value`` and the rest well inside the limits."""
    return REFERENCE[count:] + [value] * count


def test_more_outliers_than_the_reference_is_drift() -> None:
    result = compare(REFERENCE, with_outliers(10))

    assert result.outcome is Outcome.DRIFT
    assert result.effect == 0.1
    assert result.statistic == 10
    assert result.p_value == pytest.approx(comb(100, 10) / comb(200, 10), rel=1e-9)
    assert result.p_value == pytest.approx(0.000771, abs=5e-7)
    assert result.message.startswith("increase in outlier share 0.1, above 0.01")
    assert result.false_alarm_rate is None
    assert "same share of outliers" in result.method
    assert "3.5" in result.method
    assert "left out" in result.method


def test_an_increase_equal_to_the_threshold_is_no_drift() -> None:
    result = compare(REFERENCE, with_outliers(1))

    assert (result.outcome, result.effect) == (Outcome.NO_DRIFT, 0.01)


def test_rounding_does_not_lift_an_increase_above_the_threshold() -> None:
    # As floats, 7/100 - 6/100 is 0.010000000000000009.
    result = compare(with_outliers(6), with_outliers(7))

    assert (result.outcome, result.effect) == (Outcome.NO_DRIFT, 0.01)


@pytest.mark.parametrize(
    ("value", "outlier"),
    [(LOW - 0.01, True), (LOW + 0.01, False), (HIGH - 0.01, False), (HIGH + 0.01, True)],
)
def test_the_limits_are_on_both_sides(value: float, outlier: bool) -> None:
    assert compare(REFERENCE, with_outliers(10, value)).statistic == (10 if outlier else 0)


def test_a_smaller_cutoff_finds_more() -> None:
    assert compare(REFERENCE, with_outliers(10, 150.0), cutoff=2.0).statistic == 10


def test_a_fall_in_outliers_is_never_drift() -> None:
    reference = with_outliers(10)

    result = compare(reference, REFERENCE)

    assert result.outcome is Outcome.NO_DRIFT
    assert result.effect == -0.1
    assert result.p_value == 1.0


@pytest.mark.parametrize(("a", "b", "m"), [(0, 3, 40), (5, 9, 100), (10, 2, 250), (3, 3, 100)])
def test_the_p_value_is_fishers_one_sided_test(a: int, b: int, m: int) -> None:
    current = [1000.0] * b + [50.0] * (m - b)

    result = compare(with_outliers(a), current)

    table = [[b, m - b], [a, 100 - a]]
    expected = stats.fisher_exact(table, alternative="greater").pvalue
    assert result.p_value == pytest.approx(expected, rel=1e-9)
    assert result.effect == pytest.approx(b / m - a / 100)


def test_a_reference_with_no_spread_is_not_compared() -> None:
    result = compare([5.0] * 60 + [6.0, None], [5.0, None, None])

    assert result.outcome is Outcome.NOT_COMPARED
    assert result.message == (
        "column 'x' has a median absolute deviation of zero in the reference, "
        "so there is no spread to measure outliers by"
    )
    assert (result.reference_missing, result.current_missing) == (1, 2)


def test_a_constant_column_against_itself() -> None:
    assert compare([7.0] * 100, [7.0] * 100).outcome is Outcome.NOT_COMPARED


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), float("-inf")])
def test_missing_values_are_left_out_and_counted(missing: float | None) -> None:
    result = compare([*REFERENCE, missing, missing], [*with_outliers(10), missing])

    assert result.effect == 0.1
    assert result.p_value == pytest.approx(comb(100, 10) / comb(200, 10), rel=1e-9)
    assert (result.reference_rows, result.current_rows) == (102, 101)
    assert (result.reference_missing, result.current_missing) == (2, 1)


@pytest.mark.parametrize(
    ("reference", "current", "why", "missing"),
    [
        ([], [1.0], "the reference has no rows", (None, None)),
        ([1.0], [], "the input has no rows", (None, None)),
        ([None, None], [1.0], "column 'x' has no finite values in the reference", (2, 0)),
        (REFERENCE, [None, None], "column 'x' has no finite values in the input", (0, 2)),
    ],
)
def test_nothing_to_compare(
    reference: list[Any], current: list[Any], why: str, missing: tuple[int | None, int | None]
) -> None:
    result = compare(reference, current)

    assert (result.outcome, result.message) == (Outcome.NOT_COMPARED, why)
    assert (result.reference_missing, result.current_missing) == missing
    assert result.effect is None


def test_one_row() -> None:
    assert compare([1.0], [2.0]).outcome is Outcome.NOT_COMPARED
    result = compare(REFERENCE, [1000.0])
    # The one outlier is equally likely to be any of the 101 values.
    assert result.outcome is Outcome.DRIFT
    assert result.p_value == pytest.approx(1 / 101)


def test_very_different_sizes_are_quick() -> None:
    rng = np.random.default_rng(5)
    reference, current = rng.normal(size=1_000_000), rng.normal(size=50)

    started = time.perf_counter()
    result = compare(reference, current)

    assert time.perf_counter() - started < 2
    assert (result.reference_rows, result.current_rows) == (1_000_000, 50)


@pytest.mark.parametrize("draw", ["normal", "lognormal"])
@pytest.mark.parametrize("rows", [50, 500])
def test_false_alarms_are_rare_without_a_shift(draw: str, rows: int) -> None:
    rng = np.random.default_rng(6)
    pairs = getattr(rng, draw)(size=(2000, 2, rows))

    alarms = sum(compare(a, b).outcome is Outcome.DRIFT for a, b in pairs)

    assert alarms <= 0.02 * len(pairs)


def test_the_result_holds_no_data_values() -> None:
    check = RobustZScore(columns=("x",))
    words = pl.DataFrame({"x": ["SECRET-7"]})
    numbers = [987654.0, 987655.0, 987656.0]

    assert "SECRET-7" not in str(astuple(check.compare(words, words, "x")))
    assert "98765" not in str(astuple(compare(numbers, numbers)))


@pytest.mark.parametrize(
    "settings",
    [
        {"threshold": 0.0},
        {"cutoff": 0.0},
        {"cutoff": -1.0},
        {"cutoff": float("inf")},
    ],
)
def test_wrong_settings_are_refused(settings: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        RobustZScore(columns=("x",), **settings)


def test_defaults_and_column_types() -> None:
    check = RobustZScore(columns=("x",))

    assert (check.type, check.threshold, check.cutoff) == ("robust_zscore", 0.01, 3.5)
    assert check.kinds == ("numbers",)


def test_too_few_rows_to_show_the_increase_is_not_a_pass() -> None:
    """One outlier in 99 rows is already more than 1%, so none says little."""
    few = compare(REFERENCE, REFERENCE[:99])

    assert few.outcome is Outcome.NOT_COMPARED
    assert few.message == "99 values are too few to show an increase of 0.01 in the outlier share"
    assert compare(REFERENCE, REFERENCE).outcome is Outcome.NO_DRIFT
    assert compare(REFERENCE, REFERENCE[:99], threshold=0.02).outcome is Outcome.NO_DRIFT
