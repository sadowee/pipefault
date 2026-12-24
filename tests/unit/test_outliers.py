from decimal import Decimal

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import Injection, scenario_rng
from pipefault.scenarios.outliers import Outliers

# 1..100 has median 50.5 and median absolute deviation 25, so 10 robust deviations are 370.65.
LOW, HIGH = 50.5 - 370.65, 50.5 + 370.65


def inject(values: pl.Series, fraction: float = 0.2, **settings: object) -> Injection:
    scenario = Outliers(column="v", fraction=fraction, **settings)
    clean = values.rename("v").to_frame()
    scenario.check_input(clean)
    return scenario.apply(clean, scenario_rng(1, "x"))


def changed_values(injection: Injection, clean: pl.Series) -> list[float]:
    after = injection.frame["v"]
    return after.filter(after != clean).to_list()


@pytest.mark.parametrize(
    ("direction", "targets"),
    [("high", {HIGH}), ("low", {LOW}), ("both", {LOW, HIGH})],
)
def test_sets_sampled_values_to_the_target(direction: str, targets: set[float]) -> None:
    clean = pl.Series("v", [float(i) for i in range(1, 101)])

    injection = inject(clean, direction=direction)

    changed = changed_values(injection, clean)
    assert len(changed) == 20
    assert sorted(set(changed)) == pytest.approx(sorted(targets))
    assert injection.rows_affected == 20
    assert injection.columns_affected == ("v",)
    assert injection.summary == (
        f"Set 20 values in column 'v' to outliers (magnitude 10.0, direction {direction})"
    )


def test_the_outliers_are_picked_at_random() -> None:
    clean = pl.DataFrame({"v": [float(i) for i in range(1, 101)]})
    scenario = Outliers(column="v", fraction=0.1, direction="high")

    frames = [scenario.apply(clean, scenario_rng(seed, "x")).frame for seed in (1, 2)]

    picked = [(frame["v"] != clean["v"]).arg_true().to_list() for frame in frames]
    assert picked[0] != picked[1]


def test_whole_numbers_are_rounded() -> None:
    clean = pl.Series("v", range(1, 101))

    injection = inject(clean)

    assert injection.frame["v"].dtype == pl.Int64
    assert set(changed_values(injection, clean)) == {-320, 421}


def test_decimal_keeps_its_scale() -> None:
    clean = pl.Series("v", [str(i) for i in range(1, 101)]).cast(pl.Decimal(10, 2))

    injection = inject(clean, direction="high")

    assert injection.frame["v"].dtype == clean.dtype
    assert set(changed_values(injection, clean)) == {Decimal("421.15")}


def test_values_not_sampled_are_untouched() -> None:
    nan, inf = float("nan"), float("inf")
    clean = pl.Series("v", [None, nan, inf, -inf, 1.0, 2.0, 3.0])

    injection = inject(clean, fraction=1.0, direction="high")

    # median 2 and deviation 1
    high = 2 + 10 * 1.4826
    expected = pl.Series("v", [None, nan, inf, -inf, high, high, high])
    assert_frame_equal(injection.frame, expected.to_frame())
    assert injection.rows_affected == 3


def test_large_whole_numbers_are_not_rounded_through_floats() -> None:
    # Float64 cannot tell these apart from their neighbours, so a round trip would change them.
    clean = pl.Series("v", [2**60 + 1000 * i + 1 for i in range(21)])

    injection = inject(clean, fraction=0.05, magnitude=1, direction="low")

    assert (injection.frame["v"] != clean).sum() == 1


def test_only_values_inside_the_targets_are_sampled() -> None:
    # median 3, deviation 1: targets are 1.5174 and 4.4826
    clean = pl.Series("v", [1.0, 2.0, 3.0, 4.0, 100.0])

    injection = inject(clean, fraction=1.0, magnitude=1)

    assert injection.rows_affected == 3
    assert injection.frame["v"][0] == 1.0
    assert injection.frame["v"][4] == 100.0


@pytest.mark.parametrize(
    ("values", "settings", "message"),
    [
        (pl.Series([1.0, 1.0, 1.0, 2.0]), {}, "median absolute deviation"),
        (pl.Series([0.1] * 7), {}, "median absolute deviation"),
        (pl.Series([1, 50, 100], dtype=pl.UInt8), {}, "does not fit"),
        (pl.Series([1e308, -1e308, 0.0]), {}, "does not fit"),
        (pl.Series([0, 100, 200]), {"magnitude": 1e300}, "does not fit"),
        # Polars 1.30 accepts -1000 as text for a Decimal of three digits.
        (pl.Series(["0", "-941"]).cast(pl.Decimal(3, 0)), {"magnitude": 1}, "does not fit"),
        (pl.Series([1, 2, 3]), {"magnitude": 0.1}, "nothing to move"),
        (pl.Series([None, float("nan")]), {}, "no finite values"),
        (pl.Series([], dtype=pl.Int64), {}, "no finite values"),
        (pl.Series(["a"]), {}, "is String"),
    ],
    ids=[
        "mad_zero",
        "constant",
        "too_wide",
        "overflow",
        "huge_magnitude",
        "decimal",
        "none_inside",
        "none_finite",
        "empty",
        "text",
    ],
)
def test_rejects_input_it_cannot_change(
    values: pl.Series, settings: dict[str, object], message: str
) -> None:
    scenario = Outliers(column="v", fraction=0.5, **settings)

    with pytest.raises(ConfigError, match=message):
        scenario.check_input(values.rename("v").to_frame())


@pytest.mark.parametrize("settings", [{"magnitude": 0}, {"direction": "up"}, {"fraction": 0}])
def test_settings(settings: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Outliers(column="v", **{"fraction": 0.5, **settings})


@pytest.mark.parametrize("name", ["*", "^v$"])
def test_a_column_name_polars_reads_as_a_pattern_is_refused(name: str) -> None:
    frame = pl.DataFrame({name: [1.0, 2.0, 3.0]})

    with pytest.raises(ConfigError, match="pattern"):
        Outliers(column=name, fraction=0.5).check_input(frame)
