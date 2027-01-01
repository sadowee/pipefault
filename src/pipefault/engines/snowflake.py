"""Snowflake's SQL as DuckDB's. This translates a query, and runs nothing.

SQLGlot does most of it. What it gets wrong is corrected here or refused, so that a difference
we know of never passes for a result. ``tests/unit/snowflake_cases.py`` holds the evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pipefault.errors import ConfigError

if TYPE_CHECKING:
    from sqlglot import exp

_QUERY = "pipeline.callable"

HELPERS = (
    # Snowflake's text for a value: JSON without quotes, 2.0 as 2, and times with milliseconds.
    """create macro pipefault_text(x) as case when typeof(x) like '%[]' then to_json(x)::text
        else case typeof(x)
        when 'JSON' then json_extract_string(case typeof(x) when 'JSON' then x::text end, '$')
        when 'DOUBLE' then regexp_replace(x::text, '\\.0$', '')
        when 'FLOAT' then regexp_replace(x::text, '\\.0$', '')
        when 'TIMESTAMP' then
            strftime(case typeof(x) when 'TIMESTAMP' then x::text end::timestamp,
                '%Y-%m-%d %H:%M:%S.%g')
        else x::text end end""",
    """create macro pipefault_short(x, size) as
        case when length(x) > size then error('the text is too long for its type') else x end""",
    """create macro pipefault_json(x) as
        case when typeof(x) in ('VARCHAR', 'JSON') then x::text::json else to_json(x) end""",
    """create macro pipefault_items(x) as case when json_type(pipefault_json(x))
        in ('ARRAY', 'OBJECT') then pipefault_json(x) else '[]'::json end""",
    """create macro pipefault_size(x) as case json_type(pipefault_json(x))
        when 'ARRAY' then json_array_length(pipefault_json(x)) end""",
    # DuckDB rounds 2.5 to 2, and JSON cannot always go to a number.
    """create macro pipefault_whole(x) as case
        when typeof(x) in ('DOUBLE', 'FLOAT') then round(x::double)::bigint
        when typeof(x) = 'JSON' then pipefault_text(x)::bigint
        else x::bigint end""",
    """create macro pipefault_item(x, i) as json_extract(pipefault_json(x),
        case when typeof(i) = 'VARCHAR' then '$."' || i || '"' else '$[' || i || ']' end)""",
    # DuckDB turns a day into a time when it adds to it or rounds it down.
    """create macro pipefault_like(x date, y) as y::date, (x timestamp, y) as y,
        (x timestamptz, y) as y, (x varchar, y) as y""",
)
"""Functions that a translated query may call."""

_WHOLE_DAYS = {"DAY", "WEEK", "MONTH", "QUARTER", "YEAR"}
_UNITS = {"MM": "MONTH", "MON": "MONTH", "Q": "QUARTER", "DD": "DAY", "W": "WEEK"} | dict.fromkeys(
    ("Y", "YY", "YYYY"), "YEAR"
)
_REFUSED = {
    "JSONKeys": "object_keys",
    # DuckDB keeps the keys without a value, and writes an object in another way.
    "Struct": "object_construct",
    "JSONObject": "object_construct_keep_null",
    "StarMap": "object_construct(*)",
}
_DATE_FORMAT = re.compile(r"(YYYY|YY|MMMM|MM|MON|DD|DY|HH24|HH12|MI|SS|AM|PM|[-/:., T])+", re.I)

TESTED = frozenset(
    """
    ::BIGINT ::BOOLEAN ::CHAR ::DATE ::DECIMAL ::DOUBLE ::INT ::TEXT ::TIME ::TIMESTAMP
    ::TIMESTAMPNTZ ::VARCHAR ABS ADD ADD_MONTHS ALIAS AND ANY ANY_VALUE APPROX_DISTINCT
    ARG_MAX ARG_MIN ARRAY ARRAY_AGG ARRAY_SIZE ARRAY_TO_STRING AVG BETWEEN BITWISEAND BOOLEAN
    BRACKET CASE CAST CEIL COALESCE COLUMN CONCAT CONCAT_WS CONTAINS CONVERT_TIMEZONE COUNT
    COUNT_IF CTE CURRENT_DATE CURRENT_TIMESTAMP DATATYPEPARAM DATEDIFF DATE_ADD
    DATE_FROM_PARTS DATE_TRUNC DAY DAYNAME DAYOFWEEK_ISO DAY_OF_WEEK DECODE_CASE DENSE_RANK
    DISTINCT DIV DPIPE ENDS_WITH EQ EQUAL_NULL ESCAPE EXCEPT EXISTS EXP EXPLODE EXTRACT
    FIRST_VALUE FLOOR FROM GREATEST GROUP GROUP_CONCAT GT GTE HAVING HOUR IDENTIFIER IF ILIKE
    IN INITCAP INTERSECT INTERVAL IS JOIN JSONPATH JSONPATHKEY JSONPATHROOT JSONPATHSUBSCRIPT
    JSON_EXTRACT KWARG LAG LAST_DAY LATERAL LEAD LEAST LEFT LENGTH LIKE LIMIT LITERAL LN LOG
    LOGICAL_AND LOGICAL_OR LOWER LT MAX MD5 MEDIAN MIN MINUTE MOD MODE MONTH MONTHNAME MUL NEG
    NEQ NOT NULL NULLIF NULLSAFENEQ NVL2 OFFSET OR ORDER ORDERED PAD PAREN PARSE_JSON
    PERCENTILE_CONT PIVOT POWER QUALIFY QUARTER RANK RAWSTRING REGEXP_COUNT REGEXP_EXTRACT
    REGEXP_INSTR REGEXP_LIKE REGEXP_REPLACE REPEAT REPLACE REVERSE RIGHT ROLLUP ROUND
    ROW_NUMBER SELECT SHA2 SIGN SPLIT SPLIT_PART SQRT STAR STARTS_WITH STDDEV STR_POSITION SUB
    SUBQUERY SUBSTRING SUM TABLE TABLEALIAS TABLEFROMROWS TIMESTAMP_FROM_PARTS TIMESTAMP_TRUNC
    TIME_TO_STR TO_BOOLEAN TO_CHAR TO_DOUBLE TO_NUMBER TO_TIMESTAMP TO_TIMESTAMP_NTZ TRANSLATE
    TRIM TRUNC TRY_CAST TS_OR_DS_TO_DATE TUPLE UNION UPPER VALUES VAR WEEK_OF_YEAR WHERE
    WINDOW WINDOWSPEC WITH WITHINGROUP YEAR
    """.split()  # noqa: SIM905
)
"""The parts of SQL that the table of expressions in the tests covers."""


@dataclass(frozen=True)
class Translation:
    sql: str
    untested: tuple[str, ...]
    """What the query uses that is not in ``TESTED``."""


def version() -> str:
    """SQLGlot's version, or ``ConfigError`` if what a translation needs is missing or too old."""
    try:
        import duckdb
        import sqlglot

        ours = [int(part) for part in str(sqlglot.__version__).split(".")[:2]]
        if int(duckdb.__version__.split(".")[0]) >= 2 and [30, 41] <= ours < [31]:
            return str(sqlglot.__version__)
    except ImportError:
        pass
    raise ConfigError(
        "Snowflake's SQL needs SQLGlot 30.41 or newer, but not 31, and DuckDB 2.0 or newer; "
        'install them with pip install "pipefault[snowflake]"',
        "pipeline.dialect",
    )


def translate(sql: str, file: str) -> Translation:
    version()
    import sqlglot
    from sqlglot import errors

    try:
        statements = [tree for tree in sqlglot.parse(sql, read="snowflake") if tree]
    except errors.ParseError as error:
        first = error.errors[0]
        raise _refusal(file, f"{first['description']} in line {first['line']}") from error
    except errors.TokenError as error:
        raise _refusal(file, "a quote or a comment has no end") from error
    _refuse_split_intervals(sql, file)
    untested = sorted(set().union(*map(parts, statements)) - TESTED)
    for tree in statements:
        _refuse_what_differs(tree, file)
    try:
        translated = [
            _corrected(tree).sql("duckdb", unsupported_level=errors.ErrorLevel.RAISE)
            for tree in statements
        ]
    except errors.UnsupportedError as error:
        raise _refusal(file, str(error).splitlines()[0]) from error
    return Translation(";\n".join(translated), tuple(untested))


def parts(tree: exp.Expression) -> set[str]:
    """The names of everything a query uses: functions, types and the kinds of clause."""
    from sqlglot import exp

    names = set()
    for node in tree.walk():
        if isinstance(node, exp.Anonymous):
            names.add(node.name.upper())
        elif isinstance(node, exp.DataType):
            names.add(f"::{getattr(node.this, 'value', node.this)}")
        elif isinstance(node, exp.Func):
            names.add(node.sql_name())
        else:
            names.add(node.key.upper())
    return names


def _refusal(file: str, reason: str) -> ConfigError:
    return ConfigError(f"cannot use {file}: {reason}", _QUERY)


def _refuse_split_intervals(sql: str, file: str) -> None:
    """``interval '3' days`` turns a date into a time, and ``interval '3 days'`` does not.

    SQLGlot reads both as the same, so only the text of the query tells them apart.
    """
    import sqlglot

    words = [token.text for token in sqlglot.tokenize(sql, read="snowflake")]
    for word, count, unit in zip(words, words[1:], words[2:], strict=False):
        phrase = f"{word} {count} {unit}"
        if re.fullmatch(r"interval [-+]?\d+ (day|week)s?", phrase, re.I):
            raise _refusal(file, f"write interval '{count} {unit}', with the unit in the quotes")


def _refuse_what_differs(tree: exp.Expression, file: str) -> None:
    """Refuse what would give another result than Snowflake, without an error."""
    from sqlglot import exp

    for node in tree.walk():
        if name := _REFUSED.get(type(node).__name__):
            raise _refusal(file, f"pipefault cannot translate Snowflake's {name}")
    values = _json_values(tree)
    for node in values:
        parent, child = node.parent, node
        while isinstance(parent, exp.Paren):
            parent, child = parent.parent, parent
        read_further = isinstance(parent, exp.JSONExtract | exp.Bracket) and parent.this is child
        in_flatten = isinstance(parent, exp.Explode) or (
            isinstance(parent, exp.Kwarg) and isinstance(parent.parent, exp.Explode)
        )
        is_null = isinstance(parent, exp.Is) and isinstance(parent.expression, exp.Null)
        if not (read_further or in_flatten or is_null or _is_column_of_result(child)) and not (
            isinstance(parent, exp.Cast | exp.ToChar | exp.ArraySize) and parent.this is child
        ):
            written = _written(node)
            raise _refusal(
                file,
                f"{written} is JSON, which has to be converted where it is used, "
                f"as in {written}::string",
            )


def _written(node: exp.Expression) -> str:
    """As in the query, where SQLGlot would write ``get_path(v, 'name')`` for ``v:name``."""
    from sqlglot import exp

    if isinstance(node, exp.JSONExtract):
        path = node.expression.sql("duckdb").strip("'").removeprefix("$").removeprefix(".")
        return f"{_written(node.this)}:{path}"
    return str(node.sql("snowflake"))


def _is_column_of_result(node: exp.Expression) -> bool:
    from sqlglot import exp

    if isinstance(node.parent, exp.Alias):
        node = node.parent
    return isinstance(node.parent, exp.Select) and node.arg_key == "expressions"


def _json_values(tree: exp.Expression) -> list[exp.Expression]:
    """Everything that is certainly JSON, also where a later step reads it by name."""
    from sqlglot import exp

    sources = (exp.JSONExtract, exp.Bracket, exp.ParseJSON)
    found = {id(node): node for node in tree.find_all(*sources)}
    flattened = {
        source.alias_or_name.casefold()
        for source in tree.find_all(exp.Lateral, exp.TableFromRows)
        if isinstance(source.this, exp.Explode)
    }
    names: set[str] = set()
    while True:
        for column in tree.find_all(exp.Column):
            table, name = column.table.casefold(), column.name.casefold()
            if name in names or (
                flattened and name == "value" and (not table or table in flattened)
            ):
                found[id(column)] = column
        # Only the steps before the last one can be read again.
        later = {
            node.parent.alias.casefold()
            for node in found.values()
            if isinstance(node.parent, exp.Alias)
            and _is_column_of_result(node)
            and node.parent.parent_select is not None
            and node.parent.parent_select is not tree
        }
        # As in with a(x) as (select v:name from t).
        for listed in tree.find_all(exp.CTE, exp.Subquery):
            alias, query = listed.args.get("alias"), listed.this
            if alias and alias.columns and isinstance(query, exp.Select):
                later |= {
                    name.name.casefold()
                    for name, column in zip(alias.columns, query.expressions, strict=False)
                    if id(column.unalias()) in found
                }
        if later <= names:
            return list(found.values())
        names |= later


def _name_results(tree: exp.Expression) -> None:
    """A result without a name gets the text in the query, and not that of a correction."""
    from sqlglot import exp

    for select in tree.find_all(exp.Select):
        named = [
            column
            if isinstance(column, exp.Alias | exp.Column | exp.Star)
            else exp.alias_(column, _written(column), quoted=True)
            for column in select.expressions
        ]
        select.set("expressions", named)


def _corrected(tree: exp.Expression) -> exp.Expression:
    _name_results(tree)
    # From the inside out, so that what goes into a correction is correct already.
    for node in reversed(list(tree.walk())):
        corrected = _correct(node)
        if corrected is not node:
            node.replace(corrected)
    return tree


def _correct(node: exp.Expression) -> exp.Expression:
    """What a part of Snowflake's query has to be, where SQLGlot's own answer is wrong."""
    from sqlglot import exp

    if type(node) is exp.Cast and node.to.this in exp.DataType.TEXT_TYPES:
        text = _call("text", node.this)
        return _call("short", text, node.to.expressions[0].this) if node.to.expressions else text
    if type(node) is exp.Cast and node.to.this in exp.DataType.INTEGER_TYPES:
        return _call("whole", node.this)
    if isinstance(node, exp.TryCast) and node.to.this in exp.DataType.INTEGER_TYPES:
        node.set("to", exp.DataType.build("bigint"))
    elif isinstance(node, _takes_text()):
        node.set("this", _as_text(node.this))
    if isinstance(node, exp.ToChar):
        pattern = node.args.get("format")
        if pattern is None:
            return _call("text", node.this)
        return _as_date_text(node.this, pattern) or node
    if isinstance(node, exp.DPipe):
        for side in ("this", "expression"):
            node.set(side, _as_text(node.args[side]))
    elif isinstance(node, exp.Concat | exp.ConcatWs):
        node.set("expressions", [_as_text(part) for part in node.expressions])
    elif isinstance(node, exp.JSONExtract):
        # Not with ->, which DuckDB can take for a function of its own.
        path = exp.Literal.string(node.expression.sql("duckdb").strip("'").replace("''", "'"))
        return exp.Anonymous(this="json_extract", expressions=[_call("json", node.this), path])
    elif isinstance(node, exp.ArraySize):
        return _call("size", node.this)
    elif isinstance(node, exp.Anonymous) and len(node.expressions) == 1:
        # SQLGlot leaves these as they are when it cannot tell the type of the column.
        if node.name.upper() in ("TO_TIMESTAMP", "TO_TIMESTAMP_NTZ"):
            return exp.cast(node.expressions[0], "timestamp")
        if node.name.upper() in ("TRY_TO_TIMESTAMP", "TRY_TO_TIMESTAMP_NTZ"):
            return exp.TryCast(this=node.expressions[0], to=exp.DataType.build("timestamp"))
    elif isinstance(node, exp.Bracket):
        return _call("item", node.this, node.expressions[0])
    elif isinstance(node, exp.DateTrunc | exp.TimestampTrunc) and _unit(node) in _WHOLE_DAYS:
        node.set("unit", exp.var(_unit(node)))
        return _call("like", node.this.copy(), node.copy())
    elif isinstance(node, exp.DateAdd):
        return _add(node, node.expression, node)
    elif isinstance(node, exp.Add | exp.Sub) and isinstance(node.expression, exp.Interval):
        count = node.expression.this
        if isinstance(node, exp.Sub):
            count = exp.Neg(this=exp.cast(count, "int"))
        return _add(node, count, node.expression)
    elif isinstance(_aggregate(node), exp.GroupConcat) and not _is_inside(node):
        return _listagg(node)
    elif isinstance(_aggregate(node), exp.ArrayAgg) and not _is_inside(node):
        return exp.Coalesce(this=node.copy(), expressions=[exp.Array()])
    elif isinstance(node, exp.Lateral | exp.TableFromRows) and isinstance(node.this, exp.Explode):
        return _flatten(node)
    elif isinstance(node, exp.Join) and isinstance(node.this, exp.Lateral) and node.side:
        node.set("on", node.args.get("on") or exp.true())
    return node


def _aggregate(node: exp.Expression) -> exp.Expression:
    """What ``over (...)`` or ``within group (...)`` belongs to."""
    from sqlglot import exp

    while isinstance(node, exp.Window | exp.WithinGroup):
        node = node.this
    return node


def _is_inside(node: exp.Expression) -> bool:
    from sqlglot import exp

    return isinstance(node.parent, exp.Window | exp.WithinGroup) and node.parent.this is node


def _takes_text() -> tuple[type[exp.Expression], ...]:
    """Functions of a text, which Snowflake also gives numbers and times as text."""
    from sqlglot import exp

    return (
        exp.Length,
        exp.MD5,
        exp.SHA2,
        exp.Upper,
        exp.Lower,
        exp.Left,
        exp.Right,
        exp.Substring,
        exp.Pad,
        exp.SplitPart,
        exp.Replace,
        exp.Trim,
    )


def _call(helper: str, *arguments: exp.Expression) -> exp.Expression:
    from sqlglot import exp

    return exp.Anonymous(this=f"pipefault_{helper}", expressions=list(arguments))


def _as_text(node: exp.Expression) -> exp.Expression:
    from sqlglot import exp

    return node if node.is_string or isinstance(node, exp.DPipe) else _call("text", node)


def _as_date_text(value: exp.Expression, pattern: exp.Expression) -> exp.Expression | None:
    """``to_char`` of a day or a time. SQLGlot has to be told that it is not a number."""
    import sqlglot
    from sqlglot import exp

    if not pattern.is_string or not _DATE_FORMAT.fullmatch(pattern.name):
        return None
    call = exp.Anonymous(
        this="to_char", expressions=[exp.cast(value.copy(), "timestamp"), pattern.copy()]
    )
    return sqlglot.parse_one(call.sql("snowflake"), read="snowflake")


def _unit(node: exp.Expression) -> str:
    unit = node.args.get("unit")
    name = unit.name.upper().removesuffix("S") if unit else ""
    return _UNITS.get(name, name)


def _add(node: exp.Expression, count: exp.Expression, interval: exp.Expression) -> exp.Expression:
    from sqlglot import exp
    from sqlglot.errors import UnsupportedError

    unit = _unit(interval)
    if not unit:
        raise UnsupportedError("pipefault cannot translate an interval of more than one unit")
    if unit not in _WHOLE_DAYS:
        return node
    start = exp.cast(node.this, "timestamp") if node.this.is_string else node.this
    added = exp.Interval(this=exp.Paren(this=count), unit=exp.var(unit))
    return _call("like", start.copy(), exp.Add(this=start.copy(), expression=added))


def _listagg(node: exp.Expression) -> exp.Expression:
    """Collect first and write as text after that, so that 10 is sorted after 9."""
    import sqlglot
    from sqlglot import exp

    node = node.copy()
    texts = _aggregate(node)
    values = exp.ArrayAgg(this=texts.this)
    between = (texts.args.get("separator") or exp.Literal.string("")).sql("duckdb")
    if texts is node:
        node = values
    else:
        texts.replace(values)
    return sqlglot.parse_one(
        f"coalesce(array_to_string(list_transform({node.sql('duckdb')}, "
        f"lambda value: pipefault_text(value)), {between}), '')",
        read="duckdb",
    )


def _flatten(node: exp.Expression) -> exp.Expression:
    """Snowflake's ``flatten`` as a query on DuckDB's ``json_each``."""
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import UnsupportedError

    given = [node.this.this, *node.this.expressions]
    options = {a.this.name.lower(): a.expression for a in given if isinstance(a, exp.Kwarg)}
    if not options.keys() <= {"input", "outer"}:
        raise UnsupportedError("pipefault can translate only input and outer of flatten")
    value = options.get("input", given[0])
    json = _call("json", value.copy()).sql("duckdb")
    items = _call("items", value).sql("duckdb")
    rows = (
        f"select case json_type({json}) when 'OBJECT' then key end as key, "  # noqa: S608
        f"case json_type({json}) when 'ARRAY' then key::int end as index, value "
        f"from json_each({items})"
    )
    if "outer" in options and options["outer"].sql().lower() == "true":
        empty = f"not exists (select 1 from json_each({items}))"  # noqa: S608
        rows += f" union all select null, null, null where {empty}"
    return exp.Lateral(
        this=sqlglot.parse_one(rows, read="duckdb").subquery(),
        alias=exp.TableAlias(this=exp.to_identifier(node.alias or "flattened")),
    )
