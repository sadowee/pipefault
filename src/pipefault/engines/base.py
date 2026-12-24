"""The boundary between internal Polars frames and what the user's code expects."""

from __future__ import annotations

from typing import Any, Protocol

import polars as pl


class Engine(Protocol):
    """Converts frames. Contains no fault, assertion or drift logic."""

    @property
    def name(self) -> str: ...

    def to_native(self, frame: pl.DataFrame) -> Any:
        """Return a dataframe the user's code may freely modify."""

    def to_polars(self, result: Any) -> pl.DataFrame:
        """Convert the user's result, or raise ``BadReturnError``."""
