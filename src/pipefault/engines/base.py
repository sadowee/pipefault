"""The boundary between internal Polars frames and what the user's code expects."""

from __future__ import annotations

from typing import Any, Protocol

import polars as pl


class Engine(Protocol):
    """Converts frames. Contains no fault, assertion or drift logic."""

    @property
    def name(self) -> str: ...

    @property
    def versions(self) -> dict[str, str]:
        """What to record in the report about the software behind the engine."""

    def problem(self) -> str | None:
        """Why the engine can run nothing more, or None. Never raises."""

    def close(self) -> None:
        """Put back everything the engine changed in the user's process."""

    def is_breakdown(self, error: BaseException) -> bool:
        """Whether ``error`` is of a kind that can never be a deliberate rejection."""

    def explain(self, error: BaseException) -> str | None:
        """The text of ``error`` if it can hold no value from the data, or None."""

    def check_input(self, frame: pl.DataFrame) -> None:
        """Get ready, or raise ``ConfigError`` if ``frame`` cannot be given to the user's code."""

    def to_native(self, frame: pl.DataFrame) -> Any:
        """Return a dataframe the user's code may freely modify."""

    def to_polars(self, result: Any) -> pl.DataFrame:
        """Convert the user's result, or raise ``BadReturnError``."""
