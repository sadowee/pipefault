"""The output under a fault must equal the output from clean input."""

from __future__ import annotations

from typing import Annotated, Literal

import polars as pl
from pydantic import Field

from pipefault.assertions.base import Assertion, CheckOutcome, Detail, missing_columns
from pipefault.scenarios.base import Names, Scenario

Tolerance = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class MatchesBaseline(Assertion):
    """Match rows on ``keys`` and compare them, ignoring row and column order."""

    type: Literal["matches_baseline"] = "matches_baseline"
    keys: Names
    relative_tolerance: Annotated[Tolerance, Field(lt=1)] = 1e-9
    absolute_tolerance: Tolerance = 1e-9

    @property
    def name(self) -> str:
        return f"{self.type}({', '.join(self.keys)})"

    def applies_by_default(self, scenario: Scenario) -> bool:
        # The faults a correct pipeline should absorb completely.
        return scenario.type in ("duplicate_rows", "shuffle_rows")

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:
        expected = dict.fromkeys([*baseline.columns, *self.keys])
        missing = missing_columns(output, expected)
        extra = [column for column in output.columns if column not in baseline.columns]
        if missing or extra:
            return _column_failure(missing_columns=missing, extra_columns=extra)

        changed = [c for c in baseline.columns if output.schema[c] != baseline.schema[c]]
        if changed:
            return _column_failure(changed_dtype_columns=changed)

        if output.is_empty() and baseline.is_empty():
            return CheckOutcome.skipped("both outputs have no rows")
        return self._compare_rows(output, baseline)

    def baseline_problem(self, first: pl.DataFrame, second: pl.DataFrame) -> str | None:
        """Say why two runs on clean input cannot serve as a baseline, if they cannot."""
        if missing_columns(first, self.keys):
            return None  # evaluate reports this against the baseline itself
        repeated = self._repeated_keys(first).height
        if repeated:
            return (
                f"the clean output has {repeated} duplicate key(s) in "
                f"{', '.join(self.keys)}, so its rows cannot be matched"
            )
        outcome = self.evaluate(second, first)
        if outcome.state == "failed":
            return (
                f"the transformation gives different results on identical input: {outcome.message}"
            )
        return None

    def evaluate_baseline(self, second: pl.DataFrame, first: pl.DataFrame) -> CheckOutcome:
        """Check two runs on clean input against each other."""
        problem = self.baseline_problem(first, second)
        return CheckOutcome.failed(problem) if problem else self.evaluate(second, first)

    def _repeated_keys(self, frame: pl.DataFrame) -> pl.DataFrame:
        keys = frame.select(self.keys)
        return keys.filter(keys.is_duplicated()).unique()

    def _compare_rows(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:
        keys = list(self.keys)
        # Index names longer than every key cannot clash with one.
        prefix = "_" * max(len(key) for key in keys)
        left_index, right_index = f"{prefix}output", f"{prefix}baseline"
        left = output.select(keys).with_row_index(left_index)
        right = baseline.select(keys).with_row_index(right_index)

        missing = right.join(left, on=keys, how="anti", nulls_equal=True).select(keys).unique()
        extra = left.join(right, on=keys, how="anti", nulls_equal=True).select(keys).unique()
        repeated = pl.concat([self._repeated_keys(output), self._repeated_keys(baseline)]).unique()

        # A repeated key has no one row to compare with, and joining it could multiply rows.
        pairs = left.join(repeated, on=keys, how="anti", nulls_equal=True).join(
            right.join(repeated, on=keys, how="anti", nulls_equal=True),
            on=keys,
            how="inner",
            nulls_equal=True,
        )
        differing: dict[str, int] = {}
        for column in baseline.columns:
            if column in self.keys:
                continue
            matches = self._matches(
                output[column].gather(pairs[left_index]),
                baseline[column].gather(pairs[right_index]),
            )
            count = matches.len() - int(matches.sum())
            if count:
                differing[column] = count

        problems: list[str] = []
        details: dict[str, Detail] = {}
        for label, found in (("missing", missing), ("extra", extra), ("duplicated", repeated)):
            if found.height:
                problems.append(f"{found.height} {label} key(s)")
                details[f"{label}_keys"] = found.height
        if differing:
            listed = ", ".join(f"{column} ({count} rows)" for column, count in differing.items())
            problems.append(f"values differ in {listed}")
            details["differing_columns"] = list(differing)
            details.update({f"differing_rows[{c}]": count for c, count in differing.items()})

        if problems:
            return CheckOutcome.failed("; ".join(problems), **details)
        return CheckOutcome.passed("matches the output from clean input")

    def _matches(self, actual: pl.Series, expected: pl.Series) -> pl.Series:
        equal = actual.eq_missing(expected)
        if not actual.dtype.is_float():
            return equal
        a, b = pl.col("a"), pl.col("b")
        bound = pl.max_horizontal(
            pl.lit(self.absolute_tolerance),
            self.relative_tolerance * pl.max_horizontal(a.abs(), b.abs()),
        )
        # Finite only: infinity is within "relative * infinity" of everything.
        close = a.is_finite() & b.is_finite() & ((a - b).abs() <= bound)
        values = pl.DataFrame({"a": actual, "b": expected}).cast(pl.Float64)
        return equal | values.select(close.fill_null(value=False)).to_series()


def _column_failure(**columns: list[str]) -> CheckOutcome:
    found = {kind: names for kind, names in columns.items() if names}
    message = "; ".join(
        f"{kind.replace('_', ' ')}: {', '.join(names)}" for kind, names in found.items()
    )
    return CheckOutcome.failed(message, **found)
