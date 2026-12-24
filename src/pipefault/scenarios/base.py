"""What every fault scenario shares."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

import numpy as np
import polars as pl
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from pipefault.errors import ConfigError


def _no_repeats(names: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(names)) != len(names):
        raise ValueError("the same name is listed more than once")
    return names


Fraction = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False, strict=True)]
Names = Annotated[tuple[str, ...], Field(min_length=1), AfterValidator(_no_repeats)]
"""At least one name, each listed once."""


@dataclass(frozen=True)
class Injection:
    """A faulted copy of the input, and what was done to it."""

    frame: pl.DataFrame
    rows_affected: int
    """Rows changed, added or removed."""
    columns_affected: tuple[str, ...]
    """Existing columns whose values changed. Added or removed rows do not count."""
    summary: str
    """One sentence for the report. Never contains data values."""


class Scenario(BaseModel):
    """A validated config entry that knows how to inject its own fault."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    id: str = Field(
        default_factory=lambda earlier: str(earlier["type"]), pattern=r"^[A-Za-z0-9_-]+$"
    )
    expect: Literal["contract", "rejection"] = "contract"
    error: str | None = None
    """With ``expect: rejection``, the exception class the transformation must raise."""

    @model_validator(mode="after")
    def _error_needs_rejection(self) -> Scenario:
        if self.error is not None and self.expect != "rejection":
            raise ValueError("'error' only makes sense with 'expect: rejection'")
        return self

    def check_input(self, frame: pl.DataFrame) -> None:
        """Raise ``ConfigError`` if this fault cannot be injected into ``frame``."""
        raise NotImplementedError

    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection:
        """Return a faulted copy. Called only after ``check_input`` accepted ``frame``."""
        raise NotImplementedError


def scenario_rng(run_seed: int, scenario_id: str) -> np.random.Generator:
    """Give each scenario its own random stream, whatever other scenarios exist."""
    digest = hashlib.sha256(scenario_id.encode()).digest()
    return np.random.default_rng([run_seed, int.from_bytes(digest[:16], "big")])


def sample_count(fraction: float, total: int) -> int:
    """``fraction`` of ``total``, halves rounded up, never fewer than one."""
    # Decimal, because 0.145 * 100 is slightly below 14.5 in binary floating point.
    exact = Decimal(str(fraction)) * total
    return max(1, int(exact.to_integral_value(rounding=ROUND_HALF_UP)))


def require_rows(frame: pl.DataFrame) -> None:
    if frame.is_empty():
        raise ConfigError("the input has no rows to inject this fault into")


def require_columns(frame: pl.DataFrame, columns: Iterable[str]) -> None:
    for column in columns:
        if column not in frame.columns:
            raise ConfigError(f"column '{column}' is not in the input")
        if column == "*" or (column.startswith("^") and column.endswith("$")):
            raise ConfigError(f"Polars reads the column name '{column}' as a pattern; rename it")
