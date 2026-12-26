"""The output under a fault must equal the output from clean input."""

from __future__ import annotations

from typing import Annotated, Any, Literal, NamedTuple

import polars as pl
from pydantic import Field

from pipefault.assertions.base import (
    Assertion,
    CheckOutcome,
    Detail,
    WrongRows,
    first_rows,
    missing_columns,
    python_values,
)
from pipefault.scenarios.base import Names, Scenario

Tolerance = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class _Matched(NamedTuple):
    """How the rows of two outputs pair up on their keys."""

    prefix: str
    left_index: str
    right_index: str
    missing: pl.DataFrame
    extra: pl.DataFrame
    repeated: pl.DataFrame
    pairs: pl.DataFrame
    matches: dict[str, pl.Series]
    """For each column that is not a key, which of the pairs agree."""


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
        if problem := self._column_problem(output, baseline):
            return problem
        if output.is_empty() and baseline.is_empty():
            return CheckOutcome.skipped("both outputs have no rows")
        return self._compare_rows(output, baseline)

    def wrong_rows(
        self, output: pl.DataFrame, baseline: pl.DataFrame, limit: int
    ) -> WrongRows | None:
        """One line for each value that differs, or for a key without one row on each side."""
        if self._column_problem(output, baseline):
            return None
        keys = list(self.keys)
        found = self._match_rows(output, baseline)
        position = f"{found.prefix}position"
        differs = pl.Series([False], dtype=pl.Boolean).new_from_index(0, found.pairs.height)
        for matches in found.matches.values():
            differs |= ~matches
        wrong = pl.concat(
            [
                pl.concat([found.missing, found.extra, found.repeated]).unique(),
                found.pairs.with_row_index(position).filter(differs),
            ],
            how="diagonal",
        )
        if wrong.is_empty():
            return None
        first = first_rows(wrong.select(*keys, position), limit)

        rows: list[list[tuple[Any, ...]]] = []
        for index in range(first.height):
            one = first[index : index + 1]
            key = [python_values(one[name])[0] for name in keys]
            pair = one[position][0]
            if pair is None:
                before, after = (
                    frame.join(one, on=keys, how="semi", nulls_equal=True).height
                    for frame in (baseline, output)
                )
                rows.append([(*key, "(number of rows)", before, after)])
                continue
            left, right = found.pairs.select(found.left_index, found.right_index).row(pair)
            rows.append(
                [
                    (
                        *key,
                        column,
                        *python_values(baseline[column][right : right + 1]),
                        *python_values(output[column][left : left + 1]),
                    )
                    for column, matches in found.matches.items()
                    if not matches[pair]
                ]
            )
        columns = [*keys, "column", "clean", "with fault"]
        return WrongRows(columns, rows, wrong.height, len(columns), compared=True)

    def _column_problem(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome | None:
        expected = dict.fromkeys([*baseline.columns, *self.keys])
        missing = missing_columns(output, expected)
        extra = [column for column in output.columns if column not in baseline.columns]
        if missing or extra:
            return _column_failure(missing_columns=missing, extra_columns=extra)
        changed = [c for c in baseline.columns if output.schema[c] != baseline.schema[c]]
        return _column_failure(changed_dtype_columns=changed) if changed else None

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

    def _match_rows(self, output: pl.DataFrame, baseline: pl.DataFrame) -> _Matched:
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
        matches = {
            column: self._matches(
                output[column].gather(pairs[left_index]),
                baseline[column].gather(pairs[right_index]),
            )
            for column in baseline.columns
            if column not in self.keys
        }
        return _Matched(prefix, left_index, right_index, missing, extra, repeated, pairs, matches)

    def _compare_rows(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:
        found = self._match_rows(output, baseline)
        differing = {
            column: count
            for column, matches in found.matches.items()
            if (count := matches.len() - int(matches.sum()))
        }
        problems: list[str] = []
        details: dict[str, Detail] = {}
        for label, rows in (
            ("missing", found.missing),
            ("extra", found.extra),
            ("duplicated", found.repeated),
        ):
            if rows.height:
                problems.append(f"{rows.height} {label} key(s)")
                details[f"{label}_keys"] = rows.height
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
