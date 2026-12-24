"""Delivery problems: events that arrive late, and rows that arrive out of order."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Literal

import numpy as np
import polars as pl
from pydantic import field_validator

from pipefault.dtypes import dtype_name
from pipefault.errors import ConfigError
from pipefault.scenarios.base import (
    Fraction,
    Injection,
    Scenario,
    require_columns,
    require_rows,
    sample_count,
)

_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
_PER_SECOND = {"ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}


def _delay(text: str) -> timedelta:
    return timedelta(**{_UNITS[text[-1]]: int(text[:-1])})


class LateEvents(Scenario):
    """Move a share of the event times back."""

    type: Literal["late_events"] = "late_events"
    column: str
    delay: str
    fraction: Fraction

    @field_validator("delay", mode="before")
    @classmethod
    def _number_and_unit(cls, value: object) -> object:
        message = (
            "must be a whole number of at least 1 followed by s, m, h, d or w "
            "(seconds to weeks), such as '2d'"
        )
        if not isinstance(value, str) or not re.fullmatch(r"0*[1-9][0-9]*[smhdw]", value):
            raise ValueError(message)
        try:
            _delay(value)
        except (OverflowError, ValueError) as error:
            raise ValueError(f"is too large; it {message}") from error
        return value

    def check_input(self, frame: pl.DataFrame) -> None:
        self._moved(frame)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        moved = self._moved(frame)
        present = frame[self.column].is_not_null().arg_true().to_numpy()
        count = sample_count(self.fraction, len(present))
        mask = np.zeros(frame.height, dtype=bool)
        mask[rng.choice(present, size=count, replace=False)] = True
        return Injection(
            frame=frame.with_columns(
                pl.when(pl.Series(mask)).then(moved).otherwise(self.column).alias(self.column)
            ),
            rows_affected=count,
            columns_affected=(self.column,),
            summary=f"Moved {count} values in column '{self.column}' back by {self.delay}",
        )

    def _moved(self, frame: pl.DataFrame) -> pl.Series:
        """The whole column, moved back by the delay."""
        require_rows(frame)
        require_columns(frame, (self.column,))
        series = frame[self.column]
        dtype = series.dtype
        seconds = _delay(self.delay) // timedelta(seconds=1)
        if isinstance(dtype, pl.Datetime):
            steps = seconds * _PER_SECOND[dtype.time_unit]
            floor = -(2**63)
        elif dtype == pl.Date:
            steps, rest = divmod(seconds, 86_400)
            if rest:
                raise ConfigError(
                    f"column '{self.column}' holds dates, so the delay must be whole days"
                )
            floor = -(2**31)
        else:
            raise ConfigError(
                f"column '{self.column}' is {dtype_name(dtype)}, not Date or Datetime"
            )
        # Plain integers, because Polars' own subtraction wraps round silently.
        physical = series.to_physical().cast(pl.Int64)
        earliest = physical.min()
        if not isinstance(earliest, int):
            raise ConfigError(f"column '{self.column}' has no non-null values to move")
        if steps > min(earliest - floor, 2**63 - 1):
            raise ConfigError(
                f"delay {self.delay} passes the earliest value column '{self.column}' can hold"
            )
        return (physical - steps).cast(series.to_physical().dtype).cast(dtype)


class ShuffleRows(Scenario):
    """Put the rows in another order."""

    type: Literal["shuffle_rows"] = "shuffle_rows"

    def check_input(self, frame: pl.DataFrame) -> None:
        # Every row equals the one before it only when all rows are the same.
        if frame.height < 2 or frame.slice(1).equals(frame.slice(0, frame.height - 1)):
            raise ConfigError("shuffling needs at least two different rows in the input")

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        original = np.arange(frame.height)
        order = rng.permutation(frame.height)
        if frame[order].equals(frame):
            order = np.roll(original, 1)
        moved = int((order != original).sum())
        return Injection(
            frame=frame[order],
            rows_affected=moved,
            columns_affected=(),
            summary=f"Shuffled the rows, moving {moved} of {frame.height}",
        )
