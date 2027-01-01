"""Snowflake's SQL gives the same results in DuckDB, or is refused."""

# ruff: noqa: S608

import os
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import polars as pl
import pytest

if not os.environ.get("PIPEFAULT_REQUIRE_SNOWFLAKE"):
    pytest.importorskip("sqlglot")
    duckdb = pytest.importorskip("duckdb")
    pytest.importorskip("pyarrow")
    if int(duckdb.__version__.split(".")[0]) < 2:
        pytest.skip("needs DuckDB 2.0", allow_module_level=True)

from tests.unit.snowflake_cases import ERROR, QUERIES, VALUES, as_query

from pipefault.engines import get_engine
from pipefault.engines.duckdb import Query
from pipefault.engines.snowflake import TESTED, parts, translate
from pipefault.errors import ConfigError

T = pl.DataFrame(
    {
        "k": [1],
        "z": [0],
        "s": ["abc"],
        "n": [Decimal("7.50")],
        "x": [2.0],
        "y": [2.5],
        "b": [True],
        "d": [date(2026, 1, 31)],
        "ts": [datetime(2026, 1, 31, 10)],
        "nil": pl.Series([None], dtype=pl.Int64),
        "j": ["[1,2]"],
        "e": ["[]"],
        "v": ['{"name":"bob","no":null,"n":5,"items":[{"x":1},{"x":2}],"in":{"a":3}}'],
    }
)
"""The table ``t`` as it arrives from a file, with JSON as text."""


def run(sql: str) -> Any:
    query = Query("a.sql", translate(sql, "a.sql").sql, ("t",), {}, {}, "snowflake")
    return query(get_engine("duckdb").to_native(T))


def rows(sql: str) -> list[tuple[Any, ...]]:
    result = run(sql)
    return list(zip(*([plain(v) for v in c.to_pylist()] for c in result.columns), strict=True))


def plain(value: Any) -> Any:
    if isinstance(value, Decimal | float):
        return round(float(value), 6)
    return value


@pytest.mark.parametrize(("sql", "expected"), VALUES)
def test_an_expression_gives_what_snowflake_gives(sql: str, expected: Any) -> None:
    import duckdb

    if expected == ERROR:
        with pytest.raises(duckdb.Error):
            rows(f"select {sql} as r from t")
        return
    ((value,),) = rows(f"select {sql} as r from t")
    assert value == expected
    assert isinstance(value, datetime) == isinstance(expected, datetime)


@pytest.mark.parametrize(("sql", "expected"), QUERIES)
def test_a_query_gives_what_snowflake_gives(sql: str, expected: list[tuple[Any, ...]]) -> None:
    assert rows(sql) == expected


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("select upper(v:name) from t", "v:name is JSON"),
        ("select k from t where v:name = 'bob'", "as in v:name::string"),
        ("select k from t where v['name'] = 'bob'", "is JSON"),
        ("select split(s, ',')[0] || 'x' from t", "is JSON"),
        ("select upper(f.value) from t, lateral flatten(input => t.j) f", "f.value is JSON"),
        ("select upper(value) from t, table(flatten(t.j))", "value is JSON"),
        ("with a as (select v:name as name from t) select upper(name) from a", "name is JSON"),
        (
            "with a as (select v:name as x from t), b as (select x as y from a)"
            " select k from b where y = 'bob'",
            "y is JSON",
        ),
        ("select object_keys(v) from t", "object_keys"),
        ("select object_construct('a', s) from t", "object_construct"),
        ("with a(x) as (select v:name from t) select upper(x) from a", "x is JSON"),
        ("select upper(x) from (select v:name from t) as a(x)", "x is JSON"),
        ("select upper(parse_json(s)) from t", "is JSON"),
        ("select lower(try_parse_json(s)) from t", "is JSON"),
        ("select f.value::int from t, lateral flatten(t.j, mode => 'ARRAY') f", "input and outer"),
        ("select d + interval '1 day, 2 hours' from t", "more than one unit"),
        ("select d + INTERVAL '3' days from t", "write interval '3 days'"),
        ("select soundex(s) from t", "SOUNDEX"),
        ("select to_char(k, '9,999.00') from t", "format"),
        ("select a\nfrom t whre x y (", "in line 2"),
        ("select 'a from t", "no end"),
    ],
)
def test_what_would_differ_is_refused(sql: str, message: str) -> None:
    with pytest.raises(ConfigError, match=r"cannot use a\.sql") as caught:
        translate(sql, "a.sql")
    assert message in caught.value.message
    assert caught.value.path == "pipeline.callable"


@pytest.mark.parametrize(
    "sql",
    [
        "select v:name from t",
        "select v:name as name from t",
        "select (v:name)::string from t",
        "with a as (select v:in as x from t) select x:a::int from a",
        "with a as (select v:name as name from t) select name::string as name from a",
        "with a(x) as (select v:name from t) select x::string from a",
        "select try_parse_json(s) is null from t",
        "select f.value from t left join lateral flatten(input => t.j) f",
    ],
)
def test_json_may_be_converted_later(sql: str) -> None:
    assert rows(sql)


def test_what_counts_as_tested_is_what_these_tests_cover() -> None:
    import sqlglot

    queries = [f"select {sql} as r from t" for sql, _ in VALUES] + [sql for sql, _ in QUERIES]
    covered = set().union(*(parts(sqlglot.parse_one(sql, read="snowflake")) for sql in queries))
    assert sorted(covered) == sorted(TESTED)


def test_the_query_for_a_trial_account_is_snowflakes_sql() -> None:
    """In DuckDB it finds no disagreement, as in Snowflake if the table of cases is right."""
    assert rows(as_query()) == []


def test_a_comment_or_a_text_may_say_anything() -> None:
    sql = "select k from t where s <> '{%' /* was interval '3' days */"
    assert rows(sql) == [(1,)]


@pytest.mark.parametrize("version", ["29.0.1", "30.40.0", "31.0.0"])
def test_other_versions_of_sqlglot_give_other_results(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    import sqlglot

    monkeypatch.setattr(sqlglot, "__version__", version)
    with pytest.raises(ConfigError, match=r"pipefault\[snowflake\]"):
        translate("select 1", "a.sql")


def test_a_result_without_a_name_gets_the_text_of_the_query() -> None:
    result = run(
        "select k, k as a, upper(s), v:name, dateadd(day, 1, d), count(*) from t group by all"
    )
    assert result.column_names == [
        "k",
        "a",
        "UPPER(s)",
        "v:name",
        "DATEADD(DAY, 1, d)",
        "COUNT(*)",
    ]
