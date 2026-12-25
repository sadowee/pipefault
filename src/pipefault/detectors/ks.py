"""Two-sample Kolmogorov-Smirnov: has the shape of a number column's distribution changed?"""

from __future__ import annotations

import math
from typing import ClassVar, Literal

import polars as pl

from pipefault.detectors.base import (
    Comparison,
    DriftCheck,
    Share,
    not_compared,
    present_values,
)

# Above this many values in the larger sample, SciPy's large-sample formula is used.
_EXACT_UP_TO = 1000


class KS(DriftCheck):
    """The largest gap, D, between the two cumulative distributions.

    Null hypothesis: both samples come from the same distribution. Null, NaN and infinity are left
    out and counted. There are no bins. The p-value is exact when the larger sample has at most
    1,000 values and SciPy's large-sample formula above that. Both assume no ties: ties make the
    p-value too large, so they can hide drift but not invent it, which is the safe direction.
    """

    label: ClassVar[str] = "D"
    kinds: ClassVar[tuple[str, ...]] = ("numbers",)

    type: Literal["ks"] = "ks"
    threshold: Share = 0.1

    def _compare(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Comparison:
        before, reference_sample = present_values(reference, column)
        after, current_sample = present_values(current, column)
        for side, values in (("reference", before), ("input", after)):
            if values.is_empty():
                why = f"column '{column}' has no finite values in the {side}"
                return not_compared(why, reference_sample, current_sample)
        # Imported here because it takes half a second, and only drift checks need it.
        from scipy import stats

        exact = max(len(before), len(after)) <= _EXACT_UP_TO
        test = stats.ks_2samp(
            before.to_numpy(), after.to_numpy(), method="exact" if exact else "asymp"
        )
        # Every gap is a whole number of these steps, and rounding must not decide at the threshold.
        steps = math.lcm(len(before), len(after))
        distance = round(float(test.statistic) * steps) / steps
        return self._result(
            reference_sample,
            current_sample,
            method=(
                "two-sample Kolmogorov-Smirnov; null hypothesis: both samples come from the "
                f"same distribution; {'exact' if exact else 'large-sample'} p-value, "
                "which assumes no tied values, so ties can hide drift; "
                "missing values (null, NaN, infinity) are left out"
            ),
            effect=distance,
            statistic=distance,
            p_value=float(test.pvalue),
        )
