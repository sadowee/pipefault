"""Transformations that take and return ``polars.DataFrame``."""

from __future__ import annotations

from typing import Any

import polars as pl

from pipefault.errors import BadReturnError


class PolarsEngine:
    name = "polars"
    versions: dict[str, str] = {}  # noqa: RUF012 - Polars is in every report already

    def problem(self) -> str | None:
        return None

    def close(self) -> None:
        pass

    def is_breakdown(self, error: BaseException) -> bool:  # noqa: ARG002
        return False

    def explain(self, error: BaseException) -> str | None:  # noqa: ARG002
        return None

    def check_input(self, frame: pl.DataFrame) -> None:
        pass

    def to_native(self, frame: pl.DataFrame) -> pl.DataFrame:
        # Cloning is cheap: Polars copies a column only when someone writes to it.
        return frame.clone()

    def to_polars(self, result: Any) -> pl.DataFrame:
        if isinstance(result, pl.DataFrame):
            # A copy, in case the user's code keeps the frame and edits it later.
            return result.clone()
        hint = " Call .collect() on it first." if isinstance(result, pl.LazyFrame) else ""
        raise BadReturnError(
            f"the transformation returned {type(result).__name__}, not polars.DataFrame.{hint}"
        )
