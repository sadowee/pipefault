"""Extreme values, as produced by a broken sensor or a mistyped amount."""

from __future__ import annotations

from typing import Annotated, Any, Literal

import numpy as np
import polars as pl
from pydantic import Field

from pipefault.errors import ConfigError
from pipefault.scenarios.base import Fraction, Injection, Scenario, sample_count
from pipefault.scenarios.numeric import finite_values, to_column_type

# Scales the median absolute deviation to a standard deviation for normal data.
_MAD_TO_STD = 1.4826
_SIDES = {"high": (1,), "low": (-1,), "both": (-1, 1)}


class Outliers(Scenario):
    """Move a share of the values far from the median."""

    type: Literal["outliers"] = "outliers"
    column: str
    fraction: Fraction
    magnitude: Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)] = 10.0
    direction: Literal["both", "high", "low"] = "both"

    def check_input(self, frame: pl.DataFrame) -> None:
        self._plan(frame)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        targets, candidates = self._plan(frame)
        count = sample_count(self.fraction, len(candidates))
        sampled = rng.choice(candidates, size=count, replace=False)
        mask = np.zeros(frame.height, dtype=bool)
        mask[sampled] = True
        side = np.zeros(frame.height, dtype=np.int64)
        side[sampled] = rng.integers(len(targets), size=count)
        return Injection(
            frame=frame.with_columns(
                pl.when(pl.Series(mask))
                .then(targets.gather(side))
                .otherwise(self.column)
                .alias(self.column)
            ),
            rows_affected=count,
            columns_affected=(self.column,),
            summary=(
                f"Set {count} values in column '{self.column}' to outliers "
                f"(magnitude {self.magnitude}, direction {self.direction})"
            ),
        )

    def _plan(self, frame: pl.DataFrame) -> tuple[pl.Series, np.ndarray[Any, Any]]:
        """Return the target values, and the rows that would move outwards to them."""
        values = finite_values(frame, self.column)
        present = values.drop_nulls()
        if present.is_empty():
            raise ConfigError(f"column '{self.column}' has no finite values")
        median: float = present.median()  # type: ignore[assignment]
        deviation: float = (present - median).abs().median()  # type: ignore[assignment]
        if deviation == 0:
            raise ConfigError(
                f"column '{self.column}' has a median absolute deviation of zero, "
                "so there is no spread to measure outliers by"
            )
        step = self.magnitude * _MAD_TO_STD * deviation
        sides = _SIDES[self.direction]
        targets = to_column_type(
            pl.Series(self.column, [median + side * step for side in sides], dtype=pl.Float64),
            frame[self.column].dtype,
        )
        # Compared in the column's own type, after rounding.
        inside = values.is_not_null()
        for i, side in enumerate(sides):
            target = pl.lit(targets.slice(i, 1))
            column = pl.col(self.column)
            inside &= frame.select(column < target if side > 0 else column > target).to_series()
        candidates = inside.arg_true().to_numpy()
        if not len(candidates):
            raise ConfigError(
                f"column '{self.column}' has nothing to move: no value lies inside the targets"
            )
        return targets, candidates
