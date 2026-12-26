"""The whole tool with a pandas function: the same verdicts as Polars, and hints that help."""

import os
import textwrap
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import MakeProject, Project
from tests.integration.test_spark import (
    ALL_FAULTS,
    POLARS_REVENUE,
    REVENUE_CHECKS,
    only,
    run,
    verdicts,
)
from typer.testing import CliRunner

from pipefault import cli
from pipefault.config import load_config
from pipefault.demo.data import make_orders
from pipefault.models import Status

if not os.environ.get("PIPEFAULT_REQUIRE_PANDAS"):
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")

# Without dropna=False, pandas leaves out the orders of an unknown customer.
PANDAS_REVENUE = """
    return df.groupby("customer_id", dropna=False).agg(
        revenue=("amount", "sum"), orders=("amount", "size")
    )
"""


def pandas_project(make_project: MakeProject, body: str = "return df", **options: Any) -> Project:
    project = make_project(**options)
    (project.root / f"{project.module}.py").write_text(
        f"def transform(df):\n{textwrap.indent(textwrap.dedent(body).strip(), '    ')}\n"
    )
    config = project.config.read_text()
    project.config.write_text(config.replace("  input:", "  engine: pandas\n  input:"))
    return project


def test_pandas_and_polars_reach_the_same_verdicts(make_project: MakeProject) -> None:
    settings: dict[str, Any] = {
        "frame": make_orders(),
        "scenarios": ALL_FAULTS,
        "assertions": REVENUE_CHECKS,
    }
    polars = run(make_project(POLARS_REVENUE, **settings))
    pandas = run(pandas_project(make_project, PANDAS_REVENUE, **settings))

    assert len(pandas.scenarios) == 13
    assert pandas.baseline.status == polars.baseline.status == Status.PASSED
    assert verdicts(pandas) == verdicts(polars)
    assert {s.status for s in pandas.scenarios} == {Status.PASSED, Status.FAILED}
    assert pandas.engine == "pandas"
    assert {"pandas", "pyarrow"} <= set(pandas.versions)


def test_a_function_that_edits_its_input_changes_no_other_run(make_project: MakeProject) -> None:
    body = "df['amount'] += 1\ndf.iloc[0, 0] = 7\nreturn df"
    checks = "\n  - {type: matches_baseline, keys: [customer_id, amount]}\n"

    report = run(pandas_project(make_project, body, assertions=checks))

    # The baseline compares two runs, which differ if the first one changed the input.
    assert report.baseline.status == Status.PASSED


def test_a_refused_result_says_what_to_do_without_asking(make_project: MakeProject) -> None:
    project = pandas_project(make_project, "return df if len(df) == 100 else df.describe()")

    report = run(project)

    failure = only(report).pipeline_failure
    assert failure is not None
    assert failure.exception_type == "BadReturnError"
    assert "reset_index(drop=True)" in str(failure.message)


def test_the_text_of_a_pandas_error_stays_out_of_the_report(make_project: MakeProject) -> None:
    project = pandas_project(make_project, "return df if len(df) == 100 else df['SECRET-7']")

    report = run(project)

    assert only(report).status == Status.FAILED
    assert "KeyError" in only(report).reason
    assert "SECRET" not in report.model_dump_json()


def test_init_finds_the_key_in_the_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    make_orders().write_parquet("orders.parquet")
    Path("sales.py").write_text(
        f"def revenue(df):\n{textwrap.indent(textwrap.dedent(PANDAS_REVENUE), '    ')}\n"
    )

    result = CliRunner().invoke(
        cli.app, ["init", "sales:revenue", "orders.parquet", "--engine", "pandas"]
    )

    assert result.exit_code == 0, result.output
    assert "identified by customer_id" in result.stdout
    assert load_config(Path("pipefault.yaml")).config.pipeline.engine == "pandas"
    assert CliRunner().invoke(cli.app, ["run"]).exit_code == 1
