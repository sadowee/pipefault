"""Checks that need only the pipeline's output."""

from __future__ import annotations

import math
import sys
from decimal import Decimal
from typing import Annotated, Literal, cast

import polars as pl
from pydantic import AfterValidator, Field, PlainValidator, model_validator

from pipefault.assertions.base import Assertion, CheckOutcome, missing_columns
from pipefault.dtypes import Scalar, TypeName, dtype_name, fit_values, kind_of
from pipefault.scenarios.base import Names


def _missing(columns: list[str]) -> CheckOutcome:
    return CheckOutcome.failed(f"missing columns: {', '.join(columns)}", missing_columns=columns)


class _ColumnCheck(Assertion):
    """A check over named columns of the output."""

    columns: Names

    @property
    def name(self) -> str:
        return f"{self.type}({', '.join(self.columns)})"

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        missing = missing_columns(output, self.columns)
        if missing:
            return _missing(missing)
        if output.is_empty():
            return CheckOutcome.skipped("the output has no rows")
        return self._check(output.select(self.columns))

    def _check(self, values: pl.DataFrame) -> CheckOutcome:
        raise NotImplementedError


class NotNull(_ColumnCheck):
    """No nulls in any of the columns."""

    type: Literal["not_null"] = "not_null"

    def _check(self, values: pl.DataFrame) -> CheckOutcome:
        counts = {s.name: s.null_count() for s in values.iter_columns() if s.null_count()}
        if not counts:
            return CheckOutcome.passed("no nulls")
        listed = ", ".join(f"{column} ({count})" for column, count in counts.items())
        return CheckOutcome.failed(
            f"null values: {listed}",
            null_columns=list(counts),
            **{f"nulls[{column}]": count for column, count in counts.items()},
        )


class Unique(_ColumnCheck):
    """No two rows share their values in the columns. Rows with a null there are ignored."""

    type: Literal["unique"] = "unique"

    def _check(self, values: pl.DataFrame) -> CheckOutcome:
        complete = values.drop_nulls()
        if complete.is_empty():
            return CheckOutcome.skipped("every row has a null in these columns")
        repeated = complete.filter(complete.is_duplicated())
        if repeated.is_empty():
            return CheckOutcome.passed("no duplicates")
        keys = repeated.unique().height
        return CheckOutcome.failed(
            f"{keys} duplicated key(s) across {repeated.height} rows",
            duplicated_keys=keys,
            duplicated_rows=repeated.height,
        )


class ColumnExists(_ColumnCheck):
    """Every column is there, with or without rows."""

    type: Literal["column_exists"] = "column_exists"

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        missing = missing_columns(output, self.columns)
        return _missing(missing) if missing else CheckOutcome.passed("all columns are present")


class RowCount(Assertion):
    """The number of rows is within the limits. Zero rows is a count like any other."""

    type: Literal["row_count"] = "row_count"
    min: Annotated[int, Field(strict=True, ge=1)] | None = None
    max: Annotated[int, Field(strict=True, ge=0)] | None = None

    @model_validator(mode="after")
    def _limits_make_sense(self) -> RowCount:
        _check_limits(self.min, self.max)
        return self

    @property
    def name(self) -> str:
        return self.type

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        rows = output.height
        if self.min is not None and rows < self.min:
            return CheckOutcome.failed(f"{rows} row(s), below the minimum", rows=rows)
        if self.max is not None and rows > self.max:
            return CheckOutcome.failed(f"{rows} row(s), above the maximum", rows=rows)
        return CheckOutcome.passed(f"{rows} row(s)", rows=rows)


def _check_limits(low: float | None, high: float | None) -> None:
    if low is None and high is None:
        raise ValueError("set 'min', 'max' or both")
    if low is not None and high is not None and low > high:
        raise ValueError("'min' must not be above 'max'")


class _ValueCheck(Assertion):
    """A check on each non-null value of one column."""

    column: str

    @property
    def name(self) -> str:
        return f"{self.type}({self.column})"

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        if self.column not in output.columns:
            return _missing([self.column])
        if output.is_empty():
            return CheckOutcome.skipped("the output has no rows")
        series = output[self.column]
        if series.dtype == pl.Null:
            return CheckOutcome.skipped("the column has only nulls")
        values = series.drop_nulls()
        outcome = self._check(values)
        if outcome is None:
            return CheckOutcome.failed(
                f"{self.column} is {dtype_name(series.dtype)}, which this check cannot compare"
            )
        return CheckOutcome.skipped("the column has only nulls") if values.is_empty() else outcome

    def _check(self, values: pl.Series) -> CheckOutcome | None:
        """Judge ``values``, or return None if their type is the wrong kind."""
        raise NotImplementedError


def _one_kind(values: tuple[Scalar, ...]) -> tuple[Scalar, ...]:
    if not values:
        raise ValueError("list at least one value")
    if len({kind_of(value) for value in values}) > 1:
        raise ValueError("use one kind of value: all text, all numbers or all true/false")
    if len(set(values)) < len(values):
        raise ValueError("each value may be listed only once")
    return values


class AllowedValues(_ValueCheck):
    """Every value is one of those listed."""

    type: Literal["allowed_values"] = "allowed_values"
    values: Annotated[tuple[Scalar, ...], AfterValidator(_one_kind)]

    def _check(self, values: pl.Series) -> CheckOutcome | None:
        allowed = fit_values(self.values, values.dtype)
        if allowed is None:
            return None
        if isinstance(values.dtype, pl.Categorical):
            # Polars 1.30 prints a warning when two series number their categories differently.
            values, allowed = values.cast(pl.String), allowed.cast(pl.String)
        bad = int((~values.is_in(allowed.implode())).sum())
        if not bad:
            return CheckOutcome.passed("only allowed values")
        return CheckOutcome.failed(
            f"{bad} row(s) in {self.column} hold a value that is not allowed", disallowed_rows=bad
        )


def _limit(value: object) -> int | float:
    # The range test also rejects NaN, infinity and integers too large to become a float.
    if type(value) in (int, float) and abs(value) <= sys.float_info.max:  # type: ignore[arg-type]
        return value  # type: ignore[return-value]
    raise ValueError("must be a finite number")


Limit = Annotated[int | float, PlainValidator(_limit)]


class NumericRange(_ValueCheck):
    """Every value is within the limits, which are inclusive. NaN is within none."""

    type: Literal["numeric_range"] = "numeric_range"
    min: Limit | None = None
    max: Limit | None = None

    @model_validator(mode="after")
    def _limits_make_sense(self) -> NumericRange:
        _check_limits(self.min, self.max)
        return self

    def _check(self, values: pl.Series) -> CheckOutcome | None:
        if not values.dtype.is_numeric():
            return None
        nan = 0
        if values.dtype.is_float():
            nan = int(values.is_nan().sum())
            values = values.filter(values.is_not_nan())
        below = 0 if self.min is None else _count_outside(values, self.min, below=True)
        above = 0 if self.max is None else _count_outside(values, self.max, below=False)
        if not (below or above or nan):
            return CheckOutcome.passed("all values are in range")
        return CheckOutcome.failed(
            f"{self.column}: {below} below the minimum, {above} above the maximum, {nan} NaN",
            below_min=below,
            above_max=above,
            nan=nan,
        )


def _count_outside(values: pl.Series, limit: int | float, *, below: bool) -> int:
    if values.dtype.is_float():
        # In the column's own type, so that 0.1 in a Float32 column is not above a limit of 0.1.
        bound = pl.Series([float(limit)]).cast(values.dtype)
        # A huge limit rounds to infinity in Float32, which an infinite value still passes.
        # A whole-number limit is exact, so if it was rounded past, the bound is outside too.
        rounded = bound.item()
        if below:
            outside = values <= bound if type(limit) is int and rounded < limit else values < bound
        else:
            outside = values >= bound if type(limit) is int and rounded > limit else values > bound
        return int((outside | (values == (-math.inf if below else math.inf))).sum())
    if values.dtype.is_integer():
        # Whole numbers compare exactly: a float limit would round them above 2**53.
        whole = math.ceil(limit) if below else math.floor(limit)
        if values.is_empty():
            return 0
        smallest, largest = cast("tuple[int, int]", (values.min(), values.max()))
        if smallest >= whole if below else largest <= whole:
            return 0
        if largest < whole if below else smallest > whole:
            return len(values)
        # Between two of the values, so the column's own type holds it.
        bound = pl.Series([whole], dtype=values.dtype)
        return int(((values < bound) if below else (values > bound)).sum())
    # shortcut: one Python comparison per Decimal value, as Polars overflows or rounds on some
    # limits; use a Polars expression if large Decimal columns prove slow.
    exact = Decimal(str(limit))
    return sum(value < exact if below else value > exact for value in values)


class SchemaMatches(Assertion):
    """The output has these columns, with these types."""

    type: Literal["schema_matches"] = "schema_matches"
    columns: Annotated[dict[str, TypeName], Field(min_length=1)]
    allow_extra: bool = False

    @property
    def name(self) -> str:
        return self.type

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        missing = missing_columns(output, self.columns)
        extra = [] if self.allow_extra else [c for c in output.columns if c not in self.columns]
        found = {c: dtype_name(t) for c, t in output.schema.items() if c in self.columns}
        changed = [c for c, name in found.items() if name != self.columns[c]]
        if not (missing or extra or changed):
            return CheckOutcome.passed("the schema matches")
        problems = [f"missing columns: {', '.join(missing)}"] if missing else []
        problems += [f"unexpected columns: {', '.join(extra)}"] if extra else []
        problems += [f"{c} is {found[c]}, expected {self.columns[c]}" for c in changed]
        return CheckOutcome.failed(
            "; ".join(problems),
            missing_columns=missing,
            extra_columns=extra,
            changed_dtype_columns=changed,
        )
