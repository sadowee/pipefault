"""What Snowflake returns for an expression.

This comes from its documentation and from what we know of it, not from running it in Snowflake.

Each query runs on the table ``t`` of ``TABLE``. ``ERROR`` means that Snowflake stops with one.
This is also what ``python -m tests.unit.snowflake_cases`` turns into a query for a trial account.
"""

# ruff: noqa: S608

from datetime import date, datetime, time
from typing import Any

ERROR = "ERROR"

TABLE = """
select 1 as k, 0 as z, 'abc' as s, 7.5::number(10, 2) as n, 2.0::float as x, 2.5::float as y,
    true as b,
    '2026-01-31'::date as d, '2026-01-31 10:00:00'::timestamp_ntz as ts, null::int as nil,
    parse_json('[1,2]') as j, parse_json('[]') as e,
    parse_json('{"name":"bob","no":null,"n":5,"items":[{"x":1},{"x":2}],"in":{"a":3}}') as v
"""

VALUES: list[tuple[str, Any]] = [
    # Choices and nulls
    ("iff(k > 0, 1, 0)", 1),
    ("iff(nil, 1, 0)", 0),
    ("nvl(nil, 5)", 5),
    ("nvl2(nil, 1, 2)", 2),
    ("ifnull(nil, 2)", 2),
    ("coalesce(nil, 2)", 2),
    ("zeroifnull(nil)", 0),
    ("nullifzero(z)", None),
    ("nullif(k, 1)", None),
    ("equal_null(nil, null)", True),
    ("nil is distinct from 1", True),
    ("decode(k, 1, 'a', 'b')", "a"),
    ("decode(nil, null, 'a', 'b')", "a"),
    ("case when nil = 1 then 1 else 0 end", 0),
    ("case k when 1 then 'a' end", "a"),
    ("greatest(k, nil)", None),
    ("least(k, nil)", None),
    ("greatest(k, 2)", 2),
    ("greatest_ignore_nulls(k, nil)", 1),
    ("nil in (1, 2)", None),
    ("k not in (2, null)", None),
    ("k between 0 and 1 and not (k <> 1 or k >= 2)", True),
    # Numbers
    ("1/2", 0.5),
    ("k/2", 0.5),
    ("k/z", ERROR),
    ("mod(5, z)", ERROR),
    ("5 % z", ERROR),
    ("div0(k, z)", 0),
    ("div0null(k, nil)", 0),
    ("sqrt(k - 2)", ERROR),
    ("sqrt(4)", 2),
    ("ln(z)", ERROR),
    ("ln(k)", 0),
    ("round(2.5)", 3),
    ("round(-2.5)", -3),
    ("round(n, 0)", 8),
    ("round(1.005, 2)", 1.01),
    ("trunc(2.7)", 2),
    ("ceil(1.2)", 2),
    ("floor(-1.2)", -2),
    ("sign(-3)", -1),
    ("abs(-3)", 3),
    ("mod(-5, 3)", -2),
    ("square(3)", 9),
    ("power(2, 3)", 8),
    ("exp(0)", 1),
    ("log(10, 100)", 2),
    ("bitand(5, 3)", 1),
    ("n - 0.5 + 1 * 2", 9),
    # Conversions
    ("5::number(38, 0)", 5),
    ("1.5::int", 2),
    ("y::int", 3),
    ("cast(-y as bigint)", -3),
    ("(k * 0.5::float)::integer", 1),
    ("y::number", 3),
    ("'2.5'::int", 3),
    ("3000000000::int", 3000000000),
    ("'1.6'::int", 2),
    ("to_number('1.6')", 2),
    ("'abc'::int", ERROR),
    ("300::number(2, 0)", ERROR),
    ("try_cast('x' as int)", None),
    ("try_to_number('abc')", None),
    ("try_to_number('12')", 12),
    ("try_to_decimal('12.345', 10, 2)", 12.35),
    ("try_to_double('1.5')", 1.5),
    ("to_double('1.5')", 1.5),
    ("to_boolean('yes')", True),
    ("'t'::boolean", True),
    ("k::boolean", True),
    ("b::int", 1),
    ("k::string", "1"),
    ("k::varchar", "1"),
    ("to_varchar(k)", "1"),
    ("to_char(k)", "1"),
    ("to_varchar(b)", "true"),
    ("n::text", "7.50"),
    ("x::string", "2"),
    ("1.5::float::string", "1.5"),
    ("d::string", "2026-01-31"),
    ("ts::string", "2026-01-31 10:00:00.000"),
    ("nil::string", None),
    ("s::varchar(2)", ERROR),
    ("s::varchar(3)", "abc"),
    ("s::char(3)", "abc"),
    # Text
    ("concat(s, nil)", None),
    ("concat(s, 'd')", "abcd"),
    ("concat_ws('-', s, nil)", None),
    ("concat_ws('-', s, 'd')", "abc-d"),
    ("s || '-' || k", "abc-1"),
    ("s || nil", None),
    ("upper(lower(s))", "ABC"),
    ("initcap('ab cd')", "Ab Cd"),
    ("substr(s, 0, 2)", "ab"),
    ("substring(s, 2, 1)", "b"),
    ("left(s, 2)", "ab"),
    ("right(s, 2)", "bc"),
    ("lpad('1', 3, '0')", "001"),
    ("rpad('1', 3, '0')", "100"),
    ("trim('  a ')", "a"),
    ("trim('xax', 'x')", "a"),
    ("ltrim('0012', '0')", "12"),
    ("rtrim('axx', 'x')", "a"),
    ("length(s)", 3),
    ("length(ts)", 23),
    ("length(k)", 1),
    ("md5(k)", "c4ca4238a0b923820dcc509a6f75849b"),
    ("lpad(k, 3, '0')", "001"),
    ("left(ts, 10)", "2026-01-31"),
    ("len(s)", 3),
    ("replace(s, 'b', 'x')", "axc"),
    ("replace(s, 'b')", "ac"),
    ("reverse(s)", "cba"),
    ("repeat('a', 2)", "aa"),
    ("translate(s, 'ab', 'xy')", "xyc"),
    ("split_part('a-b', '-', 1)", "a"),
    ("split_part('a-b', '-', -1)", "b"),
    ("charindex('b', s)", 2),
    ("position('b' in s)", 2),
    ("contains(s, 'b')", True),
    ("startswith(s, 'a')", True),
    ("endswith(s, 'c')", True),
    ("s like 'a_c'", True),
    ("s ilike 'A%'", True),
    ("s ilike any ('X%', 'A%')", True),
    ("'a_b' like 'a^_b' escape '^'", True),
    ("regexp_replace('aaa', 'a', 'b')", "bbb"),
    ("regexp_like(s, 'b')", False),
    ("regexp_like(s, '.*b.*')", True),
    ("s rlike 'b'", False),
    ("regexp_substr('ab12', '[0-9]+')", "12"),
    ("regexp_count('aaa', 'a')", 3),
    ("regexp_instr(s, 'b')", 2),
    ("$$it's$$", "it's"),
    (r"'a\nb'", "a\nb"),
    ("'a' = 'A'", False),
    ("'' = ' '", False),
    ("md5('a')", "0cc175b9c0f1b6a831c399e269772661"),
    ("sha2('a')", "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb"),
    ("array_to_string(split('a,b', ','), '|')", "a|b"),
    # Days and times
    ("dateadd(day, 1, d)", date(2026, 2, 1)),
    ("dateadd('month', 1, d)", date(2026, 2, 28)),
    ("dateadd(year, -k, d)", date(2025, 1, 31)),
    ("dateadd(hour, 2, ts)", datetime(2026, 1, 31, 12)),
    ("dateadd(day, 1, ts)", datetime(2026, 2, 1, 10)),
    ("dateadd(day, nil, d)", None),
    ("timestampadd(day, 1, d)", date(2026, 2, 1)),
    ("dateadd(day, 1, '2026-01-31')", datetime(2026, 2, 1)),
    ("dateadd(day, 1, d)::string", "2026-02-01"),
    ("d + interval '1 day'", date(2026, 2, 1)),
    ("d - interval '1 month'", date(2025, 12, 31)),
    ("ts + interval '1 hour'", datetime(2026, 1, 31, 11)),
    ("add_months('2026-02-28'::date, 1)", date(2026, 3, 31)),
    ("d + 1", date(2026, 2, 1)),
    ("trunc(d, 'MM')", date(2026, 1, 1)),
    ("trunc(d, 'month')", date(2026, 1, 1)),
    ("d - 1", date(2026, 1, 30)),
    ("d - '2026-01-01'::date", 30),
    ("datediff(day, '2026-01-01'::date, d)", 30),
    ("datediff('day', d, ts)", 0),
    ("datediff(week, '2026-01-04'::date, '2026-01-05'::date)", 1),
    ("datediff(month, d, '2026-02-01'::date)", 1),
    ("datediff(year, '2025-12-31'::date, d)", 1),
    ("datediff(hour, '2026-01-31 09:59:00'::timestamp, ts)", 1),
    ("timestampdiff(day, '2026-01-01'::date, d)", 30),
    ("date_trunc('month', d)", date(2026, 1, 1)),
    ("date_trunc('week', d)", date(2026, 1, 26)),
    ("date_trunc('day', ts)", datetime(2026, 1, 31)),
    ("date_trunc('month', ts)", datetime(2026, 1, 1)),
    ("date_trunc('hour', ts)", datetime(2026, 1, 31, 10)),
    ("date_trunc(month, d)", date(2026, 1, 1)),
    ("last_day(d)", date(2026, 1, 31)),
    ("date_part('month', d)", 1),
    ("extract(year from d)", 2026),
    ("year(d)", 2026),
    ("quarter(d)", 1),
    ("month(ts)", 1),
    ("day(d)", 31),
    ("hour(ts)", 10),
    ("minute(ts)", 0),
    ("dayofweek('2026-01-04'::date)", 0),
    ("dayofweekiso('2026-01-04'::date)", 7),
    ("weekiso('2026-01-01'::date)", 1),
    ("dayname('2026-01-04'::date)", "Sun"),
    ("monthname(d)", "Jan"),
    ("date_from_parts(2026, 2, 3)", date(2026, 2, 3)),
    ("timestamp_from_parts(2026, 2, 3, 4, 5, 6)", datetime(2026, 2, 3, 4, 5, 6)),
    ("to_date('2026-01-05')", date(2026, 1, 5)),
    ("to_date('01/02/2026', 'MM/DD/YYYY')", date(2026, 1, 2)),
    ("to_date(ts)", date(2026, 1, 31)),
    ("ts::date", date(2026, 1, 31)),
    ("try_to_date('nope')", None),
    ("to_timestamp('2026-01-01 10:00:00')", datetime(2026, 1, 1, 10)),
    ("to_timestamp_ntz('2026-01-01 10:00:00')", datetime(2026, 1, 1, 10)),
    ("try_to_timestamp('nope')", None),
    ("to_timestamp_ntz(ts)", datetime(2026, 1, 31, 10)),
    ("to_timestamp(d)", datetime(2026, 1, 31)),
    ("to_time('10:00:00')", time(10)),
    ("'2026-13-01'::date", ERROR),
    ("d::timestamp_ntz", datetime(2026, 1, 31)),
    ("to_char(d, 'YYYY-MM')", "2026-01"),
    ("to_varchar(ts, 'YYYYMMDD HH24:MI:SS')", "20260131 10:00:00"),
    ("to_char('2026-01-05'::date, 'YYYYMMDD')", "20260105"),
    ("to_char(ts, 'HH12:MI AM, DY DD MON')", "10:00 AM, Sat 31 Jan"),
    (
        "convert_timezone('UTC', 'America/New_York', '2026-01-01 10:00:00'::timestamp_ntz)",
        datetime(2026, 1, 1, 5),
    ),
    ("current_timestamp() is not null and current_date is not null", True),
    # JSON
    ("v:name::string", "bob"),
    ("v:name::varchar(2)", ERROR),
    ("upper(v:name::varchar)", "BOB"),
    ("v['name']::string", "bob"),
    ("v:no::string", None),
    ("v:missing::string", None),
    ("v:missing is null", True),
    ("v:n::int", 5),
    ("parse_json('{\"a\":2.5}'):a::int", 3),
    ("v:n::number(10, 2)", 5),
    ("v:in.a::int", 3),
    ("v:items[1].x::int", 2),
    ("j[0]::int", 1),
    ("j[k]::string", "2"),
    ("split('a@b', '@')[1]::string", "b"),
    ("get_path(v, 'n')::int", 5),
    ("parse_json('{\"a\":true}'):a::boolean", True),
    ("try_parse_json('nope')", None),
    ("array_construct('a', 'b')::string", '["a","b"]'),
    ("split('a b', ' ')::string", '["a","b"]'),
    ("array_size(v:items)", 2),
    ("array_size(v:name)", None),
    ("array_size(parse_json('[]'))", 0),
    ("array_size(array_construct(1, 2))", 2),
    ("array_construct(1, 2, 3)[0]::int", 1),
]

ROWS = "(values (1, 'a', 10), (2, null, null), (2, 'b', 5), (3, 'c', 7)) as r(id, s, n)"

QUERIES: list[tuple[str, list[tuple[Any, ...]]]] = [
    # Order: nulls count as the largest
    (f"select n from {ROWS} order by n desc limit 1", [(None,)]),
    (f"select n from {ROWS} order by n limit 1", [(5,)]),
    (f"select n from {ROWS} order by n desc nulls last limit 1", [(10,)]),
    (f"select id from {ROWS} order by id limit 1 offset 1", [(2,)]),
    (f"select top 1 id from {ROWS} order by id", [(1,)]),
    (f"select row_number() over (order by n desc), n from {ROWS} order by 1 limit 1", [(1, None)]),
    # Totals
    (f"select count(*), count(n), count(distinct id) from {ROWS}", [(4, 3, 3)]),
    (f"select sum(n), min(n), max(n) from {ROWS}", [(22, 5, 10)]),
    (f"select avg(n) from {ROWS}", [(7.333333,)]),
    (f"select sum(n) from {ROWS} where id = 99", [(None,)]),
    (f"select count_if(n > 5) from {ROWS}", [(2,)]),
    (f"select boolor_agg(n > 5), booland_agg(n > 5) from {ROWS}", [(True, False)]),
    (f"select median(n) from {ROWS}", [(7,)]),
    (f"select percentile_cont(0.5) within group (order by n) from {ROWS}", [(7,)]),
    (f"select stddev(n) from {ROWS}", [(2.516611,)]),
    (f"select mode(id) from {ROWS}", [(2,)]),
    (f"select any_value(id) from {ROWS} where id = 1", [(1,)]),
    (f"select max_by(s, n), min_by(s, n) from {ROWS}", [("a", "b")]),
    (f"select approx_count_distinct(id) from {ROWS}", [(3,)]),
    (f"select array_size(array_agg(s)) from {ROWS}", [(3,)]),
    (f"select listagg(s, ',') within group (order by s desc) from {ROWS}", [("c,b,a",)]),
    (f"select listagg(distinct id, ',') within group (order by id) from {ROWS}", [("1,2,3",)]),
    (f"select listagg(s, ',') from {ROWS} where id = 99", [("",)]),
    ("select listagg(ts, ',') from t", [("2026-01-31 10:00:00.000",)]),
    ("select listagg(distinct x) within group (order by x) from t", [("2",)]),
    (f"select listagg(distinct n, ',') within group (order by n) from {ROWS}", [("5,7,10",)]),
    (
        f"select id, listagg(s, ',') within group (order by s) over (partition by id) from {ROWS}"
        " order by id limit 1 offset 1",
        [(2, "b")],
    ),
    (f"select array_size(array_agg(s)) from {ROWS} where id = 99", [(0,)]),
    # Groups
    (
        f"select id, sum(n) as total from {ROWS} group by id having total > 7 order by id",
        [(1, 10)],
    ),
    (f"select id, sum(n) from {ROWS} group by all order by 1 limit 1", [(1, 10)]),
    (f"select id, sum(n) from {ROWS} group by 1 order by 2 limit 1", [(2, 5)]),
    (
        f"select id, sum(n) from {ROWS} group by rollup (id) order by id desc limit 1",
        [(None, 22)],
    ),
    # Windows
    (
        f"select id, s from {ROWS} qualify row_number() over (partition by id order by n desc) = 1"
        " and id = 2",
        [(2, None)],
    ),
    (f"select lag(n) over (order by id, n) from {ROWS} order by id, n limit 1", [(None,)]),
    (f"select lead(id) over (order by id, n) from {ROWS} order by id, n limit 1", [(2,)]),
    (
        f"select sum(n) over (order by id rows between unbounded preceding and current row)"
        f" from {ROWS} where id <> 2 order by id",
        [(10,), (17,)],
    ),
    (
        f"select rank() over (order by id), dense_rank() over (order by id) from {ROWS}"
        " order by id desc limit 1",
        [(4, 3)],
    ),
    (
        f"select first_value(n) over (partition by id order by n desc) from {ROWS}"
        " order by id limit 1",
        [(10,)],
    ),
    # Shapes
    (f"select n + 1 as m, m + 1 as k from {ROWS} where id = 1", [(11, 12)]),
    (f"select * exclude (s) from {ROWS} where id = 1", [(1, 10)]),
    (f"select * rename (s as t) from {ROWS} where id = 1", [(1, "a", 10)]),
    (f"select distinct id from {ROWS} order by id", [(1,), (2,), (3,)]),
    (f"select id from {ROWS} minus select 1 order by 1", [(2,), (3,)]),
    (f"select id from {ROWS} intersect select 1", [(1,)]),
    ("select 1 union select 1", [(1,)]),
    ("select 1 union all select 1", [(1,), (1,)]),
    (
        f"with a as (select id, n from {ROWS}), b as (select 1 as id)"
        " select a.n from a inner join b on a.id = b.id",
        [(10,)],
    ),
    (
        f"select r.id from {ROWS} left join (select 1 as id) o using (id) where o.id is null"
        " and r.id in (select 3)",
        [(3,)],
    ),
    (f"select id from {ROWS} where exists (select 1 where id = 3)", [(3,)]),
    (
        "with recursive c(i) as (select 1 union all select i + 1 from c where i < 3)"
        " select max(i) from c",
        [(3,)],
    ),
    (
        f"select * from (select id, s, n from {ROWS} where s is not null)"
        " pivot (sum(n) for s in ('a', 'b')) order by id limit 1",
        [(1, 10, None)],
    ),
    # Lists in JSON
    ("select f.value::int from t, lateral flatten(input => t.j) f order by 1", [(1,), (2,)]),
    ("select f.index, f.value::int from t, lateral flatten(t.j) f order by 1", [(0, 1), (1, 2)]),
    ("select f.value::string from t, table(flatten(t.j)) f order by 1", [("1",), ("2",)]),
    (
        "select value:x::int from t, lateral flatten(input => v:items) order by 1",
        [(1,), (2,)],
    ),
    (
        "select f.key, f.value:a::int from t, lateral flatten(input => t.v) f where f.key = 'in'",
        [("in", 3)],
    ),
    ("select k, f.value::int from t, lateral flatten(input => t.e) f", []),
    ("select f.value::string from t, lateral flatten(input => v:name) f", []),
    ("select f.value::string from t, lateral flatten(input => v:no) f", []),
    (
        "select k, f.value::string from t, lateral flatten(input => v:name, outer => true) f",
        [(1, None)],
    ),
    ("select k, f.value::int from t, lateral flatten(input => t.e, outer => true) f", [(1, None)]),
    (
        "select f.value::string from t, lateral flatten(input => split('a,b', ',')) f order by 1",
        [("a",), ("b",)],
    ),
    (
        "with items as (select f.value as item from t, lateral flatten(input => t.v:items) f)"
        " select sum(item:x::int) from items",
        [(3,)],
    ),
]


def as_query() -> str:
    """One query for a Snowflake trial account. It lists the cases that Snowflake disagrees with.

    Cases that should stop with an error are left out, because the first would stop the rest.
    """

    def text(value: str) -> str:
        value = value.replace("\\", "\\\\").replace("\n", "\\n").replace("'", "''")
        return f"'{value}'"

    def same(sql: str, value: Any) -> str:
        if value is None:
            return f"({sql}) is null"
        if isinstance(value, bool):
            return f"({sql}) = {str(value).lower()}"
        if isinstance(value, int | float):
            return f"abs(({sql}) - ({value})) < 0.00001"
        kinds = {datetime: "::timestamp_ntz", date: "::date", time: "::time"}
        return f"({sql}) = {text(str(value))}{kinds.get(type(value), '')}"

    checks = [
        f"select {text(sql)} as expression, {same(sql, value)} as agrees from t"
        for sql, value in VALUES
        if value != ERROR
    ]
    return (
        f"with t as ({TABLE.strip()})\nselect expression from (\n"
        + "\nunion all\n".join(checks)
        + "\n) where agrees is distinct from true"
    )


if __name__ == "__main__":
    print(as_query())  # noqa: T201
