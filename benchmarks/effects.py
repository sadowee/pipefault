"""The exact size of each change as each detector measures it, without any sampling.

This follows from the distributions alone. Tests compare it with the detectors on large samples.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.special import ndtr, ndtri, rel_entr

from benchmarks.generate import OUTLIER, SHARES, Case
from pipefault.detectors.psi import PSI
from pipefault.detectors.robust_zscore import RobustZScore

Floats = NDArray[np.float64]


def true_effects(case: Case) -> dict[str, float]:
    """The effect for each detector that can compare the case. PSI is infinite if a bin that is
    empty in the reference is not empty in the current sample."""
    missing = case.how.get("missing", 0.0)
    if case.kind == "category":
        after = np.array(case.how.get("shares", SHARES))
        before = np.append(SHARES, np.zeros(len(after) - len(SHARES)))
        return _binned(before, after, missing)
    bins = PSI(columns=["value"]).bins
    edges = np.concatenate([[-np.inf], ndtri(np.arange(1, bins) / bins), [np.inf]])
    grid = np.arange(-12, 12, 0.001)  # fine enough for the four decimals that are published
    limit = RobustZScore(columns=["value"]).cutoff  # in standard deviations of normal(0, 1)
    tail = [1 - _cdf(limit, how) + _cdf(-limit, how) for how in ({}, case.how)]
    return {
        **_binned(np.diff(_cdf(edges, {})), np.diff(_cdf(edges, case.how)), missing),
        "ks": float(np.max(np.abs(_cdf(grid, case.how) - _cdf(grid, {})))),
        "robust_zscore": float(tail[1] - tail[0]),
    }


def _cdf(x: Any, how: dict[str, Any]) -> Any:
    """The share of the values that are present at or below x."""
    far = how.get("outliers", 0.0)
    near = ndtr((x - how.get("mean", 0.0)) / how.get("spread", 1.0))
    return (1 - far) * near + far * (
        np.greater_equal(x, -OUTLIER) + np.greater_equal(x, OUTLIER)
    ) / 2


def _binned(before: Floats, after: Floats, missing: float) -> dict[str, float]:
    p, q = np.append(before, 0.0), np.append(after * (1 - missing), missing)
    middle = (p + q) / 2
    # As in the definition, a bin that is empty on both sides adds nothing.
    psi = np.sum(rel_entr(p, q) + rel_entr(q, p))
    divergence = np.sum(rel_entr(p, middle) + rel_entr(q, middle)) / 2 / math.log(2)
    return {"psi": float(psi), "jensen_shannon": float(divergence)}
