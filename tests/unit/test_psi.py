import math
from typing import Any

import numpy as np
import polars as pl
import pytest
from numpy.typing import NDArray

from pipefault.detectors.base import Comparison, Outcome
from pipefault.detectors.binning import Bins, bin_counts, chance, psi
from pipefault.detectors.psi import PSI


def compare(reference: Any, current: Any, **settings: Any) -> Comparison:
    before, after = (pl.DataFrame({"x": pl.Series(v)}) for v in (reference, current))
    return PSI(columns=("x",), **settings).compare(before, after, "x")


def counts(*values: int) -> NDArray[np.int64]:
    return np.array(values, dtype=np.int64)


# With 0.5 added, the shares are 1/2, 1/2 and 161/202, 41/202, so PSI = 30/101 * ln(161/41).
BY_HAND = 30 / 101 * math.log(161 / 41)


def test_hand_calculated_counts() -> None:
    bins = Bins(counts(50, 50), counts(80, 20), "")

    value = psi(bins.reference, bins.current)
    statistic, p_value = chance(value, bins)

    assert value == pytest.approx(BY_HAND)
    assert value == pytest.approx(0.406287, abs=5e-7)
    assert statistic == pytest.approx(BY_HAND / (1 / 100 + 1 / 100))
    assert statistic == pytest.approx(20.3143, abs=5e-5)
    # One degree of freedom: the chi-square tail is erfc(sqrt(x / 2)).
    assert p_value == pytest.approx(math.erfc(math.sqrt(statistic / 2)))
    assert p_value == pytest.approx(6.57e-6, rel=1e-3)


def test_the_statistic_uses_both_sample_sizes() -> None:
    # 1/100 + 1/50 = 3/100.
    assert chance(0.3, Bins(counts(50, 50), counts(20, 30), ""))[0] == pytest.approx(10)


def test_swapping_the_samples_gives_the_same_value() -> None:
    assert psi(counts(80, 20), counts(50, 50)) == pytest.approx(BY_HAND)


def test_equal_counts_give_zero() -> None:
    assert psi(counts(3, 0, 9), counts(3, 0, 9)) == 0.0


def test_one_bin_is_never_drift_by_chance() -> None:
    assert chance(0.0, Bins(counts(10), counts(20), "")) == (0.0, 1.0)


def test_the_result_holds_the_hand_calculation() -> None:
    result = compare(["a"] * 50 + ["b"] * 50, ["a"] * 80 + ["b"] * 20)

    assert result.outcome is Outcome.DRIFT
    assert result.effect == pytest.approx(BY_HAND)
    assert result.statistic == pytest.approx(BY_HAND * 50)
    assert result.p_value == pytest.approx(6.57e-6, rel=1e-3)
    assert (result.reference_rows, result.current_rows) == (100, 100)
    assert result.message.startswith("PSI 0.406, above 0.2")


@pytest.mark.parametrize(
    ("rows", "rate", "warns"),
    [(50, 0.834, True), (100, 0.350, True), (200, 0.018, True), (500, 0.0, False)],
)
def test_the_false_alarm_rate_of_the_threshold(rows: int, rate: float, warns: bool) -> None:
    result = compare(range(rows), range(rows))

    assert result.false_alarm_rate == pytest.approx(rate, abs=5e-4 if warns else 1e-4)
    assert ("chance alone" in result.message) is warns


def test_a_constant_column_has_no_false_alarms() -> None:
    assert compare([1] * 100, [1] * 100).false_alarm_rate == 0.0


def test_a_large_difference_on_few_rows_is_not_enough_data() -> None:
    result = compare(["a"] * 10 + ["b"] * 10, ["a"] * 15 + ["b"] * 5)

    assert result.outcome is Outcome.NOT_ENOUGH_DATA


def test_defaults_and_column_types() -> None:
    check = PSI(columns=("x",))

    assert (check.type, check.threshold, check.bins) == ("psi", 0.2, 10)
    assert check.kinds == ("numbers", "text", "true/false")


def _normal(rng: np.random.Generator, rows: int) -> pl.Series:
    return pl.Series("x", rng.normal(size=rows))


def _spiked(rng: np.random.Generator, rows: int) -> pl.Series:
    """A third of the values are 0, in the middle of the others."""
    return pl.Series("x", rng.normal(size=rows) * (rng.random(rows) > 1 / 3))


def _barely_common(rng: np.random.Generator, rows: int) -> pl.Series:
    """Ten values hold about a tenth of the rows each, so chance decides which get their own bin."""
    return pl.Series(
        "x", np.where(rng.random(rows) < 0.9, rng.integers(9, size=rows), rng.random(rows))
    )


def _long_tailed(rng: np.random.Generator, rows: int) -> pl.Series:
    weights = 1 / np.arange(1, 31)
    return pl.Series("x", rng.choice(30, size=rows, p=weights / weights.sum())).cast(pl.String)


def _equal(rng: np.random.Generator, rows: int) -> pl.Series:
    return pl.Series("x", rng.integers(200, size=rows)).cast(pl.String)


@pytest.mark.parametrize(
    ("draw", "sizes"),
    [
        *(
            (d, s)
            for d in (_normal, _spiked, _barely_common, _long_tailed)
            for s in ((50, 50), (200, 200), (50, 1000))
        ),
        # At smaller sizes all 200 categories are rare, so nothing would be tested.
        (_equal, (2000, 2000)),
    ],
)
def test_small_p_values_are_rare_without_a_shift(draw: Any, sizes: tuple[int, int]) -> None:
    # The p-value of both binned detectors, without the cost of building 2,000 results.
    rng = np.random.default_rng(7)
    alarms = 0
    for _ in range(2000):
        bins = bin_counts(draw(rng, sizes[0]), draw(rng, sizes[1]), 10)
        alarms += chance(psi(bins.reference, bins.current), bins)[1] < 0.01

    assert alarms <= 40
