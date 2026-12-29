"""Dataframe engines."""

from __future__ import annotations

from pipefault.engines.base import Engine
from pipefault.engines.polars import PolarsEngine

__all__ = ["Engine", "get_engine"]


def get_engine(name: str) -> Engine:
    if name == "spark":  # imported here, so that nothing else needs PySpark
        from pipefault.engines.spark import SparkEngine

        return SparkEngine()
    if name == "pandas":
        from pipefault.engines.pandas import PandasEngine

        return PandasEngine()
    if name == "duckdb":
        from pipefault.engines.duckdb import DuckDBEngine

        return DuckDBEngine()
    return PolarsEngine()
