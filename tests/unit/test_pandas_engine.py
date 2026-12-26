"""Polars to pandas and back: what a user's function gets, and what is made of its result."""

import io
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import polars as pl
import pytest
from polars.testing import assert_frame_equal

if not os.environ.get("PIPEFAULT_REQUIRE_PANDAS"):
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
import numpy as np
import pandas as pd

from pipefault.engines import get_engine
from pipefault.errors import BadReturnError, ConfigError

ORDERS = pd.DataFrame({"customer": ["b", "a", "b"], "amount": [1, 2, 3]})
QUOTED = "SECRET-7"


def back(result: Any) -> pl.DataFrame:
    return get_engine("pandas").to_polars(result)


def test_the_function_gets_the_types_of_read_parquet() -> None:
    frame = pl.DataFrame(
        {
            "whole": [1, 2],
            "with_blank": [1, None],
            "number": [1.5, None],
            "text": ["a", None],
            "flag": [True, None],
            "day": [date(2026, 1, 1), None],
            "at": [datetime(2026, 1, 1, 5), None],
            "zoned": pl.Series([datetime(2026, 1, 1)] * 2).dt.replace_time_zone("Europe/Warsaw"),
            "took": [timedelta(hours=1), None],
            "clock": [time(5), None],
            "price": [Decimal("1.10"), None],
            "list": [[1], None],
            "kind": pl.Series(["a", "b"], dtype=pl.Categorical),
        }
    )
    file = io.BytesIO()
    frame.write_parquet(file)

    native = get_engine("pandas").to_native(frame)

    pd.testing.assert_frame_equal(native, pd.read_parquet(file))
    assert native["with_blank"].dtype == "float64"


def test_every_supported_type_survives_the_trip() -> None:
    frame = pl.DataFrame(
        {
            "whole": [1, 2],
            "small": pl.Series([1, 2], dtype=pl.UInt8),
            "text": ["a", None],
            "flag": [True, None],
            "day": [date(2026, 1, 1), None],
            "at": [datetime(2026, 1, 1, 5), None],
            "price": pl.Series([Decimal("1.10"), None], dtype=pl.Decimal(38, 2)),
            "list": [[1], None],
            "struct": [{"a": 1}, {"a": 2}],
            "": [1, 2],
        }
    )
    engine = get_engine("pandas")

    assert_frame_equal(engine.to_polars(engine.to_native(frame)), frame)


def test_edits_in_place_do_not_reach_the_original() -> None:
    original = pl.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    engine = get_engine("pandas")

    handed_out = engine.to_native(original)
    handed_out.iloc[0, 0] = 99
    handed_out.loc[0, "b"] = "changed"
    handed_out["c"] = 1

    assert_frame_equal(original, pl.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}))


def test_an_edit_after_returning_does_not_change_the_result() -> None:
    kept = pd.DataFrame({"a": [1, 2]})

    result = back(kept)
    kept.iloc[0, 0] = 99

    assert result["a"].to_list() == [1, 2]


def test_a_type_that_pandas_cannot_hold_is_named() -> None:
    frame = pl.DataFrame({"fits": [1], "huge": pl.Series([1], dtype=pl.Int128)})

    with pytest.raises(ConfigError, match=r"'huge'.*Int128") as caught:
        get_engine("pandas").check_input(frame)

    assert "fits" not in str(caught.value)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (ORDERS.groupby("customer").sum(), {"customer": ["a", "b"], "amount": [2, 4]}),
        (
            ORDERS.groupby(["customer", "amount"]).size().to_frame("n"),
            {"customer": ["a", "b", "b"], "amount": [2, 1, 3], "n": [1, 1, 1]},
        ),
        (ORDERS[ORDERS["amount"] > 1], {"customer": ["a", "b"], "amount": [2, 3]}),
        (ORDERS.sort_values("amount", ascending=False).head(1), {"customer": ["b"], "amount": [3]}),
        (pd.DataFrame({"a": []}, index=pd.Index([], dtype=object), dtype=float), {"a": []}),
    ],
    ids=["group by one", "group by two", "filter", "sort", "empty with a text index"],
)
def test_an_index_with_a_name_is_kept_and_row_numbers_are_not(
    result: Any, expected: dict[str, list[Any]]
) -> None:
    assert back(result).to_dict(as_series=False) == expected


@pytest.mark.parametrize(
    ("result", "hint"),
    [
        (ORDERS.describe(), r"index without a name.*reset_index\(drop=True\)"),
        (
            ORDERS.groupby(["customer", "amount"]).size().to_frame("n").rename_axis([None, "x"]),
            "index without a name",
        ),
        (ORDERS.set_index("customer", drop=False), "index.*'customer'.*rename"),
        (ORDERS.groupby("customer").agg({"amount": ["sum", "max"]}), "several levels"),
        (pd.concat([ORDERS, ORDERS], axis=1), "more than one column named 'customer', 'amount'"),
        (pd.DataFrame([[1, 2]], columns=[1, "1"]), "more than one column named '1'"),
        (ORDERS["amount"], r"Series.*\.to_frame\(\)"),
        (pl.DataFrame({"a": [1]}), "polars DataFrame, not a pandas DataFrame"),
        (None, "NoneType, not a pandas DataFrame"),
    ],
    ids=[
        "labels without a name",
        "one of two without a name",
        "same name as a column",
        "levels",
        "repeated",
        "repeated as text",
        "series",
        "polars",
        "nothing",
    ],
)
def test_an_unclear_result_is_refused_with_a_hint(result: Any, hint: str) -> None:
    with pytest.raises(BadReturnError, match=hint):
        back(result)


@pytest.mark.parametrize(
    "values",
    [
        pd.Series([1, QUOTED], dtype=object),
        pd.Series([object(), QUOTED], dtype=object),
        pd.period_range("2026-01", periods=2, freq="M"),
        pd.cut([1, 2], 2),
        pd.interval_range(0, 2),
        pd.arrays.SparseArray([0, 1]),
        pd.Series([1j, 2j]),
        pd.Series([2**70, 1], dtype=object),
    ],
    ids=["mixed", "objects", "periods", "bins", "intervals", "sparse", "complex", "huge"],
)
def test_a_column_polars_cannot_hold_is_named_without_its_values(values: Any) -> None:
    with pytest.raises(BadReturnError, match="column 'odd'") as caught:
        back(pd.DataFrame({"fine": [1, 2], "odd": values}))

    assert QUOTED not in str(caught.value)


NOON = datetime(2026, 1, 2, 12)
AWARE = NOON.replace(tzinfo=timezone(timedelta(hours=5)))


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize(
    "values",
    [
        [date(2026, 1, 1), NOON],
        [date(2026, 1, 1), pd.Timestamp(NOON)],
        [NOON, AWARE],
        [timedelta(1), 5],
        [np.timedelta64(1, "D"), 5],
        [1.5, True],
        ["a", b"a"],
        [UUID(int=1), UUID(int=2)],
        [Decimal(10**40), Decimal(1)],
    ],
    ids=str,
)
def test_a_mixed_column_is_refused_in_any_order(values: list[Any], backwards: bool) -> None:
    """Some of these convert, but lose a time or a time zone on the way."""
    column = pd.Series([None, *(values[::-1] if backwards else values)], dtype=object)

    with pytest.raises(BadReturnError, match="column 'odd'"):
        back(pd.DataFrame({"odd": column}))


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([1, 2.5], pl.Float64),
        ([Decimal("1.5"), 0], pl.Decimal(38, 1)),
        ([np.int64(1), 2], pl.Int64),
        ([pd.Timestamp(NOON), NOON], pl.Datetime("us")),
        ([(1, 2), [3]], pl.List(pl.Int64)),
    ],
    ids=str,
)
def test_types_that_mix_without_a_loss_are_accepted(
    values: list[Any], expected: pl.DataType
) -> None:
    result = back(pd.DataFrame({"fine": pd.Series(values, dtype=object)}))

    assert result.schema == {"fine": expected}


def test_categories_without_values_are_still_categories() -> None:
    empty = pl.DataFrame({"a": pl.Series(["x"], dtype=pl.Categorical)}).clear()
    engine = get_engine("pandas")

    assert isinstance(engine.to_polars(engine.to_native(empty))["a"].dtype, pl.Categorical)


def test_names_that_are_not_text_become_text() -> None:
    wide = pd.DataFrame({"day": ["mo", "tu"], "year": [2025, 2026], "n": [1.0, 2.0]}).pivot(
        index="day", columns="year", values="n"
    )

    assert back(wide).to_dict(as_series=False) == {
        "day": ["mo", "tu"],
        "2025": [1.0, None],
        "2026": [None, 2.0],
    }


@pytest.mark.parametrize("blank", [None, np.nan, pd.NA])
def test_every_kind_of_blank_is_null(blank: Any) -> None:
    result = back(pd.DataFrame({"text": pd.Series(["a", blank], dtype=object)}))

    assert result["text"].to_list() == ["a", None]


def test_not_a_number_and_not_a_time_are_null() -> None:
    result = back(pd.DataFrame({"n": [1.0, np.nan], "t": [pd.Timestamp("2026-01-01"), pd.NaT]}))

    assert result.null_count().row(0) == (1, 1)


def test_text_without_values_is_still_text() -> None:
    frame = pd.DataFrame({"a": ["x", "y"]})

    assert back(frame[frame["a"] == "z"]).schema == {"a": pl.String}
    assert back(frame.assign(a=None)).schema == {"a": pl.String}


def test_the_type_of_decimals_does_not_depend_on_their_size() -> None:
    small = back(pd.DataFrame({"a": [Decimal("9.50")]}))
    large = back(pd.DataFrame({"a": [Decimal("1234.50")]}))

    assert small.schema == large.schema


def test_versions_go_into_the_report() -> None:
    assert set(get_engine("pandas").versions) == {"pandas", "pyarrow"}


@pytest.mark.parametrize("missing", ["pandas", "pyarrow"])
def test_without_the_packages_the_error_says_how_to_install_them(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setitem(sys.modules, missing, None)

    with pytest.raises(ConfigError, match=r"pipefault\[pandas\]") as caught:
        get_engine("pandas")

    assert caught.value.path == "pipeline.engine"
