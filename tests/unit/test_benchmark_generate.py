"""Each case really has the change it claims, measured on 200,000 rows."""

import numpy as np
import polars as pl
import pytest

from benchmarks.generate import CASES

ROWS = 200_000
# name: (mean, standard deviation, share at exactly -10 or 10, share missing)
NUMBERS = {
    "none": (0.0, 1.0, 0.0, 0.0),
    "mean_shift_small": (0.25, 1.0, 0.0, 0.0),
    "mean_shift_medium": (0.5, 1.0, 0.0, 0.0),
    "variance_shift": (0.0, 1.5, 0.0, 0.0),
    # 0.95 * 1 + 0.05 * 100 = 5.95
    "outliers": (0.0, 5.95**0.5, 0.05, 0.0),
    "missing": (0.0, 1.0, 0.0, 0.1),
}
BASE = {"a": 0.40, "b": 0.30, "c": 0.15, "d": 0.10, "e": 0.05}
CATEGORIES: dict[str, tuple[dict[str, float], float]] = {
    "none_categories": (BASE, 0.0),
    "new_category": ({**{k: v * 0.95 for k, v in BASE.items()}, "f": 0.05}, 0.0),
    "imbalance": ({"a": 0.55, "b": 0.20, "c": 0.13, "d": 0.08, "e": 0.04}, 0.0),
    "missing_categories": (BASE, 0.1),
}


def draw(name: str, seed: int = 1, rows: int = ROWS) -> pl.Series:
    return CASES[name].draw(np.random.default_rng(seed), rows)


def test_every_case_is_checked_here() -> None:
    assert set(CASES) == {*NUMBERS, *CATEGORIES}
    assert all(case.name == name and case.changed for name, case in CASES.items())
    assert {n for n, c in CASES.items() if c.kind == "number"} == set(NUMBERS)
    assert {n for n, c in CASES.items() if c.kind == "category"} == set(CATEGORIES)


@pytest.mark.parametrize("name", NUMBERS)
def test_number_case(name: str) -> None:
    mean, spread, extreme, missing = NUMBERS[name]
    values = draw(name)
    present = values.drop_nulls()
    assert len(values) == ROWS
    assert present.is_finite().all()
    assert present.mean() == pytest.approx(mean, abs=0.02)
    assert present.std() == pytest.approx(spread, rel=0.02)
    assert (present.abs() == 10).mean() == pytest.approx(extreme, abs=0.003)
    assert values.null_count() / ROWS == pytest.approx(missing, abs=0.003)


@pytest.mark.parametrize("name", CATEGORIES)
def test_category_case(name: str) -> None:
    shares, missing = CATEGORIES[name]
    values = draw(name)
    present = values.drop_nulls()
    assert len(values) == ROWS
    assert set(present.unique()) == set(shares)
    for category, share in shares.items():
        assert (present == category).mean() == pytest.approx(share, abs=0.005)
    assert values.null_count() / ROWS == pytest.approx(missing, abs=0.003)


@pytest.mark.parametrize("name", CASES)
def test_the_generator_decides_the_data(name: str) -> None:
    assert draw(name, 7, 500).equals(draw(name, 7, 500))
    assert not draw(name, 7, 500).equals(draw(name, 8, 500))
