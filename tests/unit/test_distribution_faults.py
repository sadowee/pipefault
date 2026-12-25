from decimal import Decimal

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import Injection, scenario_rng
from pipefault.scenarios.distribution import CategoryShift, NumericShift

# The sample standard deviation of 1..5 is sqrt(10 / 4).
STD = 2.5**0.5


def shift(values: pl.Series, **settings: float) -> Injection:
    scenario = NumericShift(column="v", **settings)
    clean = values.rename("v").to_frame()
    scenario.check_input(clean)
    return scenario.apply(clean, scenario_rng(1, "x"))


def test_shift_adds_that_many_deviations() -> None:
    injection = shift(pl.Series([1.0, 2.0, 3.0, 4.0, 5.0]), shift_std=2)

    assert injection.frame["v"].to_list() == pytest.approx([x + 2 * STD for x in (1, 2, 3, 4, 5)])
    assert injection.rows_affected == 5
    assert injection.columns_affected == ("v",)
    assert injection.summary == "Changed 5 values in column 'v' (shift_std 2.0, scale 1.0)"


def test_scale_keeps_the_mean() -> None:
    injection = shift(pl.Series([1.0, 2.0, 3.0, 4.0, 5.0]), scale=2)

    assert injection.frame["v"].to_list() == [-1.0, 1.0, 3.0, 5.0, 7.0]
    assert injection.rows_affected == 4  # the mean does not move


def test_scale_zero_gives_the_mean() -> None:
    assert shift(pl.Series([1.0, 2.0, 6.0]), scale=0).frame["v"].to_list() == [3.0, 3.0, 3.0]


def test_only_finite_values_move() -> None:
    nan, inf = float("nan"), float("inf")
    injection = shift(pl.Series([1.0, None, nan, inf, -inf, 2.0, 3.0]), shift_std=1)

    # mean 2 and deviation 1 over the finite values alone
    expected = pl.Series("v", [2.0, None, nan, inf, -inf, 3.0, 4.0])
    assert_frame_equal(injection.frame, expected.to_frame())
    assert injection.rows_affected == 3


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        # deviation of 10, 20, 30 is 10, so half of it is 5
        (pl.Series([10, 20, 30]), [15, 25, 35]),
        (pl.Series([10, 20, 30], dtype=pl.Float32), [15.0, 25.0, 35.0]),
        (
            pl.Series(["10.00", "20.00", "30.00"]).cast(pl.Decimal(10, 2)),
            [Decimal("15.00"), Decimal("25.00"), Decimal("35.00")],
        ),
    ],
    ids=["int", "float32", "decimal"],
)
def test_column_type_is_kept(values: pl.Series, expected: list[object]) -> None:
    injection = shift(values, shift_std=0.5)

    assert injection.frame["v"].dtype == values.dtype
    assert injection.frame["v"].to_list() == expected


def test_decimal_is_rounded_to_nearest() -> None:
    values = pl.Series(["0.00", "1.00", "2.00"]).cast(pl.Decimal(10, 2))

    # deviation 1, so each value moves by 0.287
    injection = shift(values, shift_std=0.287)

    assert injection.frame["v"].to_list() == [Decimal("0.29"), Decimal("1.29"), Decimal("2.29")]


def test_whole_numbers_are_rounded_to_nearest() -> None:
    # deviation 10, so each value moves by 2.6
    assert shift(pl.Series([10, 20, 30]), shift_std=0.26).frame["v"].to_list() == [13, 23, 33]


@pytest.mark.parametrize(
    ("values", "factor", "expected", "changed"),
    [
        (pl.Series([1.5, None, 0.0, 2.0]), 1000, [1500.0, None, 0.0, 2000.0], 2),
        (pl.Series([5, 5, 5]), 2, [10, 10, 10], 3),  # needs no spread, unlike shift and scale
        (pl.Series([7]), -1, [-7], 1),
        (pl.Series([1.5, 2.0]), 0, [0.0, 0.0], 2),
        (pl.Series(["1.25"]).cast(pl.Decimal(10, 2)), 100, [Decimal("125.00")], 1),
    ],
    ids=["unit", "constant", "sign", "zero", "decimal"],
)
def test_multiply_by(
    values: pl.Series, factor: float, expected: list[object], changed: int
) -> None:
    injection = shift(values, multiply_by=factor)

    assert injection.frame["v"].to_list() == expected
    assert injection.frame["v"].dtype == values.dtype
    assert injection.rows_affected == changed
    assert injection.summary == (
        f"Changed {changed} values in column 'v' (multiplied by {float(factor)})"
    )


def test_multiply_by_leaves_values_that_are_not_finite() -> None:
    nan, inf = float("nan"), float("inf")

    injection = shift(pl.Series([nan, inf, 2.0]), multiply_by=-10)

    assert_frame_equal(injection.frame, pl.DataFrame({"v": [nan, inf, -20.0]}))


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"multiply_by": 1}, "to change the column"),
        ({"multiply_by": float("inf")}, "finite number"),
        ({"multiply_by": True}, "valid number"),
        ({"multiply_by": 10, "shift_std": 1}, "on its own"),
        ({"multiply_by": 10, "scale": 2}, "on its own"),
    ],
)
def test_multiply_by_is_validated(settings: dict[str, float], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        NumericShift(column="v", **settings)


def test_values_that_do_not_move_are_exact() -> None:
    # Float64 holds only every 256th whole number up here.
    top = 2**60
    clean = pl.Series([top - 4096, top + 1, top + 4096])

    injection = shift(clean, scale=2)

    assert injection.frame["v"].to_list() == [top - 8192, top + 1, top + 8192]
    assert injection.rows_affected == 2


def test_values_that_round_back_do_not_count() -> None:
    # mean 4, so scale 1.1 moves 0 and 8 by 0.4, and 4 not at all
    injection = shift(pl.Series([0, 4, 8, -20, 28]), scale=1.1)

    assert injection.frame["v"].to_list() == [0, 4, 8, -22, 30]
    assert injection.rows_affected == 2


@pytest.mark.parametrize(
    ("values", "settings", "message"),
    [
        (pl.Series(["a", "b"]), {"shift_std": 1}, "is String"),
        (pl.Series([0.1] * 7), {"shift_std": 1}, "same"),
        (pl.Series([0.1] * 7), {"scale": 2}, "same"),
        (pl.Series([1.0]), {"shift_std": 1}, "two"),
        (pl.Series([None, float("nan")]), {"shift_std": 1}, "two"),
        (pl.Series([1, 100], dtype=pl.UInt8), {"scale": 3}, "does not fit"),
        (pl.Series([200, 250], dtype=pl.UInt8), {"shift_std": 1}, "does not fit"),
        (pl.Series([2**63 - 10_000, 2**63 - 1]), {"shift_std": 1}, "does not fit"),
        (pl.Series([0.0, 3e38], dtype=pl.Float32), {"scale": 4}, "does not fit"),
        (pl.Series([1e308, -1e308]), {"shift_std": 1}, "does not fit"),
        (pl.Series([0.0, 1e308]), {"scale": 4}, "does not fit"),
        (
            pl.Series(["-999", "-998", "-997"]).cast(pl.Decimal(3, 0)),
            {"shift_std": -1},
            "does not fit",
        ),
        (  # -998 - 1.6 rounds to -1000
            pl.Series(["-998", "-997", "-996"]).cast(pl.Decimal(3, 0)),
            {"shift_std": -1.6},
            "does not fit",
        ),
        (pl.Series([1, 2, 3]), {"shift_std": 0.1}, "no value"),
        (pl.Series([0, 0]), {"multiply_by": 10}, "no value"),
        (pl.Series([None, float("nan")]), {"multiply_by": 10}, "no value"),
        (pl.Series([1, 100], dtype=pl.UInt8), {"multiply_by": 3}, "does not fit"),
    ],
    ids=[
        "text",
        "constant_shift",
        "constant_scale",
        "single",
        "none_finite",
        "below_zero",
        "above_255",
        "int64_top",
        "float32_top",
        "huge_spread",
        "huge_result",
        "decimal",
        "decimal_rounded",
        "too_small",
        "multiply_zeros",
        "multiply_none_finite",
        "multiply_above_255",
    ],
)
def test_numeric_shift_rejects_input_it_cannot_change(
    values: pl.Series, settings: dict[str, float], message: str
) -> None:
    scenario = NumericShift(column="v", **settings)

    with pytest.raises(ConfigError, match=message):
        scenario.check_input(values.rename("v").to_frame())


@pytest.mark.parametrize(
    "settings", [{}, {"shift_std": 0, "scale": 1}, {"scale": -1}, {"shift_std": float("nan")}]
)
def test_numeric_shift_settings(settings: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        NumericShift(column="v", **settings)


def replace(values: pl.Series, to: object, fraction: float = 1.0) -> Injection:
    scenario = CategoryShift(column="v", to=to, fraction=fraction)
    clean = values.rename("v").to_frame()
    scenario.check_input(clean)
    return scenario.apply(clean, scenario_rng(1, "x"))


def test_replaces_exactly_that_share_of_the_other_values() -> None:
    values = pl.Series(["SECRET-7"] * 20 + ["a"] * 40 + [None] * 10)

    injection = replace(values, "SECRET-7", 0.25)

    after = injection.frame["v"]
    assert (after == "SECRET-7").sum() == 30
    assert (after == "a").sum() == 30
    assert after.null_count() == 10
    assert injection.rows_affected == 10
    assert injection.columns_affected == ("v",)
    assert injection.summary == "Replaced 10 values in column 'v' with another value"


def test_the_replaced_values_are_picked_at_random() -> None:
    clean = pl.DataFrame({"v": ["a"] * 100})
    scenario = CategoryShift(column="v", to="b", fraction=0.1)

    frames = [scenario.apply(clean, scenario_rng(seed, "x")).frame for seed in (1, 2)]

    picked = [(frame["v"] == "b").arg_true().to_list() for frame in frames]
    assert picked[0] != picked[1]


@pytest.mark.parametrize(
    ("values", "to"),
    [
        (pl.Series(["a", "b"]), "new"),
        (pl.Series(["a", "b"], dtype=pl.Categorical), "new"),
        (pl.Series(["a", "b"], dtype=pl.Enum(["a", "b", "c"])), "c"),
        (pl.Series([1, 2], dtype=pl.UInt8), 7),
        (pl.Series([False, False]), True),
    ],
    ids=["string", "categorical", "enum", "int", "bool"],
)
def test_category_types(values: pl.Series, to: object) -> None:
    injection = replace(values, to)

    assert injection.frame["v"].dtype == values.dtype
    assert injection.frame["v"].to_list() == [to, to]


@pytest.mark.parametrize(
    ("values", "to", "message"),
    [
        (pl.Series(["a"], dtype=pl.Enum(["a"])), "SECRET-7", "cannot hold"),
        (pl.Series([1], dtype=pl.UInt8), 300, "cannot hold"),
        (pl.Series([1]), "SECRET-7", "cannot hold"),
        (pl.Series([1.5]), 2, "numeric_shift"),
        (pl.Series(["1.00"]).cast(pl.Decimal(10, 2)), 2, "numeric_shift"),
        (pl.Series([[1]]), 2, "is List"),
        (pl.Series(["SECRET-7"]), "SECRET-7", "no values"),
        (pl.Series([None], dtype=pl.String), "a", "no values"),
        (pl.Series([], dtype=pl.String), "a", "no rows"),
    ],
    ids=["enum", "range", "kind", "float", "decimal", "list", "all_to", "all_null", "empty"],
)
def test_category_shift_rejects_input_it_cannot_change(
    values: pl.Series, to: object, message: str
) -> None:
    scenario = CategoryShift(column="v", to=to, fraction=0.5)

    with pytest.raises(ConfigError, match=message) as error:
        scenario.check_input(values.rename("v").to_frame())

    assert "SECRET-7" not in str(error.value)


@pytest.mark.parametrize("dtype", [pl.Decimal(10, 2), pl.Decimal(38, 36)], ids=str)
def test_decimal_result_that_does_not_fit(dtype: pl.Decimal) -> None:
    clean = pl.Series("v", ["1", "2", "3"]).cast(dtype).to_frame()

    with pytest.raises(ConfigError, match="does not fit"):
        NumericShift(column="v", shift_std=1e9).check_input(clean)
