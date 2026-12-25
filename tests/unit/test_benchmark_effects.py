"""The exact effects agree with closed forms, and with the detectors on large samples."""

import math

import numpy as np
import pytest

from benchmarks.effects import true_effects
from benchmarks.generate import CASES, UNCHANGED
from benchmarks.run import DETECTORS, scored

CHANGED = [name for name, case in CASES.items() if name != UNCHANGED[case.kind]]


def test_closed_forms() -> None:
    # Two normals d apart have a Kolmogorov-Smirnov distance of 2 * Phi(d / 2) - 1.
    small, medium = (true_effects(CASES[f"mean_shift_{size}"]) for size in ("small", "medium"))
    assert small["ks"] == pytest.approx(math.erf(0.125 / math.sqrt(2)), abs=1e-6)
    assert medium["ks"] == pytest.approx(math.erf(0.25 / math.sqrt(2)), abs=1e-6)
    # Shares (0.40, 0.30, 0.15, 0.10, 0.05) against (0.55, 0.20, 0.13, 0.08, 0.04).
    by_hand = (
        0.15 * math.log(0.55 / 0.40)
        + 0.10 * math.log(0.30 / 0.20)
        + 0.02 * math.log(0.15 / 0.13)
        + 0.02 * math.log(0.10 / 0.08)
        + 0.01 * math.log(0.05 / 0.04)
    )
    assert true_effects(CASES["imbalance"])["psi"] == pytest.approx(by_hand)


def test_a_bin_that_is_new_makes_psi_infinite() -> None:
    infinite = {name for name in CHANGED if math.isinf(true_effects(CASES[name])["psi"])}
    assert infinite == {"new_category", "missing", "missing_categories"}


@pytest.mark.parametrize("name", CHANGED)
def test_the_detectors_measure_the_same_on_large_samples(name: str) -> None:
    rng, case = np.random.default_rng(3), CASES[name]
    reference, current = (
        c.draw(rng, 500_000).to_frame() for c in (CASES[UNCHANGED[case.kind]], case)
    )
    effects = true_effects(case)
    for detector in scored(name):
        if math.isfinite(effects[detector]):
            found = DETECTORS[detector].compare(reference, current, "value").effect
            assert found == pytest.approx(effects[detector], abs=0.004), detector
