"""The whole tool with a .sql file: one command, the same verdicts, and errors that help."""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest
from tests.conftest import MakeProject
from tests.integration.test_cli_init import invoke
from tests.integration.test_spark import (
    ALL_FAULTS,
    POLARS_REVENUE,
    REVENUE_CHECKS,
    only,
    run,
    verdicts,
)

from pipefault import runner
from pipefault.config import load_config
from pipefault.demo.data import make_orders
from pipefault.engines import get_engine
from pipefault.models import Status, SuiteReport
from pipefault.runner import run_suite

if not os.environ.get("PIPEFAULT_REQUIRE_SQL"):
    pytest.importorskip("duckdb")
    pytest.importorskip("pyarrow")

QUOTED = "SECRET-7"
REVENUE = """
select o.customer_id, c.region, sum(o.amount) as revenue
from orders o left join customers c using (customer_id)
group by all
"""
COMMAND = ("run", "models/revenue.sql", "data/orders.csv")


@pytest.fixture(autouse=True)
def _in_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A project with a query and two tables, in the current folder."""
    monkeypatch.chdir(tmp_path)
    Path("models").mkdir()
    Path("data").mkdir()
    ids = [f"c{i % 5}" for i in range(100)]
    amounts = [i % 7 + 0.5 for i in range(100)]
    orders = pl.DataFrame({"order_id": range(100), "customer_id": ids, "amount": amounts})
    orders.with_columns(note=pl.lit(QUOTED)).write_csv("data/orders.csv")
    customers = pl.DataFrame({"customer_id": sorted(set(ids)), "region": ["EU", "US"] * 2 + ["EU"]})
    customers.write_csv("data/customers.csv")

    write_query(REVENUE)


def write_query(sql: str) -> None:
    Path("models/revenue.sql").write_text(sql, encoding="utf-8")


def suite(
    scenario: str = "{type: duplicate_rows, fraction: 0.05}", tables: str = ""
) -> SuiteReport:
    """Run the query with one scenario and a check that always holds."""
    Path("suite.yaml").write_text(
        "version: 1\npipeline:\n  callable: models/revenue.sql\n  engine: duckdb\n"
        f"  input: data/orders.csv\n{tables}scenarios:\n  - {scenario}\n"
        "assertions:\n  - {type: row_count, min: 1}\n"
    )
    return run_suite(load_config(Path("suite.yaml")))


CUSTOMERS = "  tables: {customers: data/customers.csv}\n"


def test_one_command_finds_the_joined_table_and_catches_repeats() -> None:
    first = invoke(*COMMAND)

    assert first.exit_code == 1, first.output
    assert "customers comes from data/customers.csv" in first.stdout
    assert "uses duckdb" not in first.stdout
    pipeline = load_config(Path("pipefault.yaml")).config.pipeline
    assert pipeline.callable == "models/revenue.sql"
    assert pipeline.engine == "duckdb"
    assert pipeline.tables == {"customers": Path("data/customers.csv")}
    assert QUOTED not in Path("pipefault.yaml").read_text() + first.output

    # What is new in the folder changes nothing, because the config says everything.
    Path("data/customers.parquet").write_text("not a table")
    assert invoke("run").exit_code == invoke(*COMMAND).exit_code == 1

    cleaned = "from (select distinct * from orders where customer_id is not null) o"
    write_query(REVENUE.replace("from orders o", cleaned))
    assert invoke("run").exit_code == 0


def test_init_writes_the_same_config_without_running_it() -> None:
    result = invoke("init", *COMMAND[1:])

    assert result.exit_code == 0, result.output
    text = Path("pipefault.yaml").read_text()
    assert "customers: data/customers.csv" in text
    assert "result of your query" in text
    assert not Path(".pipefault").exists()


def test_a_config_in_another_folder() -> None:
    Path("suites").mkdir()

    assert invoke(*COMMAND, "-c", "suites/a.yaml").exit_code == 1

    pipeline = load_config(Path("suites/a.yaml")).config.pipeline
    assert pipeline.callable == "../models/revenue.sql"
    assert pipeline.tables == {"customers": Path("../data/customers.csv")}
    assert invoke("run", "-c", "suites/a.yaml").exit_code == 1


def test_names_with_a_database_and_schema() -> None:
    sql = REVENUE.replace("orders o", '"dev"."main"."ORDERS" o')
    write_query(sql.replace("customers c", "raw.Customers c"))

    result = invoke(*COMMAND)

    assert result.exit_code == 1, result.output
    tables = load_config(Path("pipefault.yaml")).config.pipeline.tables
    assert tables == {"raw.Customers": Path("data/customers.csv")}


def test_one_table_under_two_names() -> None:
    also = "where o.customer_id in (select customer_id from main.customers) group by all"
    write_query(REVENUE.replace("group by all", also))
    Path("data/customers.parquet").mkdir()  # a folder is not a file for the table

    result = invoke(*COMMAND)

    assert result.exit_code == 1, result.output
    tables = load_config(Path("pipefault.yaml")).config.pipeline.tables
    assert tables == {"customers": Path("data/customers.csv")}
    config = Path("pipefault.yaml")
    config.write_text(config.read_text().replace("customers: data", "main.customers: data"))
    assert invoke("run").exit_code == 1


def test_the_only_table_needs_no_matching_name() -> None:
    write_query("select customer_id, sum(amount) as revenue from src_orders group by 1")
    assert invoke(*COMMAND).exit_code == 1


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("select * from orders join regions using (id)", "Put regions.csv or regions.parquet"),
        ("select * from sales join customers using (id)", "none of them is called orders"),
        ("select * from a.orders join b.orders using (id)", "a.orders and b.orders"),
        ("select 1 as one", "reads no table"),
        ("selct * from orders", 'syntax error at or near "selct" in line 1'),
        ("select * from {{ ref('orders') }}", "target/compiled"),
    ],
)
def test_a_query_that_cannot_start_writes_nothing(sql: str, message: str) -> None:
    write_query(sql)

    result = invoke(*COMMAND)

    assert result.exit_code == 2, result.output
    assert message in " ".join(result.stderr.split())
    assert not Path("pipefault.yaml").exists()


def test_without_duckdb_it_says_what_to_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)

    result = invoke(*COMMAND)

    assert result.exit_code == 2
    shown = " ".join(result.stderr.split())
    assert "ERROR models/revenue.sql needs DuckDB and PyArrow; install them with" in shown


def test_two_files_for_one_table() -> None:
    pl.DataFrame({"customer_id": ["c1"]}).write_parquet("data/customers.parquet")

    result = invoke(*COMMAND)

    assert result.exit_code == 2
    assert "both customers.csv and customers.parquet" in " ".join(result.stderr.split())


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("run", "models/nope.sql", "data/orders.csv"), "models/nope.sql does not exist"),
        (("init", *COMMAND[1:], "--engine", "pandas"), "engine: duckdb"),
    ],
)
def test_mistakes_in_the_command(arguments: tuple[str, ...], message: str) -> None:
    result = invoke(*arguments)

    assert result.exit_code == 2, result.output
    assert message in result.stderr


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("engine: duckdb", "engine: polars", "engine: duckdb"),
        ("models/revenue.sql", "models.revenue:f", "a .sql file"),
        ("engine: duckdb", "seed: 1", "seed"),
        ("customers: data", "regions: data", "does not read a table called regions"),
        ("  tables:\n    customers: data/customers.csv\n", "", "customers and orders"),
        ("customers: data", "orders: data/orders.csv\n    customers: data", "none is left"),
        ("customers: data/customers.csv", "customers: data/x.csv", "data/x.csv does not exist"),
    ],
)
def test_mistakes_in_the_config(old: str, new: str, message: str) -> None:
    assert invoke("init", *COMMAND[1:]).exit_code == 0
    config = Path("pipefault.yaml")
    text = config.read_text()
    assert old in text
    config.write_text(text.replace(old, new))

    result = invoke("run")

    assert result.exit_code == 2, result.output
    assert message in " ".join(result.stderr.split())


def test_a_function_cannot_have_tables(make_project: MakeProject) -> None:
    project = make_project()
    text = project.config.read_text()
    project.config.write_text(text.replace("  input:", "  tables: {a: orders.parquet}\n  input:"))

    result = invoke("run", "-c", str(project.config))

    assert result.exit_code == 2
    assert "a .sql file" in result.stderr


def test_sql_and_polars_reach_the_same_verdicts(make_project: MakeProject) -> None:
    project = make_project(
        POLARS_REVENUE, frame=make_orders(), scenarios=ALL_FAULTS, assertions=REVENUE_CHECKS
    )
    polars = run(project)
    (project.root / "revenue.sql").write_text(
        "select customer_id, sum(amount) as revenue, count(*) as orders from orders group by 1"
    )
    text = project.config.read_text()
    text = text.replace(f"{project.module}:transform", "revenue.sql\n  engine: duckdb")
    project.config.write_text(text)

    sql = run(project)

    assert len(sql.scenarios) == 13
    assert sql.baseline.status == polars.baseline.status == Status.PASSED
    assert verdicts(sql) == verdicts(polars)
    assert sql.engine == "duckdb"
    assert {"duckdb", "pyarrow"} <= set(sql.versions)


def test_totals_of_many_rows_are_always_the_same() -> None:
    # Enough rows for DuckDB to add them up in several threads, in another order each time.
    rows = 600_000
    numbers = pl.int_range(rows, eager=True)
    pl.DataFrame({"k": numbers % 500, "v": (numbers.hash(1) % 10**9) / 7}).write_parquet(
        "data/orders.parquet"
    )
    write_query("select k, sum(v) as total from orders group by k")
    engine = get_engine("duckdb")
    config = "version: 1\npipeline: {callable: models/revenue.sql, engine: duckdb, "
    config += "input: data/orders.parquet}\nscenarios: [{type: shuffle_rows}]\n"
    Path("suite.yaml").write_text(config + "assertions: [{type: row_count, min: 1}]\n")
    loaded = load_config(Path("suite.yaml"))
    query = runner._transform(loaded.config.pipeline, loaded.base_dir)
    frame = engine.to_native(pl.read_parquet("data/orders.parquet"))

    results = [engine.to_polars(query(frame)).sort("k") for _ in range(5)]

    assert all(result.equals(results[0]) for result in results)


def test_a_day_does_not_depend_on_the_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    at = [datetime(2026, 3, 1, 23, 30, tzinfo=UTC)] * 2
    pl.DataFrame({"seen": at, "id": [1, 2]}).write_parquet("data/orders.parquet")
    write_query("select id, seen::date as day from orders where seen::date <= date '2026-03-01'")

    result = invoke("init", "models/revenue.sql", "data/orders.parquet")

    assert result.exit_code == 0, result.output  # with no rows, there would be nothing to check


@pytest.mark.parametrize("name", ["read_csv('data/customers.csv')", "glob('*')"])
def test_a_query_reaches_no_other_file(name: str) -> None:
    write_query(f"select * from orders, {name}")  # noqa: S608

    result = invoke(*COMMAND)

    assert result.exit_code == 3
    assert "PermissionException" in result.stderr


def test_an_unknown_column_or_function_is_named() -> None:
    write_query("select nope from orders")
    unknown = invoke(*COMMAND)
    assert unknown.exit_code == 3
    assert '"nope" not found' in unknown.stderr
    assert "models/revenue.sql" in unknown.stderr

    write_query("select iff(amount > 1, 1, 0) as x from orders")
    snowflake = " ".join(invoke(*COMMAND).stderr.split())
    assert "CatalogException at models/revenue.sql: Scalar Function" in snowflake
    assert "iff does not exist. The query must be in DuckDB's SQL" in snowflake


def test_a_dropped_column_is_named_in_the_report() -> None:
    report = suite("{type: drop_column, column: amount}", CUSTOMERS)

    failure = only(report).pipeline_failure
    assert only(report).status == Status.FAILED
    assert failure is not None
    assert failure.exception_type == "BinderException"
    assert failure.location == "models/revenue.sql"
    assert "amount" in str(failure.message)


def test_an_error_that_quotes_a_value_stays_hidden() -> None:
    write_query("select cast(note as integer) as n from orders")

    result = invoke(*COMMAND)
    report = suite()

    assert result.exit_code == 3
    assert "ConversionException" in result.stderr
    assert QUOTED not in result.output + report.model_dump_json()


def test_a_query_can_reject_its_input() -> None:
    write_query(
        "select case when count(*) > count(distinct order_id) then error('repeated') "
        "else count(*) end as n from orders"
    )
    report = suite("{type: duplicate_rows, fraction: 0.05, expect: rejection}")
    assert only(report).status == Status.PASSED, report


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ("now() - now() as took", "column 'took'"),
        ("order_id, amount as order_id", "more than one column named 'order_id'"),
    ],
)
def test_a_result_that_cannot_be_read_is_the_querys_fault(result: str, message: str) -> None:
    write_query(f"select {result} from orders")  # noqa: S608

    shown = invoke(*COMMAND)

    assert shown.exit_code == 3
    assert message in " ".join(shown.stderr.split())


def test_the_report_lists_the_joined_files() -> None:
    invoke(*COMMAND)

    folder = next(Path(".pipefault/runs").iterdir())
    joined = json.loads((folder / "report.json").read_text())["tables"]["customers"]
    assert (joined["path"], joined["rows"]) == ("data/customers.csv", 5)
    assert f"sha256 {joined['sha256'][:12]}" in (folder / "report.md").read_text()


def test_a_joined_file_that_changes_during_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def checksum(path: Path) -> str:
        seen.append(path.name)
        return f"{path.name} {seen.count(path.name) if path.name == 'customers.csv' else 0}"

    monkeypatch.setattr(runner, "file_sha256", checksum)

    report = suite(tables=CUSTOMERS)

    assert report.exit_code == 4
    assert "data/customers.csv changed during the run" in str(report.error)


def test_a_byte_order_mark_is_not_part_of_the_query() -> None:
    write_query("\ufeff" + REVENUE + ";\n-- the end")
    assert invoke(*COMMAND).exit_code == 1
