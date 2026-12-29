"""What a query reads, and which columns can go to DuckDB and back."""

import os
import signal
import subprocess
import sys
import threading
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import polars as pl
import pytest
from polars.testing import assert_frame_equal

if not os.environ.get("PIPEFAULT_REQUIRE_SQL"):
    pytest.importorskip("duckdb")
    pytest.importorskip("pyarrow")

from pipefault.engines import get_engine
from pipefault.engines.duckdb import Query, table_names
from pipefault.errors import BadReturnError, ConfigError


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select 1", []),
        ("select * from orders", ["orders"]),
        ("-- a note; with a semicolon\nselect * from orders; -- the end\n", ["orders"]),
        (
            'select * from "dev"."main"."orders" o join raw.customers c using (id)',
            ["dev.main.orders", "raw.customers"],
        ),
        ("select * from Orders union all select * from ORDERS", ["Orders"]),
        ("from t where a in (select a from main.t union select a from memory.main.T)", ["t"]),
        ("with o as (select * from orders) select * from o", ["orders"]),
        ("with orders as (select * from orders) select * from orders", ["orders"]),
        ("with orders as (select * from raw.orders) select * from orders", ["raw.orders"]),
        ("with a as materialized (select * from t) select * from a", ["t"]),
        ("with a as (select 1), b as (select * from a) select * from b", []),
        ("with recursive n as (select 1 i union all select i + 1 from n) select * from n", []),
        ("with a as (select * from t) select * from a union all select * from u", ["t", "u"]),
        ("select * from (with a as (select 1) select * from a) x join a on true", ["a"]),
        ("select * from t where id in (select id from u)", ["t", "u"]),
        ("select (select max(id) from u) from t", ["t", "u"]),
    ],
)
def test_lists_the_tables_and_not_the_names_of_steps(sql: str, expected: list[str]) -> None:
    assert sorted(table_names(sql, "a.sql")) == expected


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("select a\nfrom t\nwhre x", 'syntax error at or near "x" in line 3'),
        ("select top 5 * from t", "in line 1. The query must be in DuckDB's SQL"),
        ("select * from {{ ref('orders') }}", "target/compiled"),
        ("{% set x = 1 %} select 1", "target/compiled"),
        ("select 1; select 2", "2 statements"),
        ("-- nothing yet\n", "no statement"),
        ("create table t as select 1", "Only SELECT"),
        ("pivot t on a using sum(b)", "Only SELECT"),
    ],
)
def test_says_what_is_wrong_with_the_query(sql: str, message: str) -> None:
    with pytest.raises(ConfigError, match=r"a\.sql") as caught:
        table_names(sql, "a.sql")
    assert message in caught.value.message


def test_every_supported_type_survives_the_trip() -> None:
    frame = pl.DataFrame(
        {
            "whole": [1, None],
            "small": pl.Series([1, None], dtype=pl.UInt8),
            "number": [1.5, None],
            "text": ["a", None],
            "flag": [True, None],
            "day": [date(2026, 1, 1), None],
            "at": [datetime(2026, 1, 1, 5), None],
            "zoned": [datetime(2026, 1, 1, tzinfo=UTC), None],
            "clock": [time(5), None],
            "price": pl.Series([Decimal("1.10"), None], dtype=pl.Decimal(10, 2)),
            "list": [[1], None],
            "nothing": pl.Series([None, None], dtype=pl.String),
        }
    )
    engine = get_engine("duckdb")
    engine.check_input(frame)

    assert_frame_equal(engine.to_polars(engine.to_native(frame)), frame)


@pytest.mark.parametrize(
    "column",
    [pl.Series("took", [timedelta(hours=1)]), pl.Series("huge", [1], dtype=pl.Int128)],
    ids=["duration", "int128"],
)
def test_a_column_that_does_not_fit_is_named(column: pl.Series) -> None:
    frame = pl.DataFrame({"fine": [1]}).with_columns(column)
    with pytest.raises(ConfigError, match=f"column '{column.name}'") as caught:
        get_engine("duckdb").check_input(frame)
    assert caught.value.path == "pipeline.input"


def test_columns_that_differ_only_in_case_are_refused() -> None:
    # DuckDB takes them for one name and renames the second, so a query would read the wrong one.
    frame = pl.DataFrame({"Amount": [5], "amount": [100]})
    engine = get_engine("duckdb")
    for give in (engine.check_input, engine.to_native):  # a fault can add such a column too
        with pytest.raises(ConfigError, match="'Amount' and 'amount'"):
            give(frame)


def test_ctrl_c_stops_the_run(request: pytest.FixtureRequest) -> None:
    # A shell makes the programs it starts in the background ignore Ctrl-C.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    request.addfinalizer(lambda: signal.signal(signal.SIGINT, before))
    # DuckDB raises an error of its own, which would pass for a failure of the query.
    endless = "select sum(a.range * b.range) from range(10000000) a, range(10000000) b"
    query = Query("a.sql", endless, ("t",), {}, {})
    timer = threading.Timer(0.5, signal.raise_signal, [signal.SIGINT])
    timer.start()
    with pytest.raises(KeyboardInterrupt):
        query(pl.DataFrame({"a": [1]}).to_arrow())


def test_the_calendar_does_not_depend_on_the_computer() -> None:
    code = (
        "import polars as pl\nfrom datetime import UTC, datetime\n"
        "from pipefault.engines.duckdb import Query\n"
        "table = pl.DataFrame({'a': [datetime(2026, 3, 1, tzinfo=UTC)]}).to_arrow()\n"
        "query = Query('a.sql', 'select year(a) as y from t', ('t',), {}, {})\n"
        "print(query(table).to_pylist())"
    )
    thai = os.environ | {"LANG": "th_TH.UTF-8", "LC_ALL": "th_TH.UTF-8"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], env=thai, capture_output=True, text=True, timeout=120
    )
    assert done.stdout.strip() == "[{'y': 2026}]", done.stderr


def test_a_result_with_a_repeated_name_is_refused() -> None:
    import pyarrow as pa

    table = pa.table([[1], [2]], names=["total", "total"])
    with pytest.raises(BadReturnError, match="more than one column named 'total'"):
        get_engine("duckdb").to_polars(table)


@pytest.mark.parametrize("missing", ["duckdb", "pyarrow"])
def test_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    monkeypatch.setitem(sys.modules, missing, None)
    with pytest.raises(ConfigError, match=r"pipefault\[sql\]") as caught:
        get_engine("duckdb")
    assert caught.value.path == "pipeline.engine"
