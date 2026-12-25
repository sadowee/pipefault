"""Schema changes, as made by a source that alters its contract without notice."""

from __future__ import annotations

from typing import Literal

import numpy as np
import polars as pl
from pydantic import field_validator, model_validator

from pipefault.dtypes import DTYPES, CastTypeName, Scalar, dtype_name
from pipefault.errors import ConfigError
from pipefault.scenarios.base import Injection, Scenario, require_columns


class DropColumn(Scenario):
    """Remove a column."""

    type: Literal["drop_column"] = "drop_column"
    column: str

    def check_input(self, frame: pl.DataFrame) -> None:
        require_columns(frame, (self.column,))
        if frame.width == 1:
            raise ConfigError(f"column '{self.column}' is the only column, so it cannot be dropped")

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        return Injection(
            frame=frame.drop(self.column),
            rows_affected=frame.height,
            columns_affected=(self.column,),
            summary=f"Dropped column '{self.column}'",
        )


class AddColumn(Scenario):
    """Append a column that holds one value in every row."""

    type: Literal["add_column"] = "add_column"
    column: str
    value: Scalar

    def check_input(self, frame: pl.DataFrame) -> None:
        _require_free(frame, self.column)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        # bool before int, because True is an int to Python.
        kinds = ((bool, pl.Boolean), (int, pl.Int64), (float, pl.Float64), (str, pl.String))
        dtype = next(dtype for kind, dtype in kinds if isinstance(self.value, kind))
        return Injection(
            frame=frame.with_columns(pl.lit(self.value, dtype=dtype).alias(self.column)),
            rows_affected=frame.height,
            columns_affected=(),
            summary=f"Added column '{self.column}' of type {dtype.__name__}",
        )


class RenameColumn(Scenario):
    """Give a column another name, in the same position."""

    type: Literal["rename_column"] = "rename_column"
    column: str
    to: str

    @model_validator(mode="after")
    def _new_name(self) -> RenameColumn:
        if self.to == self.column:
            raise ValueError("'to' must differ from 'column'")
        return self

    def check_input(self, frame: pl.DataFrame) -> None:
        require_columns(frame, (self.column,))
        _require_free(frame, self.to)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        return Injection(
            frame=frame.rename({self.column: self.to}),
            rows_affected=frame.height,
            columns_affected=(self.column,),
            summary=f"Renamed column '{self.column}' to '{self.to}'",
        )


class CastColumn(Scenario):
    """Convert a column to another type, as Polars does: 1.9 becomes 1 in a whole-number type."""

    type: Literal["cast_column"] = "cast_column"
    column: str
    to: CastTypeName
    invalid: Literal["error", "null"] = "error"

    @field_validator("invalid", mode="before")
    @classmethod
    def _yaml_null(cls, value: object) -> object:
        return "null" if value is None else value

    def check_input(self, frame: pl.DataFrame) -> None:
        require_columns(frame, (self.column,))
        source = frame[self.column].dtype
        if source.base_type() == DTYPES[self.to]:
            raise ConfigError(f"column '{self.column}' is already {self.to}")
        _, lost = self._convert(frame)
        if lost and self.invalid == "error":
            raise ConfigError(
                f"{_values(lost)} in column '{self.column}' cannot convert to {self.to}; "
                "set 'invalid: null' to make them null"
            )

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        converted, lost = self._convert(frame)
        source = dtype_name(frame[self.column].dtype)
        summary = f"Converted column '{self.column}' from {source} to {self.to}"
        if lost:
            summary += f", setting {_values(lost)} that could not convert to null"
        return Injection(
            frame=frame.with_columns(converted),
            rows_affected=frame.height,
            columns_affected=(self.column,),
            summary=summary,
        )

    def _convert(self, frame: pl.DataFrame) -> tuple[pl.Series, int]:
        """Return the converted column and how many values became null."""
        series = frame[self.column]
        source = dtype_name(series.dtype)
        refusal = f"cannot convert column '{self.column}' from {source} to {self.to}"
        if series.dtype.is_nested():  # Polars would convert what is inside a Struct instead
            raise ConfigError(refusal)
        try:
            converted = series.cast(DTYPES[self.to], strict=False)
        except pl.exceptions.PolarsError as error:
            # Polars' message quotes data, so it stays out of ours.
            raise ConfigError(refusal) from error
        return converted, converted.null_count() - series.null_count()


def _require_free(frame: pl.DataFrame, column: str) -> None:
    if column in frame.columns:
        raise ConfigError(f"column '{column}' is already in the input")


def _values(count: int) -> str:
    return f"{count} value" if count == 1 else f"{count} values"
