"""Missing records, as left by a load that delivers nothing or stops halfway."""

from __future__ import annotations

from typing import Annotated, Literal

import numpy as np
import polars as pl
from pydantic import Field

from pipefault.errors import ConfigError
from pipefault.scenarios.base import Injection, Scenario, require_rows, sample_count


class EmptyBatch(Scenario):
    """Keep the columns and remove every row."""

    type: Literal["empty_batch"] = "empty_batch"

    def check_input(self, frame: pl.DataFrame) -> None:
        require_rows(frame)

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        return Injection(
            frame=frame.clear(),
            rows_affected=frame.height,
            columns_affected=(),
            summary=f"Removed all {frame.height} rows",
        )


class TruncatedBatch(Scenario):
    """Keep only the first rows."""

    type: Literal["truncated_batch"] = "truncated_batch"
    keep_fraction: Annotated[float, Field(gt=0, lt=1, allow_inf_nan=False, strict=True)]

    def check_input(self, frame: pl.DataFrame) -> None:
        require_rows(frame)
        if sample_count(self.keep_fraction, frame.height) == frame.height:
            raise ConfigError(
                f"keep_fraction {self.keep_fraction} keeps all {frame.height} rows of the input"
            )

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:  # noqa: ARG002
        kept = sample_count(self.keep_fraction, frame.height)
        return Injection(
            frame=frame.head(kept),
            rows_affected=frame.height - kept,
            columns_affected=(),
            summary=f"Kept the first {kept} of {frame.height} rows",
        )
