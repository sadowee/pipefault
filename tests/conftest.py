"""Shared helpers for tests that run a whole project."""

from __future__ import annotations

import os
import subprocess
import textwrap
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import pytest

from pipefault.engines.spark import SparkEngine
from pipefault.errors import ConfigError

ORDERS = pl.DataFrame(
    {
        "order_id": range(100),
        "customer_id": [f"c{i % 10}" for i in range(100)],
        "amount": [float(i) for i in range(100)],
    }
)

CHECKS = """
  - type: not_null
    columns: [customer_id]
"""


@dataclass(frozen=True)
class Project:
    """A user's project on disk: a transformation, an input file and a config."""

    root: Path
    module: str

    @property
    def config(self) -> Path:
        return self.root / "pipefault.yaml"

    @property
    def data(self) -> Path:
        return self.root / "orders.parquet"


MakeProject = Callable[..., Project]


@pytest.fixture(autouse=True)
def _no_github_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our own CI sets this, and tests must not write to the real summary."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


@pytest.fixture
def make_project(tmp_path: Path) -> MakeProject:
    def make(
        transform: str = "return df",
        *,
        scenarios: str = "  - {type: duplicate_rows, fraction: 0.05}",
        assertions: str = CHECKS,
        frame: pl.DataFrame = ORDERS,
        seed: int = 42,
    ) -> Project:
        # Python caches imported modules by name, so every project needs its own.
        project = Project(tmp_path, f"user_{uuid.uuid4().hex}")
        body = textwrap.indent(textwrap.dedent(transform).strip(), "    ")
        (tmp_path / f"{project.module}.py").write_text(
            "import polars as pl\n\n"
            "calls = []  # every frame this pipeline was given\n\n"
            f"def transform(df):\n    calls.append(df.clone())\n{body}\n"
        )
        frame.write_parquet(project.data)
        project.config.write_text(
            f"version: 1\n"
            f"pipeline:\n  callable: {project.module}:transform\n  input: orders.parquet\n"
            f"run:\n  seed: {seed}\n"
            f"scenarios:\n{scenarios}\n" + (f"assertions:{assertions}" if assertions else "")
        )
        return project

    return make


# Spark 3.5 leaves its result socket to the garbage collector, which pytest reports either as a
# warning or as an exception that nothing could raise.
_SPARK_35_SOCKET = (
    r"ignore:unclosed <socket:ResourceWarning",
    r"ignore:Exception ignored in. <socket:pytest.PytestUnraisableExceptionWarning",
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("spark"):
            for ignored in _SPARK_35_SOCKET:
                item.add_marker(pytest.mark.filterwarnings(ignored))


def _java_runs() -> bool:
    """Asked first: PySpark leaks a pipe when Java fails to start, which fails the whole run."""
    home = os.environ.get("JAVA_HOME")
    java = str(Path(home, "bin", "java")) if home else "java"
    try:
        return subprocess.run([java, "-version"], capture_output=True).returncode == 0  # noqa: S603
    except OSError:
        return False


@pytest.fixture(scope="session")
def spark_engine() -> SparkEngine:
    """A started engine, shared by every Spark test because starting Spark takes seconds."""
    try:
        engine = SparkEngine()  # first, so that a missing PySpark is the reason given
        if not _java_runs():
            raise ConfigError(
                "Java does not run. Install Java 17 or 21, and set JAVA_HOME to its folder",
                "pipeline.engine",
            )
        engine.check_input(ORDERS)
    except ConfigError as error:
        if os.environ.get("PIPEFAULT_REQUIRE_SPARK"):
            pytest.fail(str(error))
        pytest.skip(str(error))
    return engine
