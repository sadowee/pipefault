"""The configs that ``pipefault init`` writes: an example, or guesses from a function's result."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations

import polars as pl
import yaml

from pipefault.assertions.baseline import MatchesBaseline
from pipefault.config import PipelineConfig, is_query
from pipefault.errors import ConfigError
from pipefault.scenarios.base import Scenario
from pipefault.scenarios.batch import TruncatedBatch
from pipefault.scenarios.duplicates import DuplicateRows
from pipefault.scenarios.events import ShuffleRows
from pipefault.scenarios.null_spike import NullSpike

_DUPLICATES = """\
  # The source sends some rows twice.
  - type: duplicate_rows
    fraction: 0.05
"""
_SHUFFLED = """\
  # The rows arrive in a different order.
  - type: shuffle_rows
"""
_TRUNCATED = """\
  # The load stops part of the way through.
  - type: truncated_batch
    keep_fraction: 0.5
"""

STARTER_CONFIG = f"""\
# What to break, and what must still hold afterwards.
# Edit the lines marked CHANGE, then run: pipefault run

version: 1

pipeline:
  # CHANGE: your function, as file.py:function. It takes and returns a Polars dataframe.
  # Imports and paths start from this file's directory.
  callable: pipelines.orders:transform
  # CHANGE: a Parquet or CSV file of test data. It is never modified.
  input: data/orders.parquet

run:
  seed: 42

scenarios:
{_DUPLICATES}
{_SHUFFLED}
{_TRUNCATED}
assertions:
  # Checked after every scenario.
  - type: not_null
    columns: [order_id]         # CHANGE: columns of your function's output

  - type: unique
    columns: [order_id]         # CHANGE

  # Repeated or reordered rows must not change the result.
  - type: matches_baseline
    keys: [order_id]            # CHANGE: the columns that identify one output row
"""

_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_./-]*")
_PATTERN = re.compile(r"\*|\^.*\$", re.DOTALL)
"""Names that Polars reads as a selection of columns."""
_MOST_KEYS = 3
_MOST_COMBINED = 8
"""How many columns to combine, so that a wide result does not take minutes."""


@dataclass(frozen=True)
class Suggestion:
    text: str
    """The config file."""
    keys: tuple[str, ...]
    """The columns that seem to identify a row of the result. Empty if none do."""
    notes: list[str]
    """What was left out, and why."""


def suggest(
    pipeline: PipelineConfig, source: pl.DataFrame, first: pl.DataFrame, second: pl.DataFrame
) -> Suggestion:
    """Write a config from the input and the results of two runs on it. It holds no data values."""
    keys = find_keys(first, source)
    names = _yaml(keys)
    notes = []

    faults: list[tuple[Scenario, str]] = [
        (DuplicateRows(type="duplicate_rows", fraction=0.05), _DUPLICATES),
        (ShuffleRows(type="shuffle_rows"), _SHUFFLED),
        (TruncatedBatch(type="truncated_batch", keep_fraction=0.5), _TRUNCATED),
    ]
    in_input = tuple(key for key in keys if key in source.columns)
    if in_input:
        spike = f"""\
  # The columns that identify a row of your result are sometimes empty in the input.
  - type: null_spike
    columns: {_yaml(in_input)}
    fraction: 0.05
"""
        faults.append((NullSpike(type="null_spike", columns=in_input, fraction=0.05), spike))
    elif keys:
        notes.append("Left out null_spike: the input has no column with the name of the key.")
    scenarios = [text for scenario, text in faults if _fits(scenario, source)]

    if not keys:
        notes.append(
            "Left out most checks: no columns seem to identify a row of the result. "
            "The file says how to add them."
        )
        checks = [
            """\
  # No columns seem to identify one row of your result, so this checks only that it has rows.
  # It does not notice a wrong value. If you know such columns, add not_null, unique and
  # matches_baseline for them.
  - type: row_count
    min: 1
"""
        ]
    else:
        checks = [
            f"""\
  # GUESS: these columns identify one row of your result, which had no nulls or repeats in them.
  - type: not_null
    columns: {names}

  - type: unique
    columns: {names}
"""
        ]
        if problem := _why_not_compared(keys, first, second):
            notes.append(f"Left out matches_baseline: {problem}.")
            checks.append(f"""\
  # No matches_baseline, which compares the result with a clean run: {problem}.
""")
        else:
            checks.append(f"""\
  # GUESS: repeated or reordered rows must not change the result.
  - type: matches_baseline
    keys: {names}
""")

    faults_text, checks_text = "\n".join(scenarios), "\n".join(checks)
    todo = "Read the lines marked GUESS" if keys else "Read it"
    engine = "" if pipeline.engine == "polars" else f"  engine: {pipeline.engine}\n"
    if pipeline.dialect != "duckdb":
        engine += f"  dialect: {pipeline.dialect}\n"
    tables = "".join(
        f"    {_plain(name)}: {_plain(path.as_posix())}\n" for name, path in pipeline.tables.items()
    )
    if tables:
        tables = f"  # The query also reads these. They get no faults.\n  tables:\n{tables}"
    source_code = "query" if is_query(pipeline.callable) else "function"
    text = f"""\
# Suggested by pipefault init from the result of your {source_code}.
# {todo}, then run: pipefault run

version: 1

pipeline:
  callable: {_plain(pipeline.callable)}
{engine}  input: {_plain(pipeline.input.as_posix())}
{tables}
run:
  seed: 42

scenarios:
{faults_text}
assertions:
{checks_text}"""
    return Suggestion(text, keys, notes)


def _why_not_compared(
    keys: tuple[str, ...], first: pl.DataFrame, second: pl.DataFrame
) -> str | None:
    compare = MatchesBaseline(type="matches_baseline", keys=keys)
    try:
        outcome = compare.evaluate_baseline(second, first)
    except KeyboardInterrupt:
        raise
    except BaseException:  # Polars panics are not Exceptions
        return "a column of the result cannot be compared"
    return "two runs gave different results" if outcome.state == "failed" else None


def find_keys(output: pl.DataFrame, source: pl.DataFrame) -> tuple[str, ...]:
    """The fewest columns that identify one row of ``output``. A guess from one dataset."""
    if output.height < 2:  # anything identifies a single row
        return ()

    usable = [
        column.name
        for column in output
        if column.name
        and not _PATTERN.fullmatch(column.name)
        and _can_identify(column.dtype)
        and column.null_count() == 0
    ]
    # A total or a count can be unique by accident, so first look for a key only among columns
    # that hold values of the input. Its times come last, for the same reason.
    own = [name for name in usable if _is_from(output, source, name)]
    own.sort(key=lambda name: output[name].dtype.is_temporal())
    everything = own + [name for name in usable if name not in own]
    return _fewest(output, own) or _fewest(output, everything)


def _fewest(output: pl.DataFrame, names: list[str]) -> tuple[str, ...]:
    for count in range(1, _MOST_KEYS + 1):
        for keys in combinations(names if count == 1 else names[:_MOST_COMBINED], count):
            if not output.select(keys).is_duplicated().any():
                return keys
    return ()


def _is_from(output: pl.DataFrame, source: pl.DataFrame, name: str) -> bool:
    if source.schema.get(name) != output[name].dtype:
        return False
    return output.select(name).join(source.select(name), on=name, how="anti").is_empty()


def _can_identify(dtype: pl.DataType) -> bool:
    return dtype.is_integer() or dtype in (
        pl.String,
        pl.Categorical,
        pl.Enum,
        pl.Date,
        pl.Datetime,
    )


def _fits(scenario: Scenario, source: pl.DataFrame) -> bool:
    try:
        scenario.check_input(source)
    except ConfigError:
        return False
    return True


def _plain(name: str) -> str:
    return _yaml([name])[1:-1]


def _yaml(names: Iterable[str]) -> str:
    """A list on one line. Names are the user's data, so all but plain ones are quoted."""
    names = list(names)
    return yaml.safe_dump(
        names,
        default_flow_style=True,
        default_style=None if all(map(_PLAIN.fullmatch, names)) else '"',
        allow_unicode=True,
        width=sys.maxsize,
    ).strip()
