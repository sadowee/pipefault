"""Transformations that are a ``.sql`` file with one query, run by DuckDB.

The query becomes a function from one Arrow table to another, so nothing else in pipefault needs
to know about SQL. The faults go into one of its tables. The others are loaded as they are.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl

from pipefault.config import DialectName, PipelineConfig
from pipefault.dbt import find_model, is_template
from pipefault.engines.polars import PolarsEngine
from pipefault.engines.snowflake import HELPERS, translate
from pipefault.errors import BadReturnError, ConfigError
from pipefault.loading import load_frame, shown_path

_QUERY = "pipeline.callable"
_TABLES = "pipeline.tables"
_TEMPLATE = "it is a template. Use the SQL that dbt makes of it, in target/compiled"
NOT_DUCKDB = "The query must be in DuckDB's SQL. For Snowflake's SQL, set the dialect to snowflake"
Name = tuple[str, ...]
"""A table's name in parts, as in ``("dev", "main", "orders")``."""


class DuckDBEngine(PolarsEngine):
    """Every run has a database of its own, so there is nothing to close."""

    name = "duckdb"

    def __init__(self) -> None:
        try:
            import duckdb
            import pyarrow
        except ImportError as error:
            raise ConfigError(
                'needs DuckDB and PyArrow; install them with pip install "pipefault[sql]", or '
                '"pipefault[snowflake]" for Snowflake\'s SQL',
                "pipeline.engine",
            ) from error
        self.versions = {"duckdb": str(duckdb.__version__), "pyarrow": str(pyarrow.__version__)}
        self._breakdowns = (
            duckdb.OutOfMemoryException,
            duckdb.FatalException,
            duckdb.InternalException,
        )
        self._about_names = (duckdb.BinderException, duckdb.CatalogException)

    def is_breakdown(self, error: BaseException) -> bool:
        return isinstance(error, self._breakdowns)

    def explain(self, error: BaseException) -> str | None:
        # DuckDB looks up every name before it reads a row, so these quote only the query.
        if not isinstance(error, self._about_names):
            return None
        return str(error).splitlines()[0].partition(" Error: ")[2].rstrip("!") or None

    def check_input(self, frame: pl.DataFrame) -> None:
        _check_columns(frame, "pipeline.input")

    def to_native(self, frame: pl.DataFrame) -> Any:
        _refuse_same_names(frame, "pipeline.input")  # a fault can add or rename a column
        return frame.to_arrow()

    def to_polars(self, result: Any) -> pl.DataFrame:
        names = result.column_names
        if repeated := [name for name, count in Counter(names).items() if count > 1]:
            listed = ", ".join(f"'{name}'" for name in repeated)
            raise BadReturnError(f"the query returned more than one column named {listed}")
        return pl.DataFrame({name: _to_series(name, result.column(name)) for name in names})


def _to_series(name: str, column: Any) -> pl.Series:
    try:
        return pl.Series(pl.from_arrow(column))
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions. The text can quote a value.
        raise BadReturnError(
            f"column '{name}' has type {column.type}, which pipefault cannot read. "
            "Convert it, for example a length of time with date_diff() or epoch()."
        ) from error


def _refuse_same_names(frame: pl.DataFrame, setting: str) -> None:
    """DuckDB would rename the second column, and the query would read the first in its place."""
    seen: dict[str, str] = {}
    for name in frame.columns:
        if (first := seen.setdefault(name.casefold(), name)) != name:
            raise ConfigError(
                f"columns '{first}' and '{name}' have the same name in SQL, which ignores upper "
                "and lower case; rename one of them",
                setting,
            )


def _check_columns(frame: pl.DataFrame, setting: str) -> None:
    _refuse_same_names(frame, setting)
    empty = frame.clear()  # the types decide, so no rows are needed
    if _survives(empty):
        return
    for column in empty:
        if not _survives(column.to_frame()):
            raise ConfigError(
                f"column '{column.name}' has type {column.dtype}, which cannot go to DuckDB and "
                "back",
                setting,
            )


def _survives(frame: pl.DataFrame) -> bool:
    try:
        with _database({("t",): frame.to_arrow()}) as database:
            result = database.sql("from t").to_arrow_table()
        for name in result.column_names:
            _to_series(name, result.column(name))
    except Exception:
        return False
    return True


@contextmanager
def _database(tables: dict[Name, Any], dialect: DialectName = "duckdb") -> Iterator[Any]:
    """A new database in memory that holds only ``tables`` and can reach nothing else."""
    import duckdb

    # In several threads, DuckDB adds up fractions in another order each time, so totals differ.
    database = duckdb.connect(config={"threads": 1})
    try:
        if dialect == "snowflake":
            database.execute("set ieee_floating_point_ops = false")  # 1/0 is an error
            for helper in HELPERS:
                database.execute(helper)
        _fill(database, tables)
        yield database
    except RuntimeError as error:
        # Its own error for Ctrl-C, which would otherwise pass for a failure of the query.
        if type(error) is RuntimeError and str(error) == "Query interrupted":
            raise KeyboardInterrupt from error
        raise
    finally:
        database.close()


def _fill(database: Any, tables: dict[Name, Any]) -> None:
    for i, (name, table) in enumerate(tables.items()):
        quoted = [_quote(part) for part in name]
        if len(name) == 3:
            database.execute(f"attach if not exists ':memory:' as {quoted[0]}")
        if len(name) > 1:
            database.execute(f"create schema if not exists {'.'.join(quoted[:-1])}")
        source = f"pipefault_source_{i}"
        database.register(source, table)
        database.execute(f"create table {'.'.join(quoted)} as from {source}")
        database.unregister(source)
    # Without these two, a day or a year would depend on the settings of the computer.
    database.execute("set TimeZone = 'UTC'")
    database.execute("set Calendar = 'gregorian'")
    database.execute("set python_enable_replacements = false")
    database.execute("set enable_external_access = false")
    database.execute("set lock_configuration = true")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


@dataclass(frozen=True)
class Query:
    """A query as a function of its input table."""

    file: str
    sql: str
    input: Name
    tables: dict[str, pl.DataFrame]
    """The other tables, by the names in the config."""
    names: dict[str, Name]
    dialect: DialectName = "duckdb"
    untested: tuple[str, ...] = ()
    """Parts of a translated query that pipefault's tests do not cover."""

    def __call__(self, table: Any) -> Any:
        others = {self.names[name]: frame.to_arrow() for name, frame in self.tables.items()}
        with _database({self.input: table} | others, self.dialect) as database:
            return database.sql(self.sql).to_arrow_table()


def load_query(pipeline: PipelineConfig, base_dir: Path) -> Query:
    """Read the query and the tables that the config names."""
    file, sql, untested = _read(pipeline, base_dir)
    names = table_names(sql, file, pipeline.dialect)
    by_name = {_key(name): name for name in names}
    given = {}
    for name, path in pipeline.tables.items():
        if _key(name) not in by_name:
            raise ConfigError(f"{file} does not read a table called {name}", _TABLES)
        setting = f"{_TABLES}.{name}"
        frame = load_frame(base_dir / path, base_dir, setting)
        _check_columns(frame, setting)
        given[name] = frame
    taken = {_key(name) for name in given}
    left = [name for name in names if _key(name) not in taken]
    if not left:
        raise ConfigError(
            f"every table that {file} reads is listed here, so none is left for the input", _TABLES
        )
    if len(left) > 1:
        raise ConfigError(
            f"{file} reads {_and(left)}, and only one can be the input. "
            "List the files of the others here, as in customers: data/customers.csv",
            _TABLES,
        )
    return Query(
        file,
        sql,
        names[left[0]],
        given,
        {name: names[by_name[_key(name)]] for name in given},
        pipeline.dialect,
        untested,
    )


def find_tables(pipeline: PipelineConfig, base_dir: Path) -> dict[str, Path]:
    """The files of the tables that the query joins, looked for next to the input."""
    file, sql, _ = _read(pipeline, base_dir)
    names = table_names(sql, file, pipeline.dialect)
    data = pipeline.input
    if not names:
        raise ConfigError(f"{file} reads no table, so there is nothing to put faults into")
    inputs = [name for name, parts in names.items() if _is_called(data, parts)]
    if len(inputs) > 1:
        raise ConfigError(
            f"{file} reads {_and(inputs)}, and {data.name} could be either. "
            "Give the data file the name of only one of them"
        )
    if not inputs and len(names) > 1:
        raise ConfigError(
            f"{file} reads {_and(names)}, but none of them is called {data.stem}. "
            "Give the data file the name of its table"
        )
    others = {name: parts for name, parts in names.items() if len(names) > 1 and name not in inputs}
    folder = base_dir / data.parent
    files = [
        path
        for path in folder.glob("*")
        if path.suffix.lower() in (".csv", ".parquet") and path.is_file()
    ]
    found = {name: [f for f in files if _is_called(f, parts)] for name, parts in others.items()}
    if missing := [others[name][-1] for name in others if not found[name]]:
        needed = _and(f"{name}.csv or {name}.parquet" for name in missing)
        raise ConfigError(f"{file} also reads {_and(missing)}. Put {needed} next to {data.name}")
    for paths in found.values():
        if len(paths) > 1:
            both = _and(path.name for path in paths)
            raise ConfigError(
                f"next to {data.name} there are both {both}. Move all but one of them away"
            )
    return {name: data.parent / paths[0].name for name, paths in found.items()}


def _is_called(file: Path, name: Name) -> bool:
    return file.stem.casefold() == name[-1].casefold()


def _and(names: Any) -> str:
    return " and ".join(sorted(names))


def _read(pipeline: PipelineConfig, base_dir: Path) -> tuple[str, str, tuple[str, ...]]:
    """The file's name, its query in DuckDB's SQL, and what the translation has not tested."""
    path = base_dir / pipeline.callable
    shown = shown_path(path, base_dir)
    if not path.is_file():
        raise ConfigError(f"{shown} does not exist", _QUERY)
    try:
        sql = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read {shown} ({type(error).__name__})", _QUERY) from error
    model = find_model(path)
    if model:
        sql = model.sql
        if model.dialect != pipeline.dialect:
            raise ConfigError(
                f"the dbt project is for {model.dialect}, so this has to be {model.dialect}",
                "pipeline.dialect",
            )
    if pipeline.dialect == "snowflake":
        if not model and is_template(sql):
            raise ConfigError(f"cannot use {shown}: {_TEMPLATE}", _QUERY)
        translation = translate(sql, shown)
        return shown, translation.sql, translation.untested
    return shown, sql, ()


def table_names(sql: str, file: str, dialect: DialectName = "duckdb") -> dict[str, Name]:
    """The tables that a query reads, as it writes them. This does not run it."""
    import duckdb

    with closing(duckdb.connect()) as database:
        row = database.execute("select json_serialize_sql(?::varchar)", [sql]).fetchone()
    tree = json.loads(row[0]) if row else {}
    if tree.get("error"):
        reason = tree.get("error_message")
        if dialect == "snowflake":
            reason = f"DuckDB cannot read its translation from Snowflake's SQL. {reason}"
        elif is_template(sql):
            reason = _TEMPLATE
        elif str(tree.get("position", "")).isdigit():
            # DuckDB counts bytes.
            line = sql.encode()[: int(tree["position"])].count(b"\n") + 1
            reason = f"{reason} in line {line}. {NOT_DUCKDB}"
        raise ConfigError(f"cannot use {file}: {reason}", _QUERY)
    count = len(tree.get("statements", []))
    if count != 1:
        problem = f"{count} statements" if count else "no statement"
        raise ConfigError(f"{file} has {problem}, and needs exactly one", _QUERY)
    names: dict[str, Name] = {}
    for name in _tables(tree, frozenset()):
        names.setdefault(_key(".".join(name)), name)
    return {".".join(name): name for name in names.values()}


def _key(name: str) -> str:
    """The same for every way to write one table. ``memory`` and ``main`` are the defaults."""
    return name.casefold().removeprefix("memory.").removeprefix("main.")


def _tables(node: Any, steps: frozenset[str]) -> Iterator[Name]:
    """Every table below ``node``. ``steps`` are the names that ``with`` gave to other queries.

    The names of fields change between versions of DuckDB, so this follows every one of them. If
    it still misses a table, the query fails, because its database does not have it.
    """
    if isinstance(node, list):
        for item in node:
            yield from _tables(item, steps)
    if not isinstance(node, dict):
        return
    if node.get("type") == "RECURSIVE_CTE_NODE":
        steps |= {str(node.get("cte_name")).casefold()}
    for step in (node.get("cte_map") or {}).get("map", []):
        yield from _tables(step.get("value"), steps)  # it does not see itself or later ones
        steps |= {step["key"].casefold()}
    if node.get("type") == "BASE_TABLE":
        parts = (node.get("catalog_name"), node.get("schema_name"), node["table_name"])
        name = tuple(str(part) for part in parts if part)
        if len(name) > 1 or name[0].casefold() not in steps:
            yield name
    for field, value in node.items():
        if field != "cte_map":
            yield from _tables(value, steps)
