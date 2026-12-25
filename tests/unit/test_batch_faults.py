import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import scenario_rng
from pipefault.scenarios.batch import EmptyBatch, TruncatedBatch


def numbers(rows: int) -> pl.DataFrame:
    return pl.DataFrame({"v": range(rows)}, schema={"v": pl.Int64})


def test_empty_batch_keeps_only_the_schema() -> None:
    injection = EmptyBatch().apply(numbers(3), scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, numbers(0))
    assert injection.rows_affected == 3
    assert injection.columns_affected == ()
    assert injection.summary == "Removed all 3 rows"


def test_truncated_batch_keeps_the_first_rows_in_order() -> None:
    scenario = TruncatedBatch(keep_fraction=0.4)
    scenario.check_input(numbers(100))

    injection = scenario.apply(numbers(100), scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, numbers(40))
    assert injection.rows_affected == 60
    assert injection.columns_affected == ()
    assert injection.summary == "Kept the first 40 of 100 rows"


@pytest.mark.parametrize(
    ("scenario", "rows", "message"),
    [
        (EmptyBatch(), 0, "has no rows"),
        (TruncatedBatch(keep_fraction=0.5), 0, "has no rows"),
        (TruncatedBatch(keep_fraction=0.99), 10, "keeps all 10 rows"),
        (TruncatedBatch(keep_fraction=0.01), 1, "keeps all 1 rows"),
    ],
)
def test_rejects_input_it_cannot_change(
    scenario: EmptyBatch | TruncatedBatch, rows: int, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        scenario.check_input(numbers(rows))


@pytest.mark.parametrize("keep_fraction", [0, 1, 0.0, 1.0, float("nan"), "0.5", True])
def test_keep_fraction_is_strictly_between_0_and_1(keep_fraction: object) -> None:
    with pytest.raises(ValidationError, match="keep_fraction"):
        TruncatedBatch.model_validate({"keep_fraction": keep_fraction})
