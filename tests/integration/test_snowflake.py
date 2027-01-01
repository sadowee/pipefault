"""The whole tool with Snowflake's SQL: in a dbt project, in a plain file, and in the report."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from tests.integration.test_cli_init import invoke

from pipefault.config import load_config

if not os.environ.get("PIPEFAULT_REQUIRE_SNOWFLAKE"):
    pytest.importorskip("sqlglot")
    duckdb = pytest.importorskip("duckdb")
    pytest.importorskip("pyarrow")
    if int(duckdb.__version__.split(".")[0]) < 2:
        pytest.skip("needs DuckDB 2.0", allow_module_level=True)

MODEL = """
select c.customer_id, c.region, {{ total('o.amount') }} as revenue
from {{ ref('orders') }} o left join {{ source('raw', 'customers') }} c using (customer_id)
"""
FINISHED = """
with latest as (
    select order_id, customer_id, nvl(details:amount::number(12, 2), 0) as amount
    from DEV.PUBLIC.orders
    qualify row_number() over (partition by order_id order by updated_at desc) = 1
),
tags as (
    select order_id, count(f.value::string) as tags
    from DEV.PUBLIC.orders, lateral flatten(input => details:tags) f
    group by all
)
select c.customer_id, iff(c.region is null, 'none', c.region) as region,
    sum(latest.amount) as revenue, sum(tags.tags) as tags
from latest join tags using (order_id) left join RAW.SHOP.customers c using (customer_id)
group by 1, 2
"""
COMMAND = ("run", "models/revenue.sql", "data/orders.csv")
QUOTED = "SECRET-7"


@pytest.fixture(autouse=True)
def _in_a_dbt_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for folder in ("models", "data", "target"):
        Path(folder).mkdir()
    Path("dbt_project.yml").write_text("name: shop\n")
    Path("models/revenue.sql").write_text(MODEL)
    write_manifest(FINISHED)
    start = datetime(2026, 1, 1)
    pl.DataFrame(
        {
            "order_id": range(100),
            "customer_id": [f"c{i % 5}" for i in range(100)],
            "updated_at": [start + timedelta(hours=i) for i in range(100)],
            "details": [
                json.dumps({"amount": i % 7 + 0.5, "tags": ["a", QUOTED]}) for i in range(100)
            ],
        }
    ).write_csv("data/orders.csv")
    pl.DataFrame({"customer_id": [f"c{i}" for i in range(5)], "region": ["EU"] * 5}).write_csv(
        "data/customers.csv"
    )


def write_manifest(finished: str, adapter: str = "snowflake") -> None:
    node = {
        "package_name": "shop",
        "resource_type": "model",
        "original_file_path": "models/revenue.sql",
        "raw_code": MODEL.strip(),
        "compiled_code": finished,
    }
    manifest = {
        "metadata": {"adapter_type": adapter, "project_name": "shop"},
        "nodes": {"model.shop.revenue": node},
    }
    Path("target/manifest.json").write_text(json.dumps(manifest))


def write_plain(sql: str) -> None:
    Path("dbt_project.yml").unlink()
    Path("models/revenue.sql").write_text(sql)


def test_one_command_runs_a_dbt_model() -> None:
    first = invoke(*COMMAND)

    assert first.exit_code in (0, 1), first.output
    pipeline = load_config(Path("pipefault.yaml")).config.pipeline
    assert pipeline.dialect == "snowflake"
    assert pipeline.callable == "models/revenue.sql"
    assert set(pipeline.tables) == {"RAW.SHOP.customers"}
    assert "translated from Snowflake" in first.stdout
    assert "sqlglot" in first.stdout
    assert QUOTED not in first.output + Path("pipefault.yaml").read_text()

    again = invoke("run")
    assert again.exit_code == first.exit_code
    (report, *_) = Path(".pipefault/runs").glob("*/report.md")
    assert "translated from Snowflake" in report.read_text(encoding="utf-8")


def test_a_fault_in_a_model_is_caught() -> None:
    write_manifest("select order_id, dateadd(day, 1, updated_at) as due from DEV.PUBLIC.orders")
    Path("suite.yaml").write_text(
        "version: 1\npipeline:\n  callable: models/revenue.sql\n  engine: duckdb\n"
        "  dialect: snowflake\n  input: data/orders.csv\nscenarios:\n"
        "  - {type: duplicate_rows, fraction: 0.05}\n"
        "assertions:\n  - {type: unique, columns: [order_id]}\n"
    )
    result = invoke("run", "-c", "suite.yaml")
    assert result.exit_code == 1, result.output
    assert "unique(order_id)" in result.stdout


def test_a_plain_file_says_which_sql_it_is() -> None:
    write_plain("select order_id, iff(order_id > 1, 1, 0) as later from orders")

    without = invoke(*COMMAND)
    assert without.exit_code == 3
    assert "For Snowflake's SQL, set the dialect to snowflake" in " ".join(without.stderr.split())
    assert not Path("pipefault.yaml").exists()

    given = invoke(*COMMAND, "--dialect", "snowflake")
    assert given.exit_code in (0, 1), given.output
    assert load_config(Path("pipefault.yaml")).config.pipeline.dialect == "snowflake"
    assert invoke(*COMMAND).exit_code == given.exit_code  # the config knows
    other = invoke(*COMMAND, "--dialect", "duckdb")
    assert other.exit_code == 2
    assert "dialect: snowflake" in other.stderr


def test_init_takes_the_dialect_too() -> None:
    write_plain("select order_id, nvl(customer_id, '') as customer from orders")
    created = invoke("init", *COMMAND[1:], "--dialect", "snowflake")
    assert created.exit_code == 0, created.output
    assert "dialect: snowflake" in Path("pipefault.yaml").read_text()


def test_a_translation_we_have_not_tested_is_named() -> None:
    write_plain("select order_id, jarowinkler_similarity(customer_id, 'c1') as near from orders")
    result = invoke(*COMMAND, "--dialect", "snowflake")
    assert result.exit_code in (0, 1), result.output
    assert "not tested by pipefault: JAROWINKLER_SIMILARITY" in result.stdout

    Path("pipefault.yaml").unlink()
    Path("models/revenue.sql").write_text("select order_id from orders")
    assert "not tested" not in invoke(*COMMAND, "--dialect", "snowflake").stdout


def test_an_old_model_is_not_run() -> None:
    invoke(*COMMAND)
    Path("models/revenue.sql").write_text(MODEL + "-- new")
    result = invoke("run")
    assert result.exit_code == 2
    assert "has changed since dbt compile" in " ".join(result.stderr.split())


def test_a_dbt_project_for_duckdb_is_not_translated() -> None:
    write_manifest("select order_id, 7 // 2 as half from main.orders", "duckdb")
    result = invoke(*COMMAND)
    assert result.exit_code in (0, 1), result.output
    assert "dialect" not in Path("pipefault.yaml").read_text()
    assert "Snowflake" not in result.stdout


def test_a_config_for_another_database_than_the_project() -> None:
    Path("suite.yaml").write_text(
        "version: 1\npipeline: {callable: models/revenue.sql, engine: duckdb, "
        "input: data/orders.csv}\nscenarios:\n  - {type: shuffle_rows}\n"
        "assertions:\n  - {type: row_count, min: 1}\n"
    )
    result = invoke("run", "-c", "suite.yaml")
    assert result.exit_code == 2
    assert "pipeline.dialect" in result.stderr
    assert "has to be snowflake" in " ".join(result.stderr.split())


def test_the_dialect_needs_a_query() -> None:
    alone = invoke("run", "--dialect", "snowflake")
    assert alone.exit_code == 2
    assert "--dialect" in alone.stderr

    Path("steps.py").write_text("def transform(orders):\n    return orders\n")
    function = invoke("run", "steps.py", "data/orders.csv", "--dialect", "snowflake")
    assert function.exit_code == 2
    assert "only for a .sql file" in " ".join(function.stderr.split())


@pytest.mark.parametrize("missing", ["sqlglot", "duckdb"])
def test_says_what_to_install(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    monkeypatch.setitem(__import__("sys").modules, missing, None)
    result = invoke(*COMMAND)
    assert result.exit_code == 2
    assert "pipefault[snowflake]" in result.stderr


def test_an_error_that_quotes_a_value_stays_hidden() -> None:
    write_manifest("select order_id, details:tags[1]::int as n from orders")
    result = invoke(*COMMAND)
    assert result.exit_code == 3
    assert QUOTED not in result.output
    assert "translated from Snowflake" in " ".join(result.stderr.split())
