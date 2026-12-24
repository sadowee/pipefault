import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import scenario_rng
from pipefault.scenarios.duplicates import DuplicateRows


def orders(rows: int = 100) -> pl.DataFrame:
    return pl.DataFrame(
        {"order_id": range(rows), "customer": [i % 10 for i in range(rows)], "amount": [1.5] * rows}
    )


def test_appends_exact_copies_of_sampled_rows() -> None:
    clean = orders()

    injection = DuplicateRows(fraction=0.05).apply(clean, scenario_rng(42, "x"))

    assert_frame_equal(injection.frame.head(100), clean)
    copies = injection.frame.tail(5)
    assert injection.frame.height == 105
    assert copies["order_id"].n_unique() == 5
    assert_frame_equal(copies, clean.join(copies.select("order_id"), on="order_id", how="semi"))
    assert injection.rows_affected == 5
    assert injection.columns_affected == ()


def test_keys_copy_every_row_of_each_sampled_key() -> None:
    injection = DuplicateRows(fraction=0.2, keys=["customer"]).apply(orders(), scenario_rng(1, "x"))

    copies = injection.frame.tail(injection.frame.height - 100)
    assert copies.height == 20
    assert copies["customer"].value_counts()["count"].to_list() == [10, 10]
    assert injection.rows_affected == 20


def test_a_null_key_is_a_key_like_any_other() -> None:
    clean = pl.DataFrame({"k": [None, None], "v": [1, 2]}, schema={"k": pl.String, "v": pl.Int64})

    injection = DuplicateRows(fraction=1.0, keys=["k"]).apply(clean, scenario_rng(1, "x"))

    assert injection.frame["v"].to_list() == [1, 2, 1, 2]


def test_rejects_input_it_cannot_change() -> None:
    with pytest.raises(ConfigError, match="'nope' is not in the input"):
        DuplicateRows(fraction=0.1, keys=["nope"]).check_input(orders())
    with pytest.raises(ConfigError, match="has no rows"):
        DuplicateRows(fraction=0.1).check_input(orders(0))


def test_a_key_can_be_listed_only_once() -> None:
    with pytest.raises(ValidationError, match="more than once"):
        DuplicateRows(fraction=0.1, keys=["customer", "customer"])


def test_the_seed_decides_which_rows_are_sampled() -> None:
    scenario = DuplicateRows(fraction=0.05)

    first = scenario.apply(orders(), scenario_rng(1, "x")).frame
    second = scenario.apply(orders(), scenario_rng(2, "x")).frame

    assert not first.equals(second)
