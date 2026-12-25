"""Values that drift: numbers that move or spread, and categories that change."""

from __future__ import annotations

from typing import Annotated, Any, Literal

import numpy as np
import polars as pl
from pydantic import Field, model_validator

from pipefault.dtypes import Scalar, dtype_name, fit_values
from pipefault.errors import ConfigError
from pipefault.scenarios.base import (
    Fraction,
    Injection,
    Scenario,
    require_columns,
    require_rows,
    sample_count,
)
from pipefault.scenarios.numeric import finite_values, to_column_type


class NumericShift(Scenario):
    """Shift a column by some standard deviations and scale it around its mean, or multiply it."""

    type: Literal["numeric_shift"] = "numeric_shift"
    column: str
    shift_std: Annotated[float, Field(allow_inf_nan=False, strict=True)] = 0.0
    scale: Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)] = 1.0
    multiply_by: Annotated[float, Field(allow_inf_nan=False, strict=True)] | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> NumericShift:
        drifts = self.shift_std != 0 or self.scale != 1
        if drifts and self.multiply_by is not None:
            raise ValueError("use 'multiply_by' on its own, without 'shift_std' or 'scale'")
        if not drifts and self.multiply_by in (None, 1):
            raise ValueError("set 'shift_std', 'scale' or 'multiply_by' to change the column")
        return self

    def check_input(self, frame: pl.DataFrame) -> None:
        self._shifted(frame)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        shifted, changed = self._shifted(frame)
        count = int(changed.sum())
        change = (
            f"shift_std {self.shift_std}, scale {self.scale}"
            if self.multiply_by is None
            else f"multiplied by {self.multiply_by}"
        )
        return Injection(
            frame=frame.with_columns(shifted),
            rows_affected=count,
            columns_affected=(self.column,),
            summary=f"Changed {count} values in column '{self.column}' ({change})",
        )

    def _shifted(self, frame: pl.DataFrame) -> tuple[pl.Series, pl.Series]:
        """Return the new column, and which of its values differ."""
        values = finite_values(frame, self.column)
        result = self._drift(values) if self.multiply_by is None else values * self.multiply_by
        moved = (result != values).fill_null(False)
        original = frame[self.column]
        converted = to_column_type(result.set(~moved, None).alias(self.column), original.dtype)
        changed = moved & (converted != original).fill_null(False)
        if not changed.any():
            raise ConfigError(f"no value in column '{self.column}' would change")
        return original.zip_with(~changed, converted), changed

    def _drift(self, values: pl.Series) -> pl.Series:
        present = values.drop_nulls()
        if present.len() < 2:
            raise ConfigError(f"column '{self.column}' needs at least two finite values")
        # Not std() == 0: rounding gives a constant float column a tiny deviation.
        if present.min() == present.max():
            raise ConfigError(f"the finite values in column '{self.column}' are all the same")
        result = values
        if self.scale != 1:
            result = result + (values - present.mean()) * (self.scale - 1)
        if self.shift_std != 0:
            result = result + self.shift_std * present.std()  # type: ignore[operator]
        return result


class CategoryShift(Scenario):
    """Replace a share of the other values with one category."""

    type: Literal["category_shift"] = "category_shift"
    column: str
    to: Scalar
    fraction: Fraction

    def check_input(self, frame: pl.DataFrame) -> None:
        self._plan(frame)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        values, to, candidates = self._plan(frame)
        count = sample_count(self.fraction, len(candidates))
        mask = np.zeros(frame.height, dtype=bool)
        mask[rng.choice(candidates, size=count, replace=False)] = True
        replaced = frame.select(
            pl.when(pl.Series(mask))
            .then(pl.lit(to, dtype=values.dtype))
            .otherwise(values)
            .cast(frame[self.column].dtype)
            .alias(self.column)
        ).to_series()
        return Injection(
            frame=frame.with_columns(replaced),
            rows_affected=count,
            columns_affected=(self.column,),
            summary=f"Replaced {count} values in column '{self.column}' with another value",
        )

    def _plan(self, frame: pl.DataFrame) -> tuple[pl.Series, object, np.ndarray[Any, Any]]:
        """Return the column to edit, the new value, and the rows that may get it."""
        require_rows(frame)
        require_columns(frame, (self.column,))
        series = frame[self.column]
        dtype = series.dtype
        if dtype.is_float() or isinstance(dtype, pl.Decimal):
            raise ConfigError(
                f"column '{self.column}' holds fractional numbers; use numeric_shift for it"
            )
        text = isinstance(dtype, pl.String | pl.Categorical | pl.Enum)
        if not (text or dtype.is_integer() or dtype == pl.Boolean):
            raise ConfigError(
                f"column '{self.column}' is {dtype_name(dtype)}; "
                "category_shift needs text, whole numbers or true/false"
            )
        fitted = fit_values([self.to], dtype)
        if fitted is None or fitted.is_empty():
            raise ConfigError(
                f"column '{self.column}' of type {dtype_name(dtype)} cannot hold the value of 'to'"
            )
        # Text is edited as String, so a Categorical can take a category it has not seen.
        values = series.cast(pl.String) if text else series
        to = self.to if text else fitted.item()
        candidates = (values != to).fill_null(False).arg_true().to_numpy()
        if not len(candidates):
            raise ConfigError(f"column '{self.column}' has no values that 'to' would change")
        return values, to, candidates
