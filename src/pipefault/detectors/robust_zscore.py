"""Has the share of values far from the reference's median grown?"""

from __future__ import annotations

from typing import ClassVar, Literal

import polars as pl

from pipefault.detectors.base import (
    Comparison,
    DriftCheck,
    Share,
    Threshold,
    not_compared,
    present_values,
)
from pipefault.scenarios.outliers import _MAD_TO_STD


class RobustZScore(DriftCheck):
    """The increase in the share of outliers, from the reference to the input.

    An outlier is a value more than ``cutoff`` * 1.4826 * MAD from the median, where the median and
    the median absolute deviation (MAD) are the reference's, for both samples. Null hypothesis: both
    samples have the same share of outliers. The p-value is Fisher's exact test, one-sided, so only
    a rise can be drift. Null, NaN and infinity are left out and counted. There are no bins. A
    reference whose MAD is zero gives no spread to measure by, so it is not compared.
    """

    label: ClassVar[str] = "increase in outlier share"
    kinds: ClassVar[tuple[str, ...]] = ("numbers",)

    type: Literal["robust_zscore"] = "robust_zscore"
    threshold: Share = 0.01
    cutoff: Threshold = 3.5

    def _compare(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Comparison:
        before, reference_sample = present_values(reference, column)
        after, current_sample = present_values(current, column)
        for side, values in (("reference", before), ("input", after)):
            if values.is_empty():
                why = f"column '{column}' has no finite values in the {side}"
                return not_compared(why, reference_sample, current_sample)
        median: float = before.median()  # type: ignore[assignment]
        deviation: float = (before - median).abs().median()  # type: ignore[assignment]
        if deviation == 0:
            why = (
                f"column '{column}' has a median absolute deviation of zero in the reference, "
                "so there is no spread to measure outliers by"
            )
            return not_compared(why, reference_sample, current_sample)
        limit = self.cutoff * _MAD_TO_STD * deviation
        a, b = (int(((values - median).abs() > limit).sum()) for values in (before, after))
        n, m = len(before), len(after)
        if b == 0 and m * self.threshold < 1:  # a single outlier would already be above it
            why = (
                f"{m} values are too few to show an increase of {self.threshold:g} "
                "in the outlier share"
            )
            return not_compared(why, reference_sample, current_sample)
        # Imported here because it takes half a second, and only drift checks need it.
        from scipy import stats

        return self._result(
            reference_sample,
            current_sample,
            method=(
                "robust z-score with Fisher's exact test, one-sided; null hypothesis: both "
                "samples have the same share of outliers; an outlier is more than "
                f"{self.cutoff:g} * {_MAD_TO_STD} median absolute deviations from the median, "
                "both taken from the reference; missing values (null, NaN, infinity) are left out"
            ),
            # One division, so that a rise equal to the threshold is not rounded above it.
            effect=(b * n - a * m) / (n * m),
            statistic=float(b),
            p_value=float(stats.hypergeom.sf(b - 1, n + m, a + b, m)),
        )
