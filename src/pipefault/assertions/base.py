"""What every assertion shares."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal

import polars as pl
from pydantic import BaseModel, ConfigDict, model_validator

from pipefault.scenarios.base import Names, Scenario

Detail = int | float | list[str]


@dataclass(frozen=True)
class CheckOutcome:
    """What a check found. The runner decides what that means for the run."""

    state: Literal["passed", "failed", "skipped"]
    message: str
    """For people. Counts and column names only, never data values."""
    details: dict[str, Detail] = field(default_factory=dict)
    """For machines, under the same rule."""

    @classmethod
    def passed(cls, message: str, **details: Detail) -> CheckOutcome:
        return cls("passed", message, details)

    @classmethod
    def failed(cls, message: str, **details: Detail) -> CheckOutcome:
        return cls("failed", message, details)

    @classmethod
    def skipped(cls, message: str) -> CheckOutcome:
        """There was nothing to check, which is not the same as passing."""
        return cls("skipped", message)


@dataclass(frozen=True)
class WrongRows:
    """Some of the rows that break a check. They hold data values, so no report may include them."""

    columns: list[str]
    rows: list[list[tuple[Any, ...]]]
    """What to show for each row, which can take several lines."""
    total: int
    essential: int
    """How many of the columns, from the left, matter most where there is no room for all."""
    compared: bool = False
    """Whether the last two columns are a value before and after, so they must look different."""

    @classmethod
    def first(cls, rows: pl.DataFrame, limit: int, essential: int) -> WrongRows | None:
        """The first rows in the order of their values, so that every run shows the same ones."""
        if rows.is_empty():
            return None
        lines = zip(*(python_values(s) for s in first_rows(rows, limit)), strict=True)
        return cls(rows.columns, [[line] for line in lines], rows.height, essential)


def first_rows(rows: pl.DataFrame, limit: int) -> pl.DataFrame:
    with suppress(pl.exceptions.PolarsError):  # some types have no order
        rows = rows.sort(rows.columns)
    return rows.head(limit)


def python_values(values: pl.Series) -> list[Any]:
    """The values, as text where Python drops nanoseconds or may lack the time zone's data."""
    dtype = values.dtype
    if isinstance(dtype, pl.Duration) and dtype.time_unit == "ns":
        values = values.dt.to_string()
    elif dtype == pl.Time or (
        isinstance(dtype, pl.Datetime) and (dtype.time_unit == "ns" or dtype.time_zone)
    ):
        values = values.cast(pl.String)
    return values.to_list()


class Assertion(BaseModel):
    """A validated config entry that knows how to check the pipeline's output."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    blocking: bool = True
    scenarios: Names | None = None
    exclude_scenarios: Names | None = None

    @model_validator(mode="after")
    def _one_kind_of_scope(self) -> Assertion:
        if self.scenarios is not None and self.exclude_scenarios is not None:
            raise ValueError("use either 'scenarios' or 'exclude_scenarios', not both")
        return self

    @property
    def name(self) -> str:
        """How reports refer to this check, for example ``unique(customer_id)``."""
        raise NotImplementedError

    def applies_to(self, scenario: Scenario) -> bool:
        if self.scenarios is not None:
            return scenario.id in self.scenarios
        if self.exclude_scenarios is not None:
            return scenario.id not in self.exclude_scenarios
        return self.applies_by_default(scenario)

    def applies_by_default(self, scenario: Scenario) -> bool:  # noqa: ARG002
        return True

    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> CheckOutcome:
        """Check ``output``. ``baseline`` is the output from clean input."""
        raise NotImplementedError

    def wrong_rows(
        self,
        output: pl.DataFrame,  # noqa: ARG002
        baseline: pl.DataFrame,  # noqa: ARG002
        limit: int,  # noqa: ARG002
    ) -> WrongRows | None:
        """Up to ``limit`` rows that break this check, or None if it is not about rows."""
        return None


def missing_columns(frame: pl.DataFrame, columns: Iterable[str]) -> list[str]:
    return [column for column in columns if column not in frame.columns]
