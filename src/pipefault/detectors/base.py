"""What every detector shares: its settings, its result and the rule that decides."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, ClassVar

import polars as pl
from pydantic import BaseModel, ConfigDict, Field

from pipefault.dtypes import dtype_name
from pipefault.errors import ConfigError
from pipefault.scenarios.base import Names, require_columns
from pipefault.scenarios.numeric import finite_values

Threshold = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]
Share = Annotated[Threshold, Field(lt=1)]
"""For an effect that cannot exceed 1. With 5, meant as 5%, a check would pass for ever."""
Alpha = Annotated[float, Field(gt=0, lt=1, strict=True)]

# A threshold that chance passes more often than this gets a warning.
_TOO_OFTEN = 0.01


# The largest whole number up to which Float64 holds every one exactly.
_LARGEST_EXACT = 2**53


class Outcome(StrEnum):
    DRIFT = "drift"
    NO_DRIFT = "no_drift"
    NOT_ENOUGH_DATA = "not_enough_data"
    """The difference is large enough to matter, but chance could explain it."""
    NOT_COMPARED = "not_compared"


@dataclass(frozen=True)
class Sample:
    """How much of one column there was to compare."""

    rows: int
    missing: int | None
    """Null, and for numbers also NaN and infinity. None if they were not counted."""


@dataclass(frozen=True)
class Comparison:
    """What a detector found. It never contains data values, so no bin edges or categories."""

    outcome: Outcome
    message: str
    """For people. The other fields hold the same facts for machines."""
    method: str
    """The hypothesis, any bins, and how missing values were treated."""
    reference_rows: int
    current_rows: int
    reference_missing: int | None
    current_missing: int | None
    effect: float | None = None
    """The size of the difference, which is compared with the threshold."""
    statistic: float | None = None
    """The test statistic behind ``p_value``."""
    p_value: float | None = None
    false_alarm_rate: float | None = None
    """How often chance alone would put the effect above the threshold, where that is known."""


class DriftCheck(BaseModel):
    """A validated config entry that knows how to compare a column of two datasets.

    Drift means that the difference is above ``threshold``, and that a difference this large would
    appear by chance in fewer than ``alpha`` of samples from one unchanged source.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    label: ClassVar[str] = ""
    """What the effect is called in messages."""
    kinds: ClassVar[tuple[str, ...]] = ("numbers", "text", "true/false")
    """The kinds of column it can compare."""

    type: str
    columns: Names
    threshold: Threshold
    alpha: Alpha = 0.01
    blocking: bool = False

    def problem(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> str | None:
        """Say why the column cannot be compared, if it cannot."""
        sides = {"reference": reference, "input": current}
        for side, frame in sides.items():
            if column not in frame.columns:
                return f"column '{column}' is not in the {side}"
        try:
            require_columns(reference, (column,))
        except ConfigError as error:  # a name that Polars reads as a pattern
            return error.message
        for frame in sides.values():
            if _kind(frame.schema[column]) not in self.kinds:
                return (
                    f"column '{column}' is {dtype_name(frame.schema[column])}, "
                    f"but {self.type} needs {' or '.join(self.kinds)}"
                )
        before, after = reference.schema[column], current.schema[column]
        if _kind(before) != _kind(after):
            return (
                f"column '{column}' is {dtype_name(before)} in the reference "
                f"and {dtype_name(after)} in the input"
            )
        return None

    def compare(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Comparison:
        """Compare one column. Every reason for not being able to is a result, not an error."""
        problem = self.problem(reference, current, column)
        for side, frame in (("reference", reference), ("input", current)):
            if problem is None and frame.is_empty():
                problem = f"the {side} has no rows"
        if problem is None and any(_too_large(f[column]) for f in (reference, current)):
            problem = f"column '{column}' has whole numbers too large to compare exactly"
        if problem is not None:
            sizes = (Sample(frame.height, None) for frame in (reference, current))
            return not_compared(problem, *sizes)
        if pl.Float32 in (reference.schema[column], current.schema[column]):
            # 0.1 differs between Float32 and Float64, so the same numbers would look different.
            reference, current = (
                frame.with_columns(pl.col(column).cast(pl.Float32))
                for frame in (reference, current)
            )
        return self._compare(reference, current, column)

    def _compare(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Comparison:
        """Compare a column that has rows on both sides and a type this detector supports."""
        raise NotImplementedError

    def _result(
        self,
        reference: Sample,
        current: Sample,
        *,
        method: str,
        effect: float,
        statistic: float,
        p_value: float,
        false_alarm_rate: float | None = None,
    ) -> Comparison:
        outcome = decide(effect, self.threshold, p_value, self.alpha)
        found = f"{self.label or self.type} {effect:.3g}"
        limit = f"{self.threshold:g}"
        verdict = {
            Outcome.DRIFT: f"{found}, above {limit}",
            Outcome.NO_DRIFT: f"{found}, not above {limit}",
            Outcome.NOT_ENOUGH_DATA: (
                f"not enough data to say: {found} is above {limit}, but chance could explain it"
            ),
        }[outcome]
        message = f"{verdict}; p {p_value:.3g}; {_sizes(reference, current)}"
        if false_alarm_rate is not None and false_alarm_rate > _TOO_OFTEN:
            message += (
                f"; with this few rows for this many bins, chance alone puts it above {limit} "
                f"in about {false_alarm_rate:.0%} of samples"
            )
        return Comparison(
            outcome=outcome,
            message=message,
            method=method,
            reference_rows=reference.rows,
            current_rows=current.rows,
            reference_missing=reference.missing,
            current_missing=current.missing,
            effect=effect,
            statistic=statistic,
            p_value=p_value,
            false_alarm_rate=false_alarm_rate,
        )


def decide(effect: float, threshold: float, p_value: float, alpha: float) -> Outcome:
    """The one rule. A p-value alone never decides, and neither does a threshold alone."""
    if effect <= threshold:
        return Outcome.NO_DRIFT
    return Outcome.DRIFT if p_value < alpha else Outcome.NOT_ENOUGH_DATA


def present_values(frame: pl.DataFrame, column: str) -> tuple[pl.Series, Sample]:
    """The column's finite values, and how many rows did not have one."""
    values = finite_values(frame, column)
    return values.drop_nulls(), Sample(frame.height, values.null_count())


def not_compared(why: str, reference: Sample, current: Sample) -> Comparison:
    return Comparison(
        outcome=Outcome.NOT_COMPARED,
        message=why,
        method="",
        reference_rows=reference.rows,
        current_rows=current.rows,
        reference_missing=reference.missing,
        current_missing=current.missing,
    )


def _sizes(reference: Sample, current: Sample) -> str:
    text = f"{reference.rows} and {current.rows} rows"
    if reference.missing or current.missing:
        text += f", {reference.missing} and {current.missing} of them missing"
    return text


def _too_large(values: pl.Series) -> bool:
    if not values.dtype.is_integer() or values.null_count() == len(values):
        return False
    low: int = values.min()  # type: ignore[assignment]
    high: int = values.max()  # type: ignore[assignment]
    return low < -_LARGEST_EXACT or high > _LARGEST_EXACT


def _kind(dtype: pl.DataType) -> str | None:
    if dtype.is_numeric():
        return "numbers"
    if isinstance(dtype, pl.String | pl.Categorical | pl.Enum):
        return "text"
    return "true/false" if isinstance(dtype, pl.Boolean) else None
