"""The whole tool with a real Spark: the same verdicts as Polars, and blame in the right place."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from tests.conftest import MakeProject, Project
from typer.testing import CliRunner

from pipefault import cli
from pipefault.config import load_config
from pipefault.demo.data import make_orders
from pipefault.engines.spark import SparkEngine
from pipefault.models import ScenarioResult, Status, SuiteReport, SuiteStatus
from pipefault.runner import run_suite
from pipefault.testing import check_suite

pytestmark = pytest.mark.spark

ALL_FAULTS = """
  - {type: null_spike, columns: [customer_id], fraction: 0.1}
  - {type: duplicate_rows, fraction: 0.05}
  - {type: shuffle_rows}
  - {type: late_events, column: ordered_on, delay: 30d, fraction: 0.2}
  - {type: numeric_shift, column: amount, shift_std: 1.0}
  - {type: outliers, column: amount, fraction: 0.05}
  - {type: category_shift, column: customer_id, to: customer-new, fraction: 0.2}
  - {type: empty_batch}
  - {type: truncated_batch, keep_fraction: 0.5}
  - {type: drop_column, column: ordered_on}
  - {type: add_column, column: channel, value: web}
  - {type: rename_column, column: amount, to: total}
  - {type: cast_column, column: amount, to: Int64}
"""
REVENUE_CHECKS = """
  - {type: matches_baseline, keys: [customer_id]}
  - {type: not_null, columns: [customer_id]}
  - {type: unique, columns: [customer_id]}
  - {type: row_count, min: 1}
"""
POLARS_REVENUE = """
    return (
        df.group_by("customer_id")
        .agg(revenue=pl.col("amount").sum(), orders=pl.len().cast(pl.Int64))
    )
"""
SPARK_REVENUE = """
    return df.groupBy("customer_id").agg(
        F.sum("amount").alias("revenue"), F.count("*").alias("orders")
    )
"""
# What F.raise_error raises on Spark 4 and on 3.5.
RAISE_ERROR = ("SparkRuntimeException", "Py4JJavaError")
REJECT = "  - {type: duplicate_rows, fraction: 0.05, expect: rejection}"
# The fault adds five rows to the 100 that conftest's ORDERS has.
ON_FAULT = "if df.count() > 100:\n    {}\nreturn df"


@pytest.fixture(autouse=True)
def _needs_spark(spark_engine: SparkEngine) -> None:
    """Skip, or fail, before a test starts when Spark cannot run here."""


def spark_project(
    make_project: MakeProject, body: str = "return df", module: str = "", **options: Any
) -> Project:
    project = make_project(**options)
    (project.root / f"{project.module}.py").write_text(
        "from pyspark.sql import functions as F\n"
        f"{textwrap.dedent(module)}\n"
        "def transform(df):\n" + textwrap.indent(textwrap.dedent(body).strip(), "    ") + "\n"
    )
    config = project.config.read_text()
    project.config.write_text(config.replace("  input:", "  engine: spark\n  input:"))
    return project


def run(project: Project, *, include_error_messages: bool = False) -> SuiteReport:
    return run_suite(load_config(project.config), include_error_messages=include_error_messages)


def only(report: SuiteReport) -> ScenarioResult:
    (scenario,) = report.scenarios
    return scenario


def verdicts(report: SuiteReport) -> list[object]:
    return [
        (s.id, s.status, s.rows_affected, [(c.name, c.status) for c in s.assertions])
        for s in report.scenarios
    ]


def test_spark_and_polars_reach_the_same_verdicts(make_project: MakeProject) -> None:
    settings: dict[str, Any] = {
        "frame": make_orders(),
        "scenarios": ALL_FAULTS,
        "assertions": REVENUE_CHECKS,
    }
    polars = run(make_project(POLARS_REVENUE, **settings))
    spark = run(spark_project(make_project, SPARK_REVENUE, **settings))

    assert len(spark.scenarios) == 13
    assert spark.baseline.status == polars.baseline.status == Status.PASSED
    assert verdicts(spark) == verdicts(polars)
    assert {s.status for s in spark.scenarios} == {Status.PASSED, Status.FAILED}
    assert spark.engine == "spark"
    assert {"pyspark", "java"} <= set(spark.versions)


def test_the_same_run_twice_gives_the_same_report(make_project: MakeProject) -> None:
    project = spark_project(
        make_project,
        SPARK_REVENUE,
        frame=make_orders(),
        scenarios=ALL_FAULTS,
        assertions=REVENUE_CHECKS,
    )

    first, second = (run(project).model_dump(exclude={"run"}) for _ in range(2))

    assert first == second


LAZY_CRASH = "return df.withColumn('x', F.udf(lambda i: 1 // (100 - i), 'int')('order_id'))"


def test_an_error_while_collecting_fails_the_scenario(make_project: MakeProject) -> None:
    # Not a UDF: Spark 4.3 adds a UDF's own lines to the traceback, so those point further in.
    body = ON_FAULT.format("return df.select(F.raise_error('duplicates'))")
    project = spark_project(make_project, body)

    report = run(project)

    failure = only(report).pipeline_failure
    assert (report.status, report.exit_code) == (SuiteStatus.FAILED, 1)
    assert failure is not None
    assert failure.exception_type in RAISE_ERROR
    assert failure.location == f"{project.module}.py:3"  # Spark raised while we collected


def test_the_same_error_on_clean_input_is_an_invalid_baseline(make_project: MakeProject) -> None:
    report = run(spark_project(make_project, LAZY_CRASH.replace("100 - i", "i - i")))

    assert (report.status, report.exit_code) == (SuiteStatus.BASELINE_INVALID, 3)


def test_raise_error_counts_as_a_rejection(make_project: MakeProject) -> None:
    body = ON_FAULT.format("return df.select(F.raise_error('duplicates'))")

    report = run(spark_project(make_project, body, scenarios=REJECT))

    assert only(report).status == Status.PASSED


def test_stopping_spark_is_never_a_rejection(make_project: MakeProject) -> None:
    scenarios = REJECT + "\n  - {type: shuffle_rows}"
    project = spark_project(
        make_project, ON_FAULT.format("df.sparkSession.stop()"), scenarios=scenarios
    )
    in_new_process(project, "report = run()\n" + STOPPED_CHECKS)


STOPPED_CHECKS = """
stopped, after = report.scenarios
assert (stopped.status, stopped.reason) == (
    "error",
    "the Spark session was stopped while the transformation ran; remove the call that stops it",
), stopped
assert after.status == "error", after
assert after.reason == (
    "the input could not be given to spark (the Spark session was stopped while the "
    "transformation ran; remove the call that stops it)"
), after
assert report.exit_code == 4
"""


def in_new_process(project: Project, code: str) -> str:
    """For tests that break Spark. Uses the project's Python by path, with nothing activated."""
    script = (
        "from pathlib import Path\n"
        "from pipefault.config import load_config\n"
        "from pipefault.runner import run_suite\n"
        f"def run():\n    return run_suite(load_config(Path({str(project.config)!r})))\n" + code
    )
    env = {k: v for k, v in os.environ.items() if k not in ("PYSPARK_PYTHON", "VIRTUAL_ENV")}
    env["PATH"] = os.pathsep.join(["/usr/bin", "/bin"])
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def test_a_udf_can_use_a_module_beside_the_config(
    make_project: MakeProject, tmp_path: Path
) -> None:
    (tmp_path / "rates.py").write_text("def doubled(x):\n    return x * 2\n")
    project = spark_project(
        make_project,
        "return df.withColumn('amount', F.udf(double, 'double')('amount'))",
        module="import rates\n\ndef double(x):\n    return rates.doubled(x)\n",
    )

    in_new_process(project, "report = run()\nassert report.status == 'passed', report\n")


def test_a_column_spark_cannot_hold_after_a_fault_is_our_error(make_project: MakeProject) -> None:
    scenarios = "  - {type: cast_column, column: order_id, to: Time}\n  - {type: shuffle_rows}"

    report = run(spark_project(make_project, scenarios=scenarios))

    cast, shuffled = report.scenarios
    assert cast.status == Status.ERROR
    assert cast.reason == (
        "the input could not be given to spark "
        "(column 'order_id' holds Time values, which pipefault cannot send to Spark)"
    )
    assert shuffled.status == Status.PASSED
    assert report.exit_code == 4


def test_data_in_an_error_stays_out_of_the_report_and_the_output(
    make_project: MakeProject,
) -> None:
    orders = make_orders(20).with_columns(customer_id=pl.lit("SECRET-7"))
    body = "return df.select(F.udf(boom, 'string')('customer_id'))"
    module = "def boom(value):\n    raise ValueError(value)\n"
    project = spark_project(make_project, body, module, frame=orders)

    # A new process, because Java writes to wherever stderr was when it started.
    printed = in_new_process(
        project,
        "report = run()\n"
        "assert report.baseline.pipeline_failure is not None, report\n"
        "print(report.model_dump_json())\n"
        "from pipefault import cli\n"
        f"cli.app(['run', '--config', {str(project.config)!r}], standalone_mode=False)\n",
    )

    assert "Baseline" in printed or "baseline" in printed
    assert "SECRET-7" not in printed


@pytest.mark.parametrize(
    ("assertions", "exit_code"),
    [("\n  - {type: not_null, columns: [order_id]}\n", 0),
     ("\n  - {type: unique, columns: [order_id]}\n", 1)],
    ids=["pass", "fail"],
)  # fmt: skip
def test_check_suite_and_the_command_agree(
    make_project: MakeProject, assertions: str, exit_code: int
) -> None:
    project = spark_project(make_project, assertions=assertions)

    result = CliRunner().invoke(cli.app, ["run", "--config", str(project.config)])

    assert result.exit_code == exit_code, result.output
    if exit_code:
        with pytest.raises(pytest.fail.Exception):
            check_suite(project.config)
    else:
        assert check_suite(project.config).status == SuiteStatus.PASSED


def udf_project(make_project: MakeProject, udf: str, **options: Any) -> Project:
    """A pipeline whose UDF, on faulted input only, runs ``udf``."""
    module = "def boom(value):\n" + textwrap.indent(textwrap.dedent(udf).strip(), "    ") + "\n"
    body = ON_FAULT.format("return df.select(F.udf(boom, 'int')('order_id'))")
    return spark_project(make_project, body, module, **options)


@pytest.mark.parametrize(
    "udf",
    [
        "import not_installed_anywhere",
        "raise MemoryError",
        "return boom(value)",
        "import os\nos.kill(os.getpid(), 9)",
    ],
    ids=["missing-import", "memory", "recursion", "killed-worker"],
)
def test_a_broken_worker_is_never_a_rejection(make_project: MakeProject, udf: str) -> None:
    report = run(udf_project(make_project, udf, scenarios=REJECT))

    assert only(report).status == Status.FAILED, only(report)
    assert "a deliberate error was expected" in only(report).reason


@pytest.mark.parametrize(
    "udf",
    [
        "try:\n    import not_installed_anywhere\nexcept ImportError:\n    raise ValueError('no')",
        "raise OverflowError('year 10000 is out of range')",
    ],
    ids=["import-error-to-value-error", "overflow"],
)
def test_a_udfs_own_error_still_counts_as_a_rejection(make_project: MakeProject, udf: str) -> None:
    report = run(udf_project(make_project, udf, scenarios=REJECT))

    assert only(report).status == Status.PASSED, only(report)


def test_output_python_cannot_hold_is_never_a_rejection(make_project: MakeProject) -> None:
    body = ON_FAULT.format("return df.select(F.date_add(F.lit('9999-12-31'), 1).alias('born'))")

    report = run(spark_project(make_project, body, scenarios=REJECT))

    assert only(report).status == Status.FAILED, only(report)
    failure = only(report).pipeline_failure
    assert failure is not None
    assert failure.exception_type == "BadReturnError"


TWICE = "  - {type: duplicate_rows, fraction: 0.05}\n  - {type: shuffle_rows}"


def test_a_view_made_by_the_function_is_gone_before_the_next_run(
    make_project: MakeProject,
) -> None:
    body = "df.createTempView('mine')\nreturn df"

    report = run(spark_project(make_project, body, scenarios=TWICE))

    assert [s.status for s in report.scenarios] == [Status.PASSED] * 2, report


def test_a_setting_changed_by_the_function_does_not_reach_the_next_run(
    make_project: MakeProject,
) -> None:
    body = """
    conf = df.sparkSession.conf
    assert conf.get("spark.sql.shuffle.partitions") != "9"
    assert conf.get("spark.pipefault.added", "no") == "no"
    conf.set("spark.sql.shuffle.partitions", "9")
    conf.set("spark.pipefault.added", "yes")
    return df
    """

    report = run(spark_project(make_project, body, scenarios=TWICE))

    assert report.status == SuiteStatus.PASSED, report


def test_a_function_that_asks_for_a_session_of_its_own_works(make_project: MakeProject) -> None:
    """The usual first line of a notebook. Spark sets such names, then refuses to unset them."""
    body = """
        from pyspark.sql import SparkSession
        builder = SparkSession.builder.appName("orders").config("spark.executor.memory", "2g")
        return builder.config("spark.sql.shuffle.partitions", "4").getOrCreate().createDataFrame(
            df.collect(), df.schema
        )
    """

    report = run(spark_project(make_project, body))

    assert report.status == SuiteStatus.PASSED, report


def test_the_next_suite_starts_as_the_first_did(make_project: MakeProject) -> None:
    looks = spark_project(
        make_project,
        "assert not df.sparkSession.catalog.listTables()\nreturn df",
    )
    # Both projects are in one folder, so keep this config before the next one replaces it.
    looks_config = looks.config.rename(looks.root / "looks.yaml")
    changes = spark_project(
        make_project,
        "assert df.sparkSession.table('from_import').count() == 1\n"
        "assert df.sparkSession.conf.get('spark.sql.ansi.enabled') == 'false'\n"
        "return df",
        module="""
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.getOrCreate()
        spark.conf.set("spark.sql.ansi.enabled", "false")
        spark.range(1).createOrReplaceTempView("from_import")
        """,
        scenarios=TWICE,
    )
    in_new_process(
        changes,
        f"""
from pyspark.sql import SparkSession
import polars as pl
from pipefault.engines.spark import SparkEngine

first = SparkEngine()
first.check_input(pl.DataFrame({{"a": [1]}}))  # a session is running before either suite
session = SparkSession.builder.getOrCreate()
ansi = session.conf.get("spark.sql.ansi.enabled")
session.conf.set("spark.sql.shuffle.partitions", "5")
session.range(1).createTempView("theirs")

report = run()
assert report.status == "passed", report
assert session.conf.get("spark.sql.ansi.enabled") == ansi
assert session.conf.get("spark.sql.shuffle.partitions") == "5"
assert [t.name for t in session.catalog.listTables()] == ["theirs"]
session.catalog.dropTempView("theirs")

report = run_suite(load_config(Path({str(looks_config)!r})))
assert report.status == "passed", report
""",
    )


def test_each_suite_runs_the_code_as_it_is_now(make_project: MakeProject, tmp_path: Path) -> None:
    (tmp_path / "rates.py").write_text("def times(x):\n    return x\n")
    project = spark_project(
        make_project,
        "return df.withColumn('amount', F.udf(apply, 'double')('amount'))",
        module="import rates\n\ndef apply(x):\n    return rates.times(x)\n",
        scenarios="  - {type: shuffle_rows}",
        assertions="\n  - {type: row_count, min: 1}\n  - {type: unique, columns: [amount]}\n",
    )

    in_new_process(
        project,
        f"""
assert run().status == "passed"
assert run().status == "passed"  # the first suite in a process gets its own workers anyway
Path({str(tmp_path / "rates.py")!r}).write_text("def times(x):\\n    return 0.0\\n")
assert run().status == "baseline_invalid"
""",
    )


def test_two_projects_with_same_named_helpers_in_one_process(
    make_project: MakeProject, tmp_path: Path
) -> None:
    configs = []
    for name, amount in (("one", 1), ("two", 2)):
        root = tmp_path / name
        root.mkdir()
        (root / "rates.py").write_text(f"def amount(x):\n    return {amount}.0\n")
        (root / "job.py").write_text(
            "from pyspark.sql import functions as F\nimport rates\n\n"
            "def apply(x):\n    return rates.amount(x)\n\n"
            "def transform(df):\n"
            "    out = df.withColumn('amount', F.udf(apply, 'double')('amount'))\n"
            f"    assert out.first()['amount'] == {amount}\n"
            "    return out\n"
        )
        make_orders(20).write_parquet(root / "orders.parquet")
        (root / "pipefault.yaml").write_text(
            "version: 1\npipeline:\n  callable: job:transform\n  engine: spark\n"
            "  input: orders.parquet\nscenarios:\n  - {type: shuffle_rows}\n"
            "assertions:\n  - {type: row_count, min: 1}\n"
        )
        configs.append(str(root / "pipefault.yaml"))

    in_new_process(
        make_project(),
        f"""
for config in {configs!r}:
    report = run_suite(load_config(Path(config)))
    assert report.baseline.status != "failed", report
""",
    )


def test_a_project_file_named_like_a_standard_module_does_not_break_the_worker(
    make_project: MakeProject, tmp_path: Path
) -> None:
    (tmp_path / "random.py").write_text("raise RuntimeError('not the standard one')\n")
    project = spark_project(
        make_project, "return df.withColumn('x', F.udf(lambda i: i, 'int')('order_id'))"
    )

    in_new_process(project, "report = run()\nassert report.status == 'passed', report\n")
