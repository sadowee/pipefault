"""Which rows a failed check points to."""

from typing import Any

import polars as pl
import pytest

from pipefault.assertions.base import Assertion, WrongRows
from pipefault.assertions.baseline import MatchesBaseline
from pipefault.assertions.builtins import (
    AllowedValues,
    ColumnExists,
    NotNull,
    NumericRange,
    RowCount,
    SchemaMatches,
    Unique,
)

CLEAN = pl.DataFrame({"id": ["a", "b", "c"], "n": [1, 2, 3], "x": [1.0, 2.0, 3.0]})
MATCHES = MatchesBaseline(keys=("id",))


def flat(found: WrongRows | None) -> list[tuple[Any, ...]]:
    assert found is not None
    return [line for row in found.rows for line in row]


def lines(assertion: Assertion, output: pl.DataFrame, limit: int = 10) -> list[tuple[Any, ...]]:
    found = assertion.wrong_rows(output, CLEAN, limit)
    return flat(found)


def test_matches_baseline_shows_each_value_that_differs() -> None:
    output = pl.DataFrame({"x": [3.0, 9.0, 1.0], "id": ["c", "b", "a"], "n": [3, 7, 1]})
    found = MATCHES.wrong_rows(output, CLEAN, 10)
    assert found is not None
    assert found.columns == ["id", "column", "clean", "with fault"]
    assert flat(found) == [("b", "n", 2, 7), ("b", "x", 2.0, 9.0)]
    assert (found.total, len(found.rows)) == (1, 1)


def test_matches_baseline_counts_missing_extra_and_repeated_rows() -> None:
    output = pl.DataFrame(
        {"id": [None, "b", "b", "c"], "n": [1, 2, 2, 3], "x": [1.0, 2.0, 2.0, 3.0]}
    )
    assert lines(MATCHES, output) == [
        (None, "(number of rows)", 0, 1),
        ("a", "(number of rows)", 1, 0),
        ("b", "(number of rows)", 1, 2),
    ]


def test_matches_baseline_obeys_its_tolerance() -> None:
    output = CLEAN.with_columns(x=pl.Series([1.01, 2.5, 3.0]))
    loose = MatchesBaseline(keys=("id",), absolute_tolerance=0.1)
    assert lines(loose, output) == [("b", "x", 2.0, 2.5)]


def test_the_limit_counts_rows_and_not_lines() -> None:
    output = CLEAN.with_columns(n=pl.col("n") + 1, x=pl.col("x") + 1)
    found = MATCHES.wrong_rows(output, CLEAN, 2)
    assert found is not None
    assert [line[:2] for line in flat(found)] == [("a", "n"), ("a", "x"), ("b", "n"), ("b", "x")]
    assert (found.total, len(found.rows)) == (3, 2)


@pytest.mark.parametrize("dtype", [pl.Datetime("ns"), pl.Datetime("ns", "Asia/Tokyo")])
def test_nanoseconds_are_not_lost(dtype: pl.DataType) -> None:
    times = pl.Series("t", [1, 2, 3]).cast(dtype)
    clean = pl.DataFrame(
        {"t": times, "seen": times, "took": pl.Series([1, 2, 3], dtype=pl.Duration("ns"))}
    )
    output = clean.with_columns(clean["seen", "took"].reverse()).filter(pl.Series([1, 1, 0]) == 1)

    found = flat(MatchesBaseline(keys=("t",)).wrong_rows(output, clean, 10))

    assert [line[1] for line in found] == ["seen", "took", "(number of rows)"]
    assert found[2][2:] == (1, 0)
    for line in found:
        assert line[2] != line[3]
        assert ":00:00.00000000" in line[0]


def test_a_time_zone_needs_no_data_from_the_computer() -> None:
    """Windows has none, and Python cannot make such a value without it."""
    when = pl.Series("id", [0]).cast(pl.Datetime("us", "Asia/Tokyo"))
    clean = pl.DataFrame({"id": when, "n": [1]})
    [line] = flat(MATCHES.wrong_rows(clean.with_columns(n=pl.col("n") + 1), clean, 10))
    assert line == ("1970-01-01 09:00:00.000000+09:00", "n", 1, 2)


def test_lists_are_shown_as_lists() -> None:
    clean = pl.DataFrame({"id": ["a"], "tags": [["x", "y"]]})
    output = pl.DataFrame({"id": ["a"], "tags": [["x", "z"]]})
    assert flat(MATCHES.wrong_rows(output, clean, 10)) == [("a", "tags", ["x", "y"], ["x", "z"])]


def test_unique_shows_each_repeated_key_and_how_often() -> None:
    output = pl.DataFrame({"times": ["b", "a", "b", None, None, "c", "a", "b"]})
    found = Unique(columns=("times",)).wrong_rows(output, CLEAN, 10)
    assert found is not None
    assert flat(found) == [("a", 2), ("b", 3)]
    assert found.columns == ["times", "rows"]


def test_not_null_shows_whole_rows_with_the_checked_columns_first() -> None:
    output = pl.DataFrame({"x": [2, 1, 3], "id": [None, None, "c"]})
    found = NotNull(columns=("id",)).wrong_rows(output, CLEAN, 10)
    assert found is not None
    assert (found.columns, flat(found)) == (["id", "x"], [(None, 1), (None, 2)])
    assert found.essential == 1


@pytest.mark.parametrize(
    ("assertion", "values", "wrong"),
    [
        (AllowedValues(column="v", values=("a",)), ["a", "z", None], ["z"]),
        (NumericRange(column="v", min=0, max=5), [-1, 0, 5, 6, None], [-1, 6]),
        (NumericRange(column="v", min=0), [0.5, -0.5, 7.0], [-0.5]),
        (NumericRange(column="v", max=5), [5.0, float("inf"), 5.5], [5.5, float("inf")]),
    ],
)
def test_value_checks_show_the_rows_that_break_them(
    assertion: Assertion, values: list[Any], wrong: list[Any]
) -> None:
    output = pl.DataFrame({"other": range(len(values)), "v": values}, strict=False)
    assert [line[0] for line in lines(assertion, output)] == wrong


def test_a_number_that_is_not_one_is_out_of_range() -> None:
    [(value, other)] = lines(
        NumericRange(column="v", min=0), pl.DataFrame({"v": [1.0, float("nan")], "o": [1, 2]})
    )
    assert (value != value, other) == (True, 2)


@pytest.mark.parametrize(
    ("assertion", "output"),
    [
        (RowCount(min=5), CLEAN),
        (ColumnExists(columns=("nope",)), CLEAN),
        (SchemaMatches(columns={"id": "Int64"}), CLEAN),
        (NotNull(columns=("nope",)), CLEAN),
        (Unique(columns=("nope",)), CLEAN),
        (NumericRange(column="nope", min=0), CLEAN),
        (NumericRange(column="id", min=0), CLEAN),
        (MATCHES, CLEAN.drop("x")),
        (MATCHES, CLEAN.with_columns(n=pl.col("n").cast(pl.String))),
    ],
)
def test_a_failure_that_is_not_about_rows_has_none(
    assertion: Assertion, output: pl.DataFrame
) -> None:
    assert assertion.evaluate(output, CLEAN).state == "failed"
    assert assertion.wrong_rows(output, CLEAN, 10) is None
