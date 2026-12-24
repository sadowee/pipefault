from datetime import date, datetime, timedelta

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import scenario_rng
from pipefault.scenarios.events import LateEvents, ShuffleRows

DAYS = [date(2026, 1, 1) + timedelta(days=i) for i in range(100)]
TIMES = [datetime(2026, 1, 1) + timedelta(days=i) for i in range(100)]


@pytest.mark.parametrize(
    "values",
    [
        pl.Series("at", DAYS),
        pl.Series("at", TIMES, dtype=pl.Datetime("ms")),
        pl.Series("at", TIMES, dtype=pl.Datetime("ns")),
        pl.Series("at", TIMES, dtype=pl.Datetime("us", "Europe/Warsaw")),
    ],
    ids=["date", "ms", "ns", "zone"],
)
def test_moves_exactly_that_share_back(values: pl.Series) -> None:
    clean = values.to_frame().with_row_index()
    scenario = LateEvents(column="at", delay="2d", fraction=0.1)

    scenario.check_input(clean)
    injection = scenario.apply(clean, scenario_rng(42, "x"))

    moved = injection.frame["at"] != clean["at"]
    assert moved.sum() == 10
    back = clean["at"].filter(moved) - injection.frame["at"].filter(moved)
    assert back.to_list() == [timedelta(days=2)] * 10
    assert injection.frame.schema == clean.schema
    assert injection.frame["index"].to_list() == list(range(100))
    assert injection.rows_affected == 10
    assert injection.columns_affected == ("at",)
    assert injection.summary == "Moved 10 values in column 'at' back by 2d"


@pytest.mark.parametrize(
    ("delay", "expected"),
    [("30s", 30), ("15m", 900), ("6h", 21600), ("1w", 604800)],
)
def test_units(delay: str, expected: int) -> None:
    clean = pl.DataFrame({"at": [datetime(2026, 1, 1)]})

    injection = LateEvents(column="at", delay=delay, fraction=1.0).apply(
        clean, scenario_rng(1, "x")
    )

    assert injection.frame["at"].to_list() == [datetime(2026, 1, 1) - timedelta(seconds=expected)]


def test_the_moved_values_are_picked_at_random() -> None:
    clean = pl.DataFrame({"at": DAYS})
    scenario = LateEvents(column="at", delay="1d", fraction=0.1)

    frames = [scenario.apply(clean, scenario_rng(seed, "x")).frame for seed in (1, 2)]

    picked = [(frame["at"] != clean["at"]).arg_true().to_list() for frame in frames]
    assert picked[0] != picked[1]


def test_nulls_are_neither_sampled_nor_counted() -> None:
    clean = pl.DataFrame({"at": [None] * 10 + DAYS[:10]}, schema={"at": pl.Date})

    injection = LateEvents(column="at", delay="1d", fraction=0.5).apply(clean, scenario_rng(1, "x"))

    assert injection.rows_affected == 5
    assert injection.frame["at"].head(10).null_count() == 10
    assert injection.frame["at"].null_count() == 10


@pytest.mark.parametrize(
    ("values", "delay", "message"),
    [
        (pl.Series("at", ["2026-01-01"]), "1d", "is String"),
        (pl.Series("at", [date(2026, 1, 1)]), "6h", "whole days"),
        (pl.Series("at", [None, None], dtype=pl.Date), "1d", "no non-null values"),
        (pl.Series("at", [], dtype=pl.Date), "1d", "no rows"),
        (pl.Series("at", [-(2**31) + 1], dtype=pl.Int32).cast(pl.Date), "2d", "earliest"),
        (pl.Series("at", [0, -(2**63) + 10]).cast(pl.Datetime("ns")), "1s", "earliest"),
        (pl.Series("at", [0]).cast(pl.Datetime("ns")), "200000d", "earliest"),
    ],
    ids=["text", "hours_on_date", "all_null", "empty", "date_floor", "ns_floor", "ns_huge"],
)
def test_late_events_rejects_input_it_cannot_change(
    values: pl.Series, delay: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        LateEvents(column="at", delay=delay, fraction=0.5).check_input(values.to_frame())


def test_late_events_needs_the_column() -> None:
    with pytest.raises(ConfigError, match="column 'at' is not in the input"):
        LateEvents(column="at", delay="1d", fraction=0.5).check_input(pl.DataFrame({"v": [1]}))


@pytest.mark.parametrize(
    "delay", [2, "0d", "2 months", "1.5h", "-1d", "", "9" * 20 + "d", "9" * 5000 + "s"]
)
def test_delay_must_be_a_number_and_a_unit(delay: object) -> None:
    with pytest.raises(ValidationError, match="such as '2d'") as error:
        LateEvents(column="at", delay=delay, fraction=0.5)

    assert len(error.value.errors()) == 1


@pytest.mark.parametrize("seed", range(30))
def test_shuffle_always_changes_the_order(seed: int) -> None:
    clean = pl.DataFrame({"a": [1, 2], "b": ["x", "y"]})

    injection = ShuffleRows().apply(clean, scenario_rng(seed, "x"))

    assert_frame_equal(injection.frame, clean.reverse())
    assert injection.rows_affected == 2
    assert injection.columns_affected == ()
    assert injection.summary == "Shuffled the rows, moving 2 of 2"


def test_shuffle_keeps_every_row_and_counts_those_that_moved() -> None:
    clean = pl.DataFrame({"a": range(50), "b": [i % 3 for i in range(50)]})

    counts = set()
    for seed in range(10):
        injection = ShuffleRows().apply(clean, scenario_rng(seed, "x"))
        assert_frame_equal(injection.frame.sort("a"), clean)
        assert injection.rows_affected == (injection.frame["a"] != clean["a"]).sum()
        counts.add(injection.rows_affected)

    assert len(counts) > 1  # now and then a row stays where it was


@pytest.mark.parametrize(
    "frame",
    [
        pl.DataFrame({"a": []}),
        pl.DataFrame({"a": [1]}),
        pl.DataFrame({"a": [float("nan")] * 3, "b": [None] * 3}),
    ],
    ids=["empty", "one_row", "all_same"],
)
def test_shuffle_needs_two_different_rows(frame: pl.DataFrame) -> None:
    with pytest.raises(ConfigError, match="two different rows"):
        ShuffleRows().check_input(frame)
