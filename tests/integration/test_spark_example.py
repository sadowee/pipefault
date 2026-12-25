"""The Spark example does what its README says."""

import re
import runpy
import shlex
import shutil
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pipefault import cli
from pipefault.config import load_config
from pipefault.engines.spark import SparkEngine
from pipefault.models import Status, SuiteStatus
from pipefault.runner import run_suite

pytestmark = pytest.mark.spark

EXAMPLE = Path(__file__).parents[2] / "examples" / "spark_orders"


@pytest.fixture(autouse=True)
def _needs_spark(spark_engine: SparkEngine) -> None:
    """Skip, or fail, before a test starts when Spark cannot run here."""


@pytest.fixture
def example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy to run in, without what an earlier run by hand left."""
    leftovers = shutil.ignore_patterns(".pipefault", "__pycache__", "*.parquet")
    copy = tmp_path / "spark_orders"
    shutil.copytree(EXAMPLE, copy, ignore=leftovers)
    monkeypatch.chdir(copy)
    return copy


def test_the_commands_in_the_readme_pass(example: Path) -> None:
    text = (example / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"^```bash\n(.*?)^```$", text, re.M | re.S)
    script, run = blocks[-1].splitlines()

    python, file = shlex.split(script)
    assert python == "python"
    runpy.run_path(file, run_name="__main__")
    command, *arguments = shlex.split(run)
    assert command == "pipefault"
    result = CliRunner().invoke(cli.app, arguments)

    assert result.exit_code == 0, result.output
    report = run_suite(load_config(example / "pipefault.yaml"))
    assert {s.type: s.status for s in report.scenarios} == {
        "duplicate_rows": Status.PASSED,
        "null_spike": Status.PASSED,
    }


def test_the_naive_version_fails_only_the_comparison(example: Path) -> None:
    runpy.run_path("make_data.py", run_name="__main__")
    config = example / "pipefault.yaml"
    text = config.read_text(encoding="utf-8")
    assert "hardened_revenue" in text
    config.write_text(text.replace("hardened_revenue", "naive_revenue"), encoding="utf-8")

    report = run_suite(load_config(config))

    assert report.status == SuiteStatus.FAILED
    duplicates, nulls = report.scenarios
    checks = {check.type: check for check in duplicates.assertions}
    assert {name: check.status for name, check in checks.items()} == {
        "not_null": Status.PASSED,
        "unique": Status.PASSED,
        "matches_baseline": Status.FAILED,
    }
    # What the README shows.
    text = (example / "README.md").read_text(encoding="utf-8")
    assert checks["matches_baseline"].message in text
    assert nulls.status == Status.FAILED


@pytest.mark.skipif(sys.platform == "win32", reason="Spark needs Hadoop's programs to save there")
def test_the_databricks_check_passes_here(
    example: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Databricks puts the notebook's folder on the import path and provides ``spark``."""
    from pyspark.sql import SparkSession

    monkeypatch.syspath_prepend(example)
    session = SparkSession.builder.getOrCreate()
    try:
        runpy.run_path("databricks_check.py", init_globals={"spark": session})
    finally:  # a later suite may have a package of the same name
        for name in [n for n in sys.modules if n.partition(".")[0] == "pipelines"]:
            del sys.modules[name]

    assert "All 5 checks passed" in capsys.readouterr().out
    assert not session.catalog.tableExists("pipefault_check")
