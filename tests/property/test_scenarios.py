"""Promises every scenario makes, checked on generated data.

To cover a new scenario, add one entry to ``SCENARIOS``.
"""

from datetime import datetime, timedelta
from typing import get_args

import polars as pl
import pytest
from hypothesis import given
from hypothesis import strategies as st
from polars.testing import assert_frame_equal

from pipefault.config import AnyScenario
from pipefault.errors import ConfigError
from pipefault.scenarios.base import Injection, Scenario, scenario_rng
from pipefault.scenarios.batch import EmptyBatch, TruncatedBatch
from pipefault.scenarios.distribution import CategoryShift, NumericShift
from pipefault.scenarios.duplicates import DuplicateRows
from pipefault.scenarios.events import LateEvents, ShuffleRows
from pipefault.scenarios.null_spike import NullSpike
from pipefault.scenarios.outliers import Outliers
from pipefault.scenarios.schema import AddColumn, CastColumn, DropColumn, RenameColumn

SCENARIOS: list[Scenario] = [
    DuplicateRows(fraction=0.3),
    DuplicateRows(id="by_key", fraction=0.3, keys=["group"]),
    NullSpike(columns=["number"], fraction=0.3),
    NullSpike(id="several_columns", columns=["group", "number", "value"], fraction=0.3),
    DropColumn(column="group"),
    AddColumn(column="added", value=True),
    RenameColumn(column="number", to="renamed"),
    CastColumn(column="number", to="String"),
    CastColumn(id="cast_invalid_to_null", column="value", to="Int64", invalid="null"),
    EmptyBatch(),
    TruncatedBatch(keep_fraction=0.5),
    LateEvents(column="at", delay="2d", fraction=0.3),
    ShuffleRows(),
    NumericShift(column="reading", shift_std=1),
    NumericShift(id="scale_whole_numbers", column="count", scale=2),
    NumericShift(id="multiply", column="reading", multiply_by=1000),
    CategoryShift(column="group", to="z", fraction=0.3),
    Outliers(column="reading", fraction=0.3),
    Outliers(id="outliers_whole_numbers", column="count", fraction=0.3),
]

SCHEMA = pl.Schema(
    {
        "group": pl.String(),
        "number": pl.Int64(),
        "value": pl.Float64(),  # anything a float can be
        "count": pl.Int64(),  # from here on, at least three different values
        "reading": pl.Float64(),
        "at": pl.Datetime("us"),
    }
)
START = datetime(2026, 1, 1)

groups = st.sampled_from(["a", "b", "c"]) | st.none()
numbers = st.integers(-1000, 1000) | st.none()
floats = st.floats(allow_nan=True, allow_infinity=True) | st.none()
odd_floats = st.sampled_from([None, float("nan"), float("inf"), float("-inf")])


@st.composite
def usable_frames(draw: st.DrawFn) -> pl.DataFrame:
    """Frames that every scenario in ``SCENARIOS`` can act on."""
    rows: list[tuple[object, ...]] = [
        ("a", 0, 0.0, i, i * 1.5, START + timedelta(hours=i)) for i in range(3)
    ]
    for i in range(3, 3 + draw(st.integers(0, 30))):
        usable = draw(st.booleans())
        rows.append(
            (
                draw(groups),
                draw(numbers),
                draw(floats),
                i * 7 if usable else None,
                i * -1.5 if usable else draw(odd_floats),
                START - timedelta(hours=i) if usable else None,
            )
        )
    return pl.DataFrame(rows, schema=SCHEMA, orient="row")


@st.composite
def awkward_frames(draw: st.DrawFn) -> pl.DataFrame:
    """Few rows or none, in which any column may be constant or all null."""
    height = draw(st.integers(0, 5))

    def column(values: st.SearchStrategy[object]) -> list[object]:
        if draw(st.booleans()):
            return [draw(values)] * height
        return draw(st.lists(values, min_size=height, max_size=height))

    times = st.sampled_from([START, START + timedelta(days=1), None])
    data = [column(values) for values in (groups, numbers, floats, numbers, floats, times)]
    return pl.DataFrame(dict(zip(SCHEMA, data, strict=True)), schema=SCHEMA)


def differs(injection: Injection, clean: pl.DataFrame) -> bool:
    return injection.frame.schema != clean.schema or not injection.frame.equals(clean)


def test_every_configurable_scenario_is_covered() -> None:
    configurable = get_args(get_args(AnyScenario)[0])

    assert {type(scenario) for scenario in SCENARIOS} == set(configurable)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
@given(frame=usable_frames(), seed=st.integers(0, 2**32))
def test_scenario_promises(scenario: Scenario, frame: pl.DataFrame, seed: int) -> None:
    before = frame.clone()
    scenario.check_input(frame)

    first = scenario.apply(frame, scenario_rng(seed, scenario.id))
    second = scenario.apply(frame, scenario_rng(seed, scenario.id))

    assert_frame_equal(first.frame, second.frame)
    assert_frame_equal(frame, before)
    assert differs(first, frame)
    assert first.rows_affected >= 1
    if first.frame.height == frame.height:
        untouched = [c for c in frame.columns if c not in first.columns_affected]
        assert_frame_equal(
            first.frame.select(untouched),
            frame.select(untouched),
            check_row_order=scenario.type != "shuffle_rows",  # changes order and nothing else
        )


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
@given(frame=awkward_frames(), seed=st.integers(0, 2**32))
def test_accepted_input_never_breaks_a_fault(
    scenario: Scenario, frame: pl.DataFrame, seed: int
) -> None:
    try:
        scenario.check_input(frame)
    except ConfigError:
        return  # refusing is fine; accepting and then failing or doing nothing is not

    assert differs(scenario.apply(frame, scenario_rng(seed, scenario.id)), frame)
