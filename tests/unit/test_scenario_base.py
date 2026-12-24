import polars as pl
import pytest
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import require_columns, require_rows, sample_count, scenario_rng
from pipefault.scenarios.duplicates import DuplicateRows


@pytest.mark.parametrize(
    ("fraction", "total", "expected"),
    [
        (0.05, 500, 25),
        (0.145, 100, 15),  # a half, which binary floats would round down
        (0.125, 20, 3),  # a half, which banker's rounding would round down
        (0.001, 10, 1),  # never fewer than one
        (1.0, 7, 7),
    ],
)
def test_sample_count(fraction: float, total: int, expected: int) -> None:
    assert sample_count(fraction, total) == expected


def test_scenario_rng_depends_only_on_seed_and_id() -> None:
    first = scenario_rng(42, "duplicate_rows").integers(0, 1_000_000, 8).tolist()

    assert scenario_rng(42, "duplicate_rows").integers(0, 1_000_000, 8).tolist() == first
    assert scenario_rng(42, "null_spike").integers(0, 1_000_000, 8).tolist() != first
    assert scenario_rng(43, "duplicate_rows").integers(0, 1_000_000, 8).tolist() != first


def test_scenario_rng_is_pinned_across_processes() -> None:
    """Guards against anything process-specific, such as ``hash()``, entering the seed."""
    assert scenario_rng(42, "duplicate_rows").integers(0, 1_000_000, 3).tolist() == [
        318589,
        405753,
        933695,
    ]


def test_requirements_name_the_problem() -> None:
    with pytest.raises(ConfigError, match="'b' is not in the input"):
        require_columns(pl.DataFrame({"a": [1]}), ["a", "b"])
    with pytest.raises(ConfigError, match="has no rows"):
        require_rows(pl.DataFrame({"a": []}))


def test_id_defaults_to_the_type() -> None:
    assert DuplicateRows(fraction=0.1).id == "duplicate_rows"
    assert DuplicateRows(id="dupes", fraction=0.1).id == "dupes"


@pytest.mark.parametrize("fraction", [0, -0.1, 1.01, float("nan"), float("inf")])
def test_fraction_bounds(fraction: float) -> None:
    with pytest.raises(ValidationError):
        DuplicateRows(fraction=fraction)


def test_error_needs_expect_rejection() -> None:
    with pytest.raises(ValidationError, match="expect: rejection"):
        DuplicateRows(fraction=0.1, error="ValueError")
    assert DuplicateRows(fraction=0.1, expect="rejection", error="ValueError").error == "ValueError"
