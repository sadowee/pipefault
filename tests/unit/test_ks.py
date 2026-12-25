import time
from dataclasses import astuple
from typing import Any

import numpy as np
import polars as pl
import pytest
from pydantic import ValidationError
from scipy import stats

from pipefault.detectors.base import Comparison, Outcome
from pipefault.detectors.ks import KS


def compare(reference: Any, current: Any, **settings: Any) -> Comparison:
    before, after = (pl.DataFrame({"x": pl.Series(v, strict=False)}) for v in (reference, current))
    return KS(columns=("x",), **settings).compare(before, after, "x")


@pytest.mark.parametrize(
    ("current", "distance", "p_value", "outcome"),
    [
        # No overlap: 2 of the C(10, 5) = 252 ways to split ten values are this extreme.
        ([6, 7, 8, 9, 10], 1.0, 2 / 252, Outcome.DRIFT),
        ([3, 4, 5, 6, 7], 0.4, 0.873, Outcome.NOT_ENOUGH_DATA),
        ([1, 2, 3, 4, 5], 0.0, 1.0, Outcome.NO_DRIFT),
    ],
)
def test_hand_calculated_samples(
    current: list[int], distance: float, p_value: float, outcome: Outcome
) -> None:
    result = compare([1, 2, 3, 4, 5], current)

    assert result.outcome is outcome
    assert result.effect == pytest.approx(distance)
    assert result.statistic == result.effect
    assert result.p_value == pytest.approx(p_value, abs=5e-4)
    assert (result.reference_rows, result.current_rows) == (5, 5)
    assert result.false_alarm_rate is None
    assert "same distribution" in result.method
    assert "left out" in result.method


def test_a_shifted_normal_gives_the_distance_of_the_closed_form() -> None:
    rng = np.random.default_rng(1)

    result = compare(rng.normal(size=20_000), rng.normal(0.5, size=20_000))

    # Largest gap between Φ(x) and Φ(x - 0.5), found at x = 0.25.
    assert result.effect == pytest.approx(2 * stats.norm.cdf(0.25) - 1, abs=0.02)
    assert result.outcome is Outcome.DRIFT


@pytest.mark.parametrize(
    ("sizes", "method"),
    [((1000, 1000), "exact"), ((1001, 1001), "asymp"), ((50, 1001), "asymp")],
)
def test_the_p_value_is_exact_up_to_1000_values(sizes: tuple[int, int], method: str) -> None:
    rng = np.random.default_rng(2)
    reference, current = rng.normal(size=sizes[0]), rng.normal(0.1, size=sizes[1])

    result = compare(reference, current)

    expected = stats.ks_2samp(reference, current, method=method).pvalue
    assert result.p_value == pytest.approx(expected, rel=1e-12)
    assert ("large-sample p-value" if method == "asymp" else "exact p-value") in result.method
    assert "ties can hide drift" in result.method


@pytest.mark.parametrize(
    ("n", "m"), [(50, 50), (1000, 1000), (999, 1000), (1001, 1001), (9999, 9999), (10000, 10000)]
)
@pytest.mark.parametrize("shift", [0.0, 0.1, 100.0])
def test_scipy_does_not_warn(n: int, m: int, shift: float) -> None:
    rng = np.random.default_rng(3)

    assert compare(rng.normal(size=n), rng.normal(shift, size=m)).p_value is not None


@pytest.mark.parametrize("rows", [50, 1000, 10000])
def test_heavily_tied_data(rows: int) -> None:
    rng = np.random.default_rng(4)

    result = compare(rng.integers(3, size=rows), rng.integers(3, size=rows))

    assert result.outcome is not Outcome.DRIFT


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), float("-inf")])
def test_missing_values_are_left_out_and_counted(missing: float | None) -> None:
    result = compare([1.0, 2, 3, 4, 5, missing, missing], [6.0, 7, 8, 9, 10, missing])

    assert result.effect == 1.0
    assert result.p_value == pytest.approx(2 / 252)
    assert (result.reference_rows, result.current_rows) == (7, 6)
    assert (result.reference_missing, result.current_missing) == (2, 1)


@pytest.mark.parametrize(
    ("reference", "current", "why", "missing"),
    [
        ([], [1.0], "the reference has no rows", (None, None)),
        ([1.0], [], "the input has no rows", (None, None)),
        ([None, None], [1.0], "column 'x' has no finite values in the reference", (2, 0)),
        ([1.0], [None, float("nan")], "column 'x' has no finite values in the input", (0, 2)),
    ],
)
def test_nothing_to_compare(
    reference: list[Any], current: list[Any], why: str, missing: tuple[int | None, int | None]
) -> None:
    before, after = (pl.Series("x", v, dtype=pl.Float64).to_frame() for v in (reference, current))

    result = KS(columns=("x",)).compare(before, after, "x")

    assert (result.outcome, result.message) == (Outcome.NOT_COMPARED, why)
    assert (result.reference_missing, result.current_missing) == missing
    assert result.effect is None


def test_one_row_is_not_enough_to_say() -> None:
    assert compare([1.0], [2.0]).outcome is Outcome.NOT_ENOUGH_DATA


def test_a_constant_column_against_itself() -> None:
    result = compare([7] * 100, [7] * 100)

    assert (result.outcome, result.effect, result.p_value) == (Outcome.NO_DRIFT, 0.0, 1.0)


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
    text = compare(["SECRET-7"], ["SECRET-7"])
    numbers = compare([987654.0, 987655.0, 987656.0], [987654.0, 987655.0, 987656.0])

    assert "SECRET-7" not in str(astuple(text))
    assert "98765" not in str(astuple(numbers))


@pytest.mark.parametrize("threshold", [0.0, -0.1])
def test_the_threshold_must_be_above_zero(threshold: float) -> None:
    with pytest.raises(ValidationError):
        KS(columns=("x",), threshold=threshold)


def test_defaults_and_column_types() -> None:
    check = KS(columns=("x",))

    assert (check.type, check.threshold, check.kinds) == ("ks", 0.1, ("numbers",))


def test_alpha_is_the_users() -> None:
    result = compare([1, 2, 3, 4, 5], [6, 7, 8, 9, 10], alpha=0.001)

    assert result.outcome is Outcome.NOT_ENOUGH_DATA


@pytest.mark.parametrize("zeros", [300, 400])
def test_rounding_does_not_decide_at_the_threshold(zeros: int) -> None:
    """As floats, 0.4 - 0.3 is above 0.1 and 0.5 - 0.4 is below it."""
    result = compare([0] * zeros + [1] * (1000 - zeros), [0] * (zeros + 100) + [1] * (900 - zeros))

    assert (result.outcome, result.effect) == (Outcome.NO_DRIFT, 0.1)
