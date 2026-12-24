"""Checks that need only the pipeline's output."""

from __future__ import annotations

from typing import Literal

import polars as pl

from pipefault.assertions.base import Assertion, CheckOutcome, missing_columns
from pipefault.scenarios.base import Names


class _ColumnCheck(Assertion):
    """A check over named columns of the output."""

    columns: Names

    @property
    def name(self) -> str:
        return f"{self.type}({', '.join(self.columns)})"

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:  # noqa: ARG002
        missing = missing_columns(output, self.columns)
        if missing:
            return CheckOutcome.failed(
                f"missing columns: {', '.join(missing)}", missing_columns=missing
            )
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
