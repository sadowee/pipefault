from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError

from pipefault.assertions.base import Assertion, CheckOutcome
from pipefault.assertions.builtins import (
    AllowedValues,
    ColumnExists,
    NumericRange,
    RowCount,
    SchemaMatches,
)

NAN = float("nan")
INF = float("inf")


def run(check: Assertion, frame: pl.DataFrame) -> CheckOutcome:
    return check.evaluate(frame, pl.DataFrame())


def column(values: list[Any], dtype: Any = None) -> pl.DataFrame:
    return pl.DataFrame({"a": pl.Series(values, dtype=dtype, strict=False)})


def allowed(*values: Any) -> AllowedValues:
    return AllowedValues(column="a", values=list(values))


def in_range(low: Any = None, high: Any = None) -> NumericRange:
    return NumericRange(column="a", min=low, max=high)


def test_names() -> None:
    assert RowCount(min=1).name == "row_count"
    assert ColumnExists(columns=["a", "b"]).name == "column_exists(a, b)"
    assert AllowedValues(column="status", values=["x"]).name == "allowed_values(status)"
    assert NumericRange(column="amount", min=0).name == "numeric_range(amount)"
    assert SchemaMatches(columns={"a": "Int64"}).name == "schema_matches"


@pytest.mark.parametrize(
    ("limits", "state"),
    [
        ({"min": 3}, "passed"),
        ({"max": 3}, "passed"),
        ({"min": 3, "max": 3}, "passed"),
        ({"min": 4}, "failed"),
        ({"max": 2}, "failed"),
    ],
)
def test_row_count_limits_are_inclusive(limits: dict[str, int], state: str) -> None:
    outcome = run(RowCount(**limits), column([1, 2, 3]))

    assert outcome.state == state
    assert outcome.details == {"rows": 3}


def test_row_count_on_zero_rows_is_not_skipped() -> None:
    empty = column([], pl.Int64)

    assert run(RowCount(min=1), empty).state == "failed"
    assert run(RowCount(max=5), empty).state == "passed"
    assert run(RowCount(max=0), empty).state == "passed"


@pytest.mark.parametrize(
    "limits",
    [{}, {"min": 0}, {"max": -1}, {"min": 3, "max": 2}, {"min": True}, {"max": 2.0}, {"min": "1"}],
)
def test_row_count_rejects_bad_limits(limits: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RowCount(**limits)


def test_column_exists_passes_on_zero_rows() -> None:
    assert run(ColumnExists(columns=["a"]), column([])).state == "passed"


def test_column_exists_names_every_missing_column() -> None:
    outcome = run(ColumnExists(columns=["a", "b", "c"]), column([1]))

    assert outcome.state == "failed"
    assert outcome.details == {"missing_columns": ["b", "c"]}
    assert "b, c" in outcome.message


@pytest.mark.parametrize(
    "check", [AllowedValues(column="gone", values=[1]), NumericRange(column="gone", min=1)]
)
@pytest.mark.parametrize("frame", [column([1]), column([], pl.Int64)])
def test_value_check_on_a_missing_column_fails(check: Assertion, frame: pl.DataFrame) -> None:
    outcome = run(check, frame)

    assert outcome.state == "failed"
    assert outcome.details == {"missing_columns": ["gone"]}


@pytest.mark.parametrize("check", [allowed(1), in_range(0)])
@pytest.mark.parametrize(
    "frame",
    [
        column([], pl.Int64),
        column([], pl.String),
        column([None, None], pl.Int64),
        column([None, None], pl.Null),
    ],
)
def test_value_check_with_nothing_to_check(check: Assertion, frame: pl.DataFrame) -> None:
    assert run(check, frame).state == "skipped"


@pytest.mark.parametrize(
    ("values", "dtype", "permitted"),
    [
        (["x", "y", "z", None], pl.String, ["x", "y"]),
        (["x", "y", "z", None], pl.Categorical, ["x", "y"]),
        (["x", "y", "z", None], pl.Enum(["x", "y", "z"]), ["x", "y", "not-a-category"]),
        ([1, 2, 3, None], pl.Int64, [1, 2]),
        ([1, 2, 3, None], pl.UInt8, [1, 2, 300, -1, 1.5]),
        ([0.1, -0.0, NAN, None], pl.Float32, [0.1, 0]),
        ([Decimal("1.00"), Decimal("0.10"), Decimal("9.99")], pl.Decimal(10, 2), [1, 0.1]),
        ([True, True, False, None], pl.Boolean, [True]),
    ],
)
def test_allowed_values_counts_bad_rows(
    values: list[Any], dtype: Any, permitted: list[Any]
) -> None:
    outcome = run(allowed(*permitted), column(values, dtype))

    assert outcome.state == "failed"
    assert outcome.details == {"disallowed_rows": 1}


def test_allowed_values_passes_and_ignores_nulls() -> None:
    assert run(allowed("x"), column(["x", None])).state == "passed"


def test_allowed_values_on_decimals_too_small_for_a_value() -> None:
    prices = column([Decimal("1.15"), Decimal("4.35")], pl.Decimal(10, 2))

    assert run(allowed(1.15, 4.35, 1e9), prices).state == "passed"


def test_allowed_values_does_not_depend_on_how_categories_are_numbered(
    capfd: pytest.CaptureFixture[str],
) -> None:
    seen_in_another_order = pl.Series(["z", "y", "x"], dtype=pl.Categorical)

    frame = pl.DataFrame({"a": seen_in_another_order}).filter(pl.col("a") != "z")

    assert run(allowed("x", "y"), frame).state == "passed"
    assert capfd.readouterr().err == ""  # Polars 1.30 prints a warning when numbering differs


@pytest.mark.parametrize(
    ("permitted", "values", "dtype", "name"),
    [
        (1, ["1"], pl.String, "String"),
        ("2026-01-01", [date(2026, 1, 1)], pl.Date, "Date"),
        (1, [True], pl.Boolean, "Boolean"),
        (True, [1], pl.Int64, "Int64"),
    ],
)
def test_allowed_values_on_the_wrong_type(
    permitted: Any, values: list[Any], dtype: Any, name: str
) -> None:
    outcome = run(allowed(permitted), column(values, dtype))

    assert outcome.state == "failed"
    assert f"a is {name}" in outcome.message


@pytest.mark.parametrize(
    "values", [[], ["x", "x"], [1, 1.0], [1, "1"], [1, True], [0, False], [None], [NAN], [[1]]]
)
def test_allowed_values_rejects_bad_values(values: list[Any]) -> None:
    with pytest.raises(ValidationError):
        AllowedValues(column="a", values=values)


@pytest.mark.parametrize(
    ("values", "dtype", "limit"),
    [
        ([1], pl.Int64, 1),
        ([0.1], pl.Float32, 0.1),
        ([0.1], pl.Float64, 0.1),
        ([Decimal("0.10")], pl.Decimal(10, 2), 0.1),
    ],
)
def test_numeric_range_is_inclusive(values: list[Any], dtype: Any, limit: float) -> None:
    frame = column(values, dtype)

    assert run(in_range(low=limit), frame).state == "passed"
    assert run(in_range(limit, limit), frame).state == "passed"


@pytest.mark.parametrize(
    ("values", "dtype", "low", "high", "below", "above"),
    [
        ([1, 5, 9, None], pl.Int64, 2, 8, 1, 1),
        ([1.0, 5.0, 9.0], pl.Float64, 2, 8, 1, 1),
        ([Decimal("1.00"), Decimal("5.00"), Decimal("9.01")], pl.Decimal(10, 2), 2, 9, 1, 1),
        ([-INF, 0.0, INF], pl.Float64, -1, 1, 1, 1),
        ([-INF, INF], pl.Float32, -1e300, 1e300, 1, 1),
        ([2**53, 2**53 + 1], pl.Int64, None, 2**53, 0, 1),
        ([2**53, 2**53 + 1], pl.Int64, 2**53 + 1, None, 1, 0),
        ([2**53 + 1], pl.Int64, None, float(2**53), 0, 1),
        ([2**64 - 2, 2**64 - 1], pl.UInt64, None, 2**64 - 2, 0, 1),
        ([0, 255], pl.UInt8, -1, 300, 0, 0),
        ([0, 2**64 - 1], pl.UInt64, -1, 10**300, 0, 0),
        ([0, 1], pl.Int8, 0.5, 1e300, 1, 0),
        ([0, 1], pl.Int8, -1e300, 0.5, 0, 1),
        ([Decimal("1.00")], pl.Decimal(10, 2), -1e300, 10**300, 0, 0),
        ([-(2**127), 2**127 - 1], pl.Int128, 10**40, None, 2, 0),
        ([-(2**127), 2**127 - 1], pl.Int128, None, -1e300, 0, 2),
        # Not every float near 2**53 exists, so the limits must not be rounded to one.
        ([2.0**53, 2.0**53 + 2], pl.Float64, 2**53 + 1, None, 1, 0),
        ([2.0**53, 2.0**53 + 4], pl.Float64, None, 2**53 + 3, 0, 1),
        ([2.0**24, 2.0**24 + 2], pl.Float32, 2**24 + 1, 2**24 + 1, 1, 1),
    ],
)
def test_numeric_range_counts_each_side(
    values: list[Any], dtype: Any, low: Any, high: Any, below: int, above: int
) -> None:
    outcome = run(in_range(low, high), column(values, dtype))

    assert outcome.state == ("failed" if below or above else "passed")
    if below or above:
        assert outcome.details == {"below_min": below, "above_max": above, "nan": 0}


@pytest.mark.skipif(not hasattr(pl, "UInt128"), reason="this Polars has no UInt128")
def test_numeric_range_on_the_largest_whole_numbers() -> None:
    frame = pl.DataFrame({"a": [2**128 - 2, 5]}, schema={"a": pl.UInt128})

    assert run(in_range(high=100), frame).details["above_max"] == 1
    assert run(in_range(low=6), frame).details["below_min"] == 1


@pytest.mark.parametrize("limits", [{"low": 0}, {"high": 10}])
def test_numeric_range_fails_on_nan(limits: dict[str, int]) -> None:
    outcome = run(in_range(**limits), column([1.0, NAN, None]))

    assert outcome.state == "failed"
    assert outcome.details == {"below_min": 0, "above_max": 0, "nan": 1}


@pytest.mark.parametrize(
    ("values", "dtype", "name"),
    [
        (["5"], pl.String, "String"),
        ([True], pl.Boolean, "Boolean"),
        ([timedelta(1)], pl.Duration, "Duration"),
    ],
)
def test_numeric_range_on_the_wrong_type(values: list[Any], dtype: Any, name: str) -> None:
    outcome = run(in_range(0), column(values, dtype))

    assert outcome.state == "failed"
    assert f"a is {name}" in outcome.message


@pytest.mark.parametrize(
    "limits",
    [
        {},
        {"min": 2, "max": 1},
        {"min": True},
        {"max": "1"},
        {"min": NAN},
        {"max": INF},
        {"max": 10**400},
    ],
)
def test_numeric_range_rejects_bad_limits(limits: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        NumericRange(column="a", **limits)


def test_numeric_range_keeps_an_int_limit_an_int() -> None:
    assert type(in_range(2**53 + 1).min) is int


def test_schema_matches_ignores_column_order_on_zero_rows() -> None:
    frame = pl.DataFrame(schema={"a": pl.Int64, "b": pl.Datetime("ms", "UTC")})

    check = SchemaMatches(columns={"b": "Datetime", "a": "Int64"})

    assert run(check, frame).state == "passed"


def test_schema_matches_reports_everything_together() -> None:
    frame = pl.DataFrame({"amount": ["1"], "extra": [1]})

    outcome = run(SchemaMatches(columns={"amount": "Float64", "gone": "Int64"}), frame)

    assert outcome.state == "failed"
    assert outcome.details == {
        "missing_columns": ["gone"],
        "extra_columns": ["extra"],
        "changed_dtype_columns": ["amount"],
    }
    assert "amount is String, expected Float64" in outcome.message
    assert "gone" in outcome.message
    assert "extra" in outcome.message


def test_schema_matches_can_allow_extra_columns() -> None:
    frame = pl.DataFrame({"a": [1], "extra": [1]})

    check = SchemaMatches(columns={"a": "Int64"}, allow_extra=True)

    assert run(check, frame).state == "passed"


@pytest.mark.parametrize("columns", [{}, {"a": "Integer"}])
def test_schema_matches_rejects_bad_columns(columns: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        SchemaMatches(columns=columns)


AWKWARD = [
    column([[1]], pl.List(pl.Int64)),
    column([[1]], pl.Array(pl.Int64, 1)),
    pl.DataFrame({"a": [{"SECRET-7": "SECRET-7"}]}),
    column(["SECRET-7"], pl.Enum(["SECRET-7"])),
    column(["SECRET-7"], pl.Categorical),
    column(["SECRET-7"], pl.String),
    column([b"SECRET-7"], pl.Binary),
    column([None], pl.Null),
    column([Decimal("1.5")], pl.Decimal(38, 10)),
    column([date(2026, 1, 1)], pl.Date),
    column([datetime(2026, 1, 1)], pl.Datetime("ns", "UTC")),
    column([1], pl.Time),
    column([timedelta(1)], pl.Duration),
    column([1], pl.Int128),
    column([], pl.List(pl.String)),
    pl.DataFrame(),
]


@pytest.mark.parametrize("frame", AWKWARD)
@pytest.mark.parametrize(
    "check",
    [
        RowCount(min=2),
        ColumnExists(columns=["b"]),
        allowed("other"),
        allowed(424242),
        allowed(True),
        in_range(424242),
        SchemaMatches(columns={"a": "Boolean"}),
    ],
)
def test_any_output_is_judged_without_values(check: Assertion, frame: pl.DataFrame) -> None:
    outcome = run(check, frame)

    reported = f"{outcome.message}{outcome.details}"
    assert "SECRET-7" not in reported
    assert "424242" not in reported
