from datetime import datetime

import polars as pl
import pytest
from hypothesis import given
from hypothesis import strategies as st
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import sample_count, scenario_rng
from pipefault.scenarios.null_spike import NullSpike


def customers(rows: int = 100) -> pl.DataFrame:
    return pl.DataFrame(
        {"name": [f"c{i}" for i in range(rows)], "age": range(rows), "score": [1.5] * rows}
    )


def test_nulls_exactly_that_share_of_a_column() -> None:
    clean = customers()

    injection = NullSpike(columns=["age"], fraction=0.15).apply(clean, scenario_rng(42, "x"))

    assert injection.frame["age"].null_count() == 15
    kept = injection.frame["age"].is_not_null()
    assert_frame_equal(injection.frame.filter(kept), clean.filter(kept))
    assert_frame_equal(injection.frame.drop("age"), clean.drop("age"))
    assert injection.rows_affected == 15
    assert injection.columns_affected == ("age",)
    assert injection.summary == "Set 15 values to null in column 'age', changing 15 rows"


def test_existing_nulls_are_kept_and_not_counted() -> None:
    clean = pl.DataFrame({"v": [None] * 50 + list(range(100))})

    injection = NullSpike(columns=["v"], fraction=0.15).apply(clean, scenario_rng(42, "x"))

    assert injection.frame["v"].null_count() == 65
    assert injection.frame["v"].head(50).null_count() == 50
    assert injection.rows_affected == 15


def test_each_column_is_sampled_separately_and_rows_counted_once() -> None:
    clean = customers()

    injection = NullSpike(columns=["name", "age"], fraction=0.5).apply(clean, scenario_rng(3, "x"))

    name, age = injection.frame["name"].is_null(), injection.frame["age"].is_null()
    assert name.sum() == age.sum() == 50
    assert name.to_list() != age.to_list()
    assert injection.rows_affected == (name | age).sum()
    assert injection.columns_affected == ("name", "age")
    assert injection.summary == (
        f"Set 100 values to null in columns 'name', 'age', changing {injection.rows_affected} rows"
    )


def test_nan_is_a_value_not_a_null() -> None:
    clean = pl.DataFrame({"v": [float("nan")] * 4})

    injection = NullSpike(columns=["v"], fraction=1.0).apply(clean, scenario_rng(1, "x"))

    assert injection.frame["v"].null_count() == 4


@pytest.mark.parametrize(
    "values",
    [
        pl.Series("v", ["a", "b"]),
        pl.Series("v", [1, 2], dtype=pl.UInt8),
        pl.Series("v", [1.0, 2.0], dtype=pl.Float32),
        pl.Series(
            "v", [datetime(2026, 1, 1), datetime(2026, 1, 2)], dtype=pl.Datetime("ms", "UTC")
        ),
        pl.Series("v", [[1], []], dtype=pl.List(pl.Int32)),
        pl.Series("v", [{"a": 1}, {"a": None}], dtype=pl.Struct({"a": pl.Int16})),
        pl.Series("v", [[1, 2], [3, 4]], dtype=pl.Array(pl.Int64, 2)),
        pl.Series("v", ["a", "b"], dtype=pl.Categorical),
    ],
    ids=lambda s: str(s.dtype),
)
def test_dtypes_are_unchanged(values: pl.Series) -> None:
    clean = values.to_frame()

    injection = NullSpike(columns=["v"], fraction=0.5).apply(clean, scenario_rng(1, "x"))

    assert injection.frame.schema == clean.schema
    assert injection.frame["v"].null_count() == 1
    kept = injection.frame["v"].is_not_null()
    assert_frame_equal(injection.frame.filter(kept), clean.filter(kept))


def test_single_row() -> None:
    injection = NullSpike(columns=["age"], fraction=0.01).apply(customers(1), scenario_rng(1, "x"))

    assert injection.frame["age"].to_list() == [None]


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (customers(0), "has no rows"),
        (pl.DataFrame({"name": ["a"]}), "column 'age' is not in the input"),
        (
            pl.DataFrame({"age": [None, None]}, schema={"age": pl.Int64}),
            "column 'age' has no non-null values",
        ),
        (pl.DataFrame({"age": [None]}), "column 'age' has no non-null values"),
    ],
    ids=["empty", "missing", "all_null", "null_dtype"],
)
def test_rejects_input_it_cannot_change(frame: pl.DataFrame, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        NullSpike(columns=["age"], fraction=0.1).check_input(frame)


@pytest.mark.parametrize("columns", [[], ["a", "a"]], ids=["none", "repeated"])
def test_columns_must_be_named_once_each(columns: list[str]) -> None:
    with pytest.raises(ValidationError, match="columns"):
        NullSpike(columns=columns, fraction=0.1)


@given(
    values=st.lists(st.integers(-9, 9) | st.none(), max_size=30),
    fraction=st.floats(0, 1, exclude_min=True),
    seed=st.integers(0, 2**32),
)
def test_count_is_exact_or_the_input_is_rejected(
    values: list[int | None], fraction: float, seed: int
) -> None:
    clean = pl.DataFrame({"v": values}, schema={"v": pl.Int64})
    scenario = NullSpike(columns=["v"], fraction=fraction)
    present = len(values) - values.count(None)
    if present == 0:
        with pytest.raises(ConfigError):
            scenario.check_input(clean)
        return

    injection = scenario.apply(clean, scenario_rng(seed, scenario.id))

    expected = sample_count(fraction, present)
    assert injection.frame.height == clean.height
    assert injection.frame["v"].null_count() == values.count(None) + expected
    assert injection.rows_affected == expected
