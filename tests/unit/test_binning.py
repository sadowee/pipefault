import time
from dataclasses import astuple
from typing import Any

import numpy as np
import polars as pl
import pytest
from pydantic import ValidationError
from scipy import stats

from pipefault.detectors.base import Comparison, Outcome
from pipefault.detectors.binning import Bins, bin_counts
from pipefault.detectors.jensen_shannon import JensenShannon
from pipefault.detectors.psi import PSI

Check = type[PSI] | type[JensenShannon]
BOTH = pytest.mark.parametrize("check", [PSI, JensenShannon])


def counted(reference: Any, current: Any, bins: int = 10) -> Bins:
    return bin_counts(pl.Series("x", reference), pl.Series("x", current), bins)


def sides(result: Bins) -> tuple[list[int], list[int]]:
    return result.reference.tolist(), result.current.tolist()


def compare(check: Check, reference: Any, current: Any) -> Comparison:
    before, after = (pl.DataFrame({"x": pl.Series(v, strict=False)}) for v in (reference, current))
    return check(columns=("x",)).compare(before, after, "x")


def test_a_sample_against_itself_fills_ten_equal_bins() -> None:
    result = counted(range(1, 101), range(1, 101))

    assert sides(result) == ([10] * 10, [10] * 10)
    assert result.rule == "10 quantile bins"


def test_a_value_equal_to_an_edge_falls_in_the_lower_bin() -> None:
    # With two bins, the only edge is the median of 1, 2, 3, which is 2.
    assert sides(counted([1, 2, 3], [2, 2, 2, 2, 2, 2, 2], bins=2)) == ([2, 1], [7, 0])


def test_values_beyond_the_references_range_land_in_the_end_bins() -> None:
    result = counted(range(1, 101), [-1e9] * 3 + [1e9] * 4)

    assert result.current.tolist() == [3, 0, 0, 0, 0, 0, 0, 0, 0, 4]


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), float("-inf")])
def test_missing_values_get_one_extra_bin(missing: float | None) -> None:
    complete = [float(v) for v in range(1, 101)]

    result = counted(complete, complete[:-5] + [missing] * 5)

    assert result.reference.tolist() == [10] * 10 + [0]
    assert result.current.tolist() == [10] * 9 + [5, 5]
    assert result.rule == "10 quantile bins, 1 bin for missing values"


def test_a_constant_reference_and_a_changed_input_give_two_bins() -> None:
    result = counted([7] * 100, [8] * 100)

    assert sides(result) == ([100, 0], [0, 100])
    assert result.rule == "2 bins, one per category"


def test_a_column_that_is_mostly_zeros_has_a_bin_for_the_rest() -> None:
    rng = np.random.default_rng(1)
    values = np.concatenate([np.zeros(900), rng.uniform(1, 2, size=100)])

    assert sides(counted(values, values)) == ([900, 100], [900, 100])


@BOTH
@pytest.mark.parametrize("changed", [0.0, 25.5, 99.0, 101.0])
def test_a_change_beside_a_very_common_value_is_noticed(check: Check, changed: float) -> None:
    """Every quantile is 100, so without a bin of its own it would share one with all below."""
    reference = [float(v) for v in range(1, 51)] + [100.0] * 950

    result = compare(check, reference, [changed] * 1000)

    assert counted(reference, reference).reference.tolist() == [50, 950]
    assert result.outcome is Outcome.DRIFT


@BOTH
@pytest.mark.parametrize(("share", "bins"), [(0.95, 2), (0.25, 10), (0.15, 10), (0.1, 10)])
@pytest.mark.parametrize("spike", [-1.0, 25.0, 100.0])
@pytest.mark.parametrize("step", [-0.01, 0.01])
def test_a_common_value_that_moves_is_noticed(
    check: Check, share: float, bins: int, spike: float, step: float
) -> None:
    """Whether one quantile, several or none meet at the value."""
    common = round(1000 * share)
    others = np.linspace(0, 50, 1000 - common).tolist()
    reference = [spike] * common + others

    result = check(columns=("x",), bins=bins, threshold=0.01).compare(
        pl.DataFrame({"x": reference}), pl.DataFrame({"x": [spike + step] * common + others}), "x"
    )

    assert result.outcome is Outcome.DRIFT


@BOTH
@pytest.mark.parametrize("nulls", [900, 1000])
def test_ids_that_go_missing_are_drift(check: Check, nulls: int) -> None:
    ids = [f"id-{i}" for i in range(1000)]

    result = compare(check, ids, pl.Series(ids[nulls:] + [None] * nulls, dtype=pl.String))

    assert result.outcome is Outcome.DRIFT
    assert "0 bins" not in result.method


@BOTH
def test_ids_with_the_same_missing_share_are_not_compared(check: Check) -> None:
    """The values were not compared, so this is not a pass."""
    ids = [*(f"id-{i}" for i in range(990)), *[None] * 10]

    result = compare(check, ids, [*ids[:-10], *[None] * 12])

    assert result.outcome is Outcome.NOT_COMPARED
    assert result.message == "column 'x' has no category that is common enough to compare"


@BOTH
@pytest.mark.parametrize("rows", [(4, 1000), (1000, 4)])
def test_fewer_than_five_rows_are_not_compared(check: Check, rows: tuple[int, int]) -> None:
    result = compare(check, *(np.arange(n, dtype=float) for n in rows))

    assert result.outcome is Outcome.NOT_COMPARED
    assert result.message == "4 rows are too few to compare shares"


@pytest.mark.parametrize(("bins", "middle"), [(2, 0), (10, 20)])
def test_the_largest_floats_do_not_overflow(bins: int, middle: int) -> None:
    largest = float(np.finfo(float).max)
    small = np.linspace(-1, 1, middle).tolist()
    reference = [-largest] * 10 + [-1.6e308, *small, 1.6e308] + [largest] * 10

    same = counted(reference, reference, bins)
    moved = counted(reference, [largest] * 42, bins)

    assert same.reference.tolist() == same.current.tolist()
    assert len(same.reference) > 1
    assert moved.current.tolist()[-1] == 42


def test_rare_is_judged_by_all_rows_missing_ones_too() -> None:
    # 100 rows each, so 10 rows in both together are enough. Of 84 and 9 it would take 52.
    result = counted(["a"] * 72 + ["b"] * 12 + [None] * 16, ["a"] * 5 + ["b"] * 4 + [None] * 91)

    assert result.rule == "2 bins, one per category, 1 bin for missing values"


def test_a_few_numbers_such_as_status_codes_are_each_a_category() -> None:
    """Every quantile is 200, so quantile bins would not tell 404 from 500."""
    result = counted([200] * 900 + [404] * 80 + [500] * 20, [200] * 900 + [404] * 20 + [500] * 80)

    assert sides(result) == ([900, 80, 20], [900, 20, 80])


def test_signed_zeros_are_one_category() -> None:
    assert sides(counted([0.0] * 100, [-0.0] * 100)) == ([100], [100])


@pytest.mark.parametrize(
    ("reference", "current"),
    [
        (pl.Series([True] * 30 + [False] * 70), pl.Series([True] * 60 + [False] * 40)),
        (
            pl.Series(["b"] * 30 + ["a"] * 70, dtype=pl.Categorical),
            pl.Series(["b"] * 60 + ["a"] * 40),
        ),
        (
            pl.Series(["b"] * 30 + ["a"] * 70, dtype=pl.Enum(["a", "b", "unused"])),
            pl.Series(["b"] * 60 + ["a"] * 40, dtype=pl.Enum(["b", "a"])),
        ),
    ],
)
def test_each_category_is_a_bin(reference: pl.Series, current: pl.Series) -> None:
    result = bin_counts(reference, current, 10)

    assert sides(result) == ([70, 30], [40, 60])


def test_a_new_category_with_enough_rows_has_its_own_bin() -> None:
    result = counted(["a"] * 100, ["a"] * 80 + ["new"] * 20)

    assert sides(result) == ([100, 0], [80, 20])


def test_rare_categories_are_pooled_by_the_combined_counts() -> None:
    # Equal sizes of 243 and 243: a category needs 10 rows in both together.
    first = ["a"] * 200 + ["b"] * 30 + ["c"] * 9 + ["d"] * 4
    second = ["a"] * 210 + ["b"] * 30 + ["c"] * 1 + ["e"] * 2

    forward, backward = counted(first, second), counted(second, first)

    # c reaches 10 only in both samples together; d and e are pooled.
    assert sides(forward) == ([200, 30, 9, 4], [210, 30, 1, 2])
    assert sides(backward) == (forward.current.tolist(), forward.reference.tolist())
    assert forward.rule == "3 bins, one per category, 1 bin for 2 rare categories"


def test_the_pooling_limit_is_five_in_the_smaller_sample() -> None:
    # 30 and 90 rows: a category needs 20 rows in both together.
    result = counted(["a"] * 11 + ["b"] * 10 + ["c"] * 9, ["a"] * 71 + ["b"] * 10 + ["c"] * 9)

    assert result.rule == "2 bins, one per category, 1 bin for 1 rare category"


def test_ids_have_no_category_to_compare() -> None:
    ids = pl.Series("x", np.arange(10_000)).cast(pl.String)

    assert bin_counts(ids, ids, 10).only_missing
    result = compare(PSI, ids, ids)
    assert result.outcome is Outcome.NOT_COMPARED
    assert result.message == "column 'x' has no category that is common enough to compare"


@BOTH
@pytest.mark.parametrize("value", [7, 7.5, "a", True])
def test_a_constant_column_against_itself(check: Check, value: Any) -> None:
    result = compare(check, [value] * 100, [value] * 100)

    assert (result.outcome, result.effect, result.p_value) == (Outcome.NO_DRIFT, 0.0, 1.0)
    assert result.statistic == 0.0


def test_fifty_thousand_shifted_normals_match_the_closed_form() -> None:
    rng = np.random.default_rng(2)
    reference, current = rng.normal(size=50_000), rng.normal(0.5, size=50_000)
    edges = stats.norm.ppf(np.linspace(0, 1, 11))
    p, q = np.full(10, 0.1), np.diff(stats.norm.cdf(edges - 0.5))
    middle = (p + q) / 2
    exact_psi = np.sum((q - p) * np.log(q / p))
    exact_divergence = np.sum(p * np.log2(p / middle) + q * np.log2(q / middle)) / 2

    found_psi = compare(PSI, reference, current)
    found_divergence = compare(JensenShannon, reference, current)

    assert exact_psi == pytest.approx(0.238, abs=5e-4)
    assert exact_divergence == pytest.approx(0.042, abs=5e-4)
    assert found_psi.effect == pytest.approx(exact_psi, abs=0.02)
    assert found_divergence.effect == pytest.approx(exact_divergence, abs=0.004)
    assert found_psi.outcome is found_divergence.outcome is Outcome.DRIFT


@BOTH
@pytest.mark.parametrize("values", [[float(v) for v in range(1000)], ["a", "b"] * 500])
def test_a_rise_in_missing_values_is_drift(check: Check, values: list[Any]) -> None:
    result = compare(check, values, values[:800] + [None] * 200)

    assert result.outcome is Outcome.DRIFT
    assert (result.reference_missing, result.current_missing) == (0, 200)


@BOTH
def test_an_input_with_only_missing_values_is_drift(check: Check) -> None:
    result = compare(check, range(100), pl.Series([None] * 100, dtype=pl.Int64))

    assert result.outcome is Outcome.DRIFT
    assert result.current_missing == 100


@BOTH
@pytest.mark.parametrize(
    ("reference", "current", "why"),
    [
        ([None, float("nan")], [1.0, 2.0], "column 'x' has no values in the reference"),
        ([], [1.0], "the reference has no rows"),
        ([1.0], [], "the input has no rows"),
    ],
)
def test_nothing_to_compare(
    check: Check, reference: list[Any], current: list[Any], why: str
) -> None:
    before, after = (pl.Series("x", v, dtype=pl.Float64).to_frame() for v in (reference, current))

    result = check(columns=("x",)).compare(before, after, "x")

    assert (result.outcome, result.message) == (Outcome.NOT_COMPARED, why)
    assert result.effect is None


@BOTH
def test_too_few_rows_for_any_category_is_not_compared(check: Check) -> None:
    assert compare(check, ["a"], ["b"]).outcome is Outcome.NOT_COMPARED


@BOTH
@pytest.mark.parametrize("draw", ["numbers", "text"])
def test_very_different_sizes_are_quick(check: Check, draw: str) -> None:
    rng = np.random.default_rng(3)
    large, small = (pl.Series("x", rng.integers(1000, size=n)) for n in (1_000_000, 50))
    if draw == "text":
        large, small = large.cast(pl.String), small.cast(pl.String)

    started = time.perf_counter()
    result = compare(check, small, large)

    assert time.perf_counter() - started < 2
    assert (result.reference_rows, result.current_rows) == (50, 1_000_000)


@BOTH
def test_the_result_holds_no_data_values(check: Check) -> None:
    text = compare(check, ["SECRET-7"] * 50 + ["SECRET-8"], ["SECRET-7"] * 50 + ["SECRET-9"])
    numbers = compare(check, range(987000, 987100), range(987000, 987100))

    assert "SECRET" not in str(astuple(text))
    assert "987" not in str(astuple(numbers))


@BOTH
def test_the_method_states_how_the_comparison_was_made(check: Check) -> None:
    result = compare(check, ["a"] * 100 + ["b"], ["a"] * 100 + [None])

    assert "null hypothesis" in result.method
    assert "1 bin for 1 rare category, 1 bin for missing values" in result.method
    assert "0.5" in result.method
    assert "missing values (null" in result.method


@BOTH
@pytest.mark.parametrize("bins", [1, 101, 2.5, "10"])
def test_bins_must_be_a_whole_number_from_2_to_100(check: Check, bins: Any) -> None:
    with pytest.raises(ValidationError):
        check(columns=("x",), bins=bins)
