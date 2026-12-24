"""Duplicate records, as sent by a source that retries."""

from __future__ import annotations

from typing import Annotated, Literal

import numpy as np
import polars as pl
from pydantic import Field

from pipefault.scenarios.base import (
    Fraction,
    Injection,
    Scenario,
    require_columns,
    require_rows,
    sample_count,
)


class DuplicateRows(Scenario):
    """Append exact copies of sampled rows, or of every row of sampled keys."""

    type: Literal["duplicate_rows"] = "duplicate_rows"
    fraction: Fraction
    keys: Annotated[tuple[str, ...], Field(min_length=1)] | None = None

    def check_input(self, frame: pl.DataFrame) -> None:
        require_rows(frame)
        require_columns(frame, self.keys or ())

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        if self.keys is None:
            copies = _sample(frame, self.fraction, rng)
            summary = f"Appended copies of {copies.height} rows"
        else:
            distinct = frame.select(self.keys).unique(maintain_order=True)
            sampled = _sample(distinct, self.fraction, rng)
            copies = frame.join(
                sampled, on=list(self.keys), how="semi", nulls_equal=True, maintain_order="left"
            )
            summary = (
                f"Appended copies of the {copies.height} rows that belong to "
                f"{sampled.height} sampled keys"
            )
        return Injection(
            frame=pl.concat([frame, copies]),
            rows_affected=copies.height,
            columns_affected=(),
            summary=summary,
        )


def _sample(frame: pl.DataFrame, fraction: float, rng: np.random.Generator) -> pl.DataFrame:
    count = sample_count(fraction, frame.height)
    return frame[np.sort(rng.choice(frame.height, size=count, replace=False))]
