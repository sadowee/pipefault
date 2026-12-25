"""Synthetic data for each labelled case. Nothing here comes from real data."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

import numpy as np
import polars as pl


@dataclass(frozen=True)
class Case:
    name: str
    kind: str
    """ "number" or "category"."""
    changed: str
    draw: Callable[[np.random.Generator, int], pl.Series]
    """One sample of so many rows. Each row is drawn on its own, so shares vary by chance."""
    how: dict[str, Any]
    """The settings behind ``draw``: what differs from the unchanged case."""


OUTLIER = 10.0
SHARES = (0.40, 0.30, 0.15, 0.10, 0.05)
_NEW_SHARE = 0.05
_IMBALANCE = (0.55, 0.20, 0.13, 0.08, 0.04)


def _numbers(
    rng: np.random.Generator,
    rows: int,
    *,
    mean: float = 0.0,
    spread: float = 1.0,
    outliers: float = 0.0,
    missing: float = 0.0,
) -> pl.Series:
    values = rng.normal(mean, spread, rows)
    if outliers:
        far = rng.random(rows) < outliers
        values[far] = rng.choice((-OUTLIER, OUTLIER), int(far.sum()))
    if missing:
        values[rng.random(rows) < missing] = np.nan
    return pl.Series("value", values, nan_to_null=True)


def _categories(
    rng: np.random.Generator,
    rows: int,
    *,
    shares: tuple[float, ...] = SHARES,
    missing: float = 0.0,
) -> pl.Series:
    picked = rng.choice(len(shares), rows, p=shares)
    if missing:
        picked[rng.random(rows) < missing] = len(shares)
    labels = pl.Series("value", [*"abcdefgh"[: len(shares)], None], dtype=pl.String)
    return labels.gather(picked)


def _listed(shares: tuple[float, ...]) -> str:
    return ", ".join(f"{share:.2f}" for share in shares)


def _number(name: str, changed: str, **how: Any) -> Case:
    return Case(name, "number", changed, partial(_numbers, **how), how)


def _category(name: str, changed: str, **how: Any) -> Case:
    return Case(name, "category", changed, partial(_categories, **how), how)


CASES: dict[str, Case] = {
    case.name: case
    for case in (
        _number("none", "nothing: normal(0, 1), as the reference"),
        _number("mean_shift_small", "mean 0.25 instead of 0", mean=0.25),
        _number("mean_shift_medium", "mean 0.5 instead of 0", mean=0.5),
        _number("variance_shift", "standard deviation 1.5 instead of 1", spread=1.5),
        _number("outliers", "5% of values replaced by -10 or 10", outliers=0.05),
        _number("missing", "10% of values null", missing=0.1),
        _category("none_categories", f"nothing: shares {_listed(SHARES)}, as the reference"),
        _category(
            "new_category",
            f"a sixth category takes {_NEW_SHARE:.0%}; the others shrink in proportion",
            shares=(*(share * (1 - _NEW_SHARE) for share in SHARES), _NEW_SHARE),
        ),
        _category("imbalance", f"shares {_listed(_IMBALANCE)}", shares=_IMBALANCE),
        _category("missing_categories", "10% of values null", missing=0.1),
    )
}
UNCHANGED = {"number": "none", "category": "none_categories"}
"""The case that each kind's reference is drawn from."""
