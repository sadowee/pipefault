"""Sudden missing values, as sent by a source that stops filling a field."""

from __future__ import annotations

from typing import Literal

import numpy as np
import polars as pl

from pipefault.errors import ConfigError
from pipefault.scenarios.base import (
    Fraction,
    Injection,
    Names,
    Scenario,
    require_columns,
    require_rows,
    sample_count,
)


class NullSpike(Scenario):
    """Set a share of each column's non-null values to null."""

    type: Literal["null_spike"] = "null_spike"
    columns: Names
    fraction: Fraction

    def check_input(self, frame: pl.DataFrame) -> None:
        require_rows(frame)
        require_columns(frame, self.columns)
        for column in self.columns:
            if frame[column].null_count() == frame.height:
                raise ConfigError(f"column '{column}' has no non-null values to set to null")

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        changed = np.zeros(frame.height, dtype=bool)
        replacements = []
        total = 0
        for column in self.columns:
            present = frame[column].is_not_null().arg_true().to_numpy()
            count = sample_count(self.fraction, len(present))
            mask = np.zeros(frame.height, dtype=bool)
            mask[rng.choice(present, size=count, replace=False)] = True
            changed |= mask
            total += count
            replacements.append(
                pl.when(pl.Series(mask)).then(None).otherwise(frame[column]).alias(column)
            )
        rows = int(changed.sum())
        names = ", ".join(f"'{column}'" for column in self.columns)
        noun = "column" if len(self.columns) == 1 else "columns"
        return Injection(
            frame=frame.with_columns(replacements),
            rows_affected=rows,
            columns_affected=self.columns,
            summary=f"Set {total} values to null in {noun} {names}, changing {rows} rows",
        )
