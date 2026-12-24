"""Promises every scenario makes, checked on generated data.

To cover a new scenario, add one entry to ``SCENARIOS``.
"""

import polars as pl
import pytest
from hypothesis import given
from hypothesis import strategies as st
from polars.testing import assert_frame_equal

from pipefault.scenarios.base import Scenario, scenario_rng
from pipefault.scenarios.duplicates import DuplicateRows
from pipefault.scenarios.null_spike import NullSpike

SCENARIOS: list[Scenario] = [
    DuplicateRows(fraction=0.3),
    DuplicateRows(id="by_key", fraction=0.3, keys=["group"]),
    NullSpike(columns=["number"], fraction=0.3),
    NullSpike(id="several_columns", columns=["group", "number", "value"], fraction=0.3),
]

# "group" always holds at least one value, so every scenario has something to act on.
frames = st.lists(
    st.tuples(
        st.sampled_from(["a", "b", "c"]) | st.none(),
        st.integers(-1000, 1000) | st.none(),
        st.floats(allow_nan=True, allow_infinity=True) | st.none(),
    ),
    max_size=40,
).map(
    lambda rows: pl.DataFrame(
        [("a", 0, 0.0), *rows],
        schema={"group": pl.String, "number": pl.Int64, "value": pl.Float64},
        orient="row",
    )
)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
@given(frame=frames, seed=st.integers(0, 2**32))
def test_scenario_promises(scenario: Scenario, frame: pl.DataFrame, seed: int) -> None:
    before = frame.clone()
    scenario.check_input(frame)

    first = scenario.apply(frame, scenario_rng(seed, scenario.id))
    second = scenario.apply(frame, scenario_rng(seed, scenario.id))

    assert_frame_equal(first.frame, second.frame)
    assert_frame_equal(frame, before)
    assert first.rows_affected >= 1
    if first.frame.height == frame.height:
        untouched = [c for c in frame.columns if c not in first.columns_affected]
        assert_frame_equal(first.frame.select(untouched), frame.select(untouched))
