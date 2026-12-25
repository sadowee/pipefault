from typing import Any

import numpy as np
import polars as pl
import pytest
from pydantic import ValidationError
from scipy.spatial import distance

from pipefault.detectors.base import Comparison, Outcome
from pipefault.detectors.jensen_shannon import JensenShannon
from pipefault.detectors.psi import PSI


def frame(counts: list[int]) -> pl.DataFrame:
    """Category i repeated counts[i] times."""
    values = np.repeat(np.arange(len(counts)), counts)
    return pl.DataFrame({"x": pl.Series(values).cast(pl.String)})


def compare(reference: list[int], current: list[int], **settings: Any) -> Comparison:
    check = JensenShannon(columns=("x",), **settings)
    return check.compare(frame(reference), frame(current), "x")


@pytest.mark.parametrize(
    ("reference", "current", "bits", "outcome"),
    [
        ([50, 50], [100, 0], 0.311278, Outcome.DRIFT),
        ([50, 50], [80, 20], 0.073104, Outcome.DRIFT),
        ([100, 0], [0, 100], 1.0, Outcome.DRIFT),
        ([50, 50], [50, 50], 0.0, Outcome.NO_DRIFT),
    ],
)
def test_hand_calculated_counts(
    reference: list[int], current: list[int], bits: float, outcome: Outcome
) -> None:
    result = compare(reference, current)

    assert result.outcome is outcome
    assert result.effect == pytest.approx(bits, abs=5e-7)
    assert result.false_alarm_rate is None


def test_it_agrees_with_scipy_on_random_pairs() -> None:
    rng = np.random.default_rng(8)
    for _ in range(50):
        # At least 10 rows a category, so that nothing is pooled.
        reference, current = rng.integers(10, 200, size=(2, int(rng.integers(2, 8)))).tolist()

        result = compare(reference, current)

        assert result.effect == pytest.approx(
            distance.jensenshannon(reference, current, base=2) ** 2, abs=1e-12
        )


def test_shares_that_barely_differ_are_not_below_zero() -> None:
    result = compare([100_000, 100_001], [100_001, 100_002])

    assert result.effect is not None
    assert 0 <= result.effect < 1e-9


def test_the_statistic_and_p_value_are_those_of_psi() -> None:
    result = compare([50, 50], [80, 20])
    other = PSI(columns=("x",)).compare(frame([50, 50]), frame([80, 20]), "x")

    assert (result.statistic, result.p_value) == (other.statistic, other.p_value)
    assert result.message.startswith("Jensen-Shannon divergence 0.0731, above 0.04")


def test_defaults_and_column_types() -> None:
    check = JensenShannon(columns=("x",))

    assert (check.type, check.threshold, check.bins) == ("jensen_shannon", 0.04, 10)
    assert check.kinds == ("numbers", "text", "true/false")


def test_a_threshold_that_nothing_can_reach_is_refused() -> None:
    with pytest.raises(ValidationError):
        JensenShannon(columns=("x",), threshold=1.0)
