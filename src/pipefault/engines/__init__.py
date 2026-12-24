"""Dataframe engines."""

from __future__ import annotations

from pipefault.engines.base import Engine
from pipefault.engines.polars import PolarsEngine

__all__ = ["Engine", "get_engine"]

_ENGINES: dict[str, type[Engine]] = {"polars": PolarsEngine}


def get_engine(name: str) -> Engine:
    return _ENGINES[name]()
