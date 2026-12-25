import subprocess
import sys
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError

from pipefault.detectors.base import Comparison, DriftCheck, Outcome, Sample, Threshold, decide
from pipefault.detectors.ks import KS
from pipefault.detectors.robust_zscore import RobustZScore


class Gap(DriftCheck):
    """The smallest possible detector."""

    type: str = "gap"
    threshold: Threshold = 0.5

    def _compare(self, *_: object) -> Comparison:
        return self._result(
            Sample(3, 0), Sample(3, 0), method="none", effect=1.0, statistic=1.0, p_value=0.001
        )


def frame(values: list[Any], dtype: Any = None) -> pl.DataFrame:
    return pl.DataFrame({"x": pl.Series(values, dtype=dtype)})


@pytest.mark.parametrize(
    ("effect", "p_value", "outcome"),
    [
        (0.19, 0.0001, Outcome.NO_DRIFT),
        (0.2, 0.0001, Outcome.NO_DRIFT),
        (0.21, 0.0099, Outcome.DRIFT),
        (0.21, 0.01, Outcome.NOT_ENOUGH_DATA),
        (0.21, 0.5, Outcome.NOT_ENOUGH_DATA),
    ],
)
def test_drift_needs_a_large_difference_that_chance_does_not_explain(
    effect: float, p_value: float, outcome: Outcome
) -> None:
    assert decide(effect, threshold=0.2, p_value=p_value, alpha=0.01) is outcome


@pytest.mark.parametrize(
    ("reference", "current"),
    [
        (frame([1, 2]), frame([1.5])),
        (frame(["a"]), frame(["a"], pl.Categorical)),
        (frame([True]), frame([False])),
    ],
)
def test_columns_of_the_same_kind_can_be_compared(
    reference: pl.DataFrame, current: pl.DataFrame
) -> None:
    assert Gap(columns=("x",)).problem(reference, current, "x") is None


@pytest.mark.parametrize(
    ("reference", "current", "why"),
    [
        (frame([1]).rename({"x": "y"}), frame([1]), "column 'x' is not in the reference"),
        (frame([1]), frame([1]).rename({"x": "y"}), "column 'x' is not in the input"),
        (frame([1]), frame(["1"]), "column 'x' is Int64 in the reference and String in the input"),
        (frame([None], pl.Date), frame([None], pl.Date), "column 'x' is Date, but gap needs"),
        (frame([None]), frame([1]), "column 'x' is Null, but gap needs"),
        (
            frame(["SECRET-7"], pl.Enum(["SECRET-7"])),
            frame([1]),
            "column 'x' is Enum in the reference and Int64 in the input",
        ),
    ],
)
def test_columns_that_cannot_be_compared(
    reference: pl.DataFrame, current: pl.DataFrame, why: str
) -> None:
    problem = Gap(columns=("x",)).problem(reference, current, "x")
    result = Gap(columns=("x",)).compare(reference, current, "x")

    assert problem is not None
    assert problem.startswith(why)
    assert (result.outcome, result.message) == (Outcome.NOT_COMPARED, problem)
    assert result.effect is None


def test_no_rows_cannot_be_compared() -> None:
    empty, some = frame([], pl.Int64), frame([1])

    for reference, current, side in ((empty, some, "reference"), (some, empty, "input")):
        result = Gap(columns=("x",)).compare(reference, current, "x")
        assert result.outcome is Outcome.NOT_COMPARED
        assert result.message == f"the {side} has no rows"


def test_the_message_states_the_decision_and_its_numbers() -> None:
    result = Gap(columns=("x",)).compare(frame([1]), frame([1]), "x")

    assert result.outcome is Outcome.DRIFT
    assert result.message == "gap 1, above 0.5; p 0.001; 3 and 3 rows"


@pytest.mark.parametrize(
    ("rate", "warning"),
    [
        (None, ""),
        (0.01, ""),
        (
            0.35,
            "; with this few rows for this many bins, chance alone puts it above 0.5 "
            "in about 35% of samples",
        ),
    ],
)
def test_a_threshold_that_chance_often_passes_is_pointed_out(
    rate: float | None, warning: str
) -> None:
    result = Gap(columns=("x",))._result(
        Sample(3, 1),
        Sample(4, 0),
        method="none",
        effect=0.1,
        statistic=1.0,
        p_value=0.9,
        false_alarm_rate=rate,
    )

    assert result.message == (
        f"gap 0.1, not above 0.5; p 0.9; 3 and 4 rows, 1 and 0 of them missing{warning}"
    )
    assert result.false_alarm_rate == rate


@pytest.mark.parametrize(
    "settings",
    [
        {"threshold": 0.0},
        {"threshold": float("inf")},
        {"alpha": 0.0},
        {"alpha": 1.0},
        {"columns": ()},
        {"columns": ("x", "x")},
        {"nope": 1},
    ],
)
def test_wrong_settings_are_refused(settings: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Gap(**({"columns": ("x",)} | settings))


def test_the_command_starts_without_scipy_stats() -> None:
    """It takes half a second to import, and only drift checks need it."""
    result = subprocess.run(
        [sys.executable, "-c", "import sys, pipefault.cli; sys.exit('scipy.stats' in sys.modules)"],
        check=False,
    )

    assert result.returncode == 0


@pytest.mark.parametrize("name", ["*", "^x$"])
def test_a_name_that_polars_reads_as_a_pattern_cannot_be_compared(name: str) -> None:
    values = frame([1.0]).rename({"x": name})

    result = KS(columns=(name,)).compare(values, values, name)

    assert result.outcome is Outcome.NOT_COMPARED
    assert "pattern" in result.message


def test_missing_values_that_were_not_counted_are_not_reported_as_zero() -> None:
    result = Gap(columns=("x",)).compare(frame([None], pl.Date), frame([None], pl.Date), "x")

    assert (result.reference_rows, result.reference_missing, result.current_missing) == (
        1,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("low", "dtype"), [(2**53, pl.Int64), (-(2**53) - 10, pl.Int64), (2**63, pl.UInt64)]
)
def test_whole_numbers_too_large_to_be_exact_are_not_compared(low: int, dtype: Any) -> None:
    """As Float64, neighbouring values would become equal."""
    large = frame([low, low + 1, low + 2], dtype)

    for reference, current in ((large, frame([1, 2])), (frame([1, 2]), large)):
        result = KS(columns=("x",)).compare(reference, current, "x")
        assert result.outcome is Outcome.NOT_COMPARED
        assert result.message == "column 'x' has whole numbers too large to compare exactly"


@pytest.mark.parametrize("swap", [False, True])
def test_the_same_numbers_in_float32_and_float64_are_equal(swap: bool) -> None:
    single = frame([0.1, 0.2, 0.7] * 50, pl.Float32)
    double = frame([0.1, 0.2, 0.7] * 50, pl.Float64)

    result = KS(columns=("x",)).compare(*((double, single) if swap else (single, double)), "x")

    assert (result.outcome, result.effect) == (Outcome.NO_DRIFT, 0.0)


@pytest.mark.parametrize("check", [KS, RobustZScore])
def test_a_threshold_that_nothing_can_reach_is_refused(check: Any) -> None:
    """5 for 5% would make the check pass for ever."""
    with pytest.raises(ValidationError):
        check(columns=("x",), threshold=1.0)
