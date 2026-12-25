"""Counting two samples into the same bins, and what the binned detectors share."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, ClassVar

import numpy as np
import polars as pl
from numpy.typing import NDArray
from pydantic import Field

from pipefault.detectors.base import Comparison, DriftCheck, Outcome, Sample, not_compared
from pipefault.scenarios.numeric import finite_values

# A category that the two samples together expect fewer rows of than this, in the smaller one.
_FEWEST_EXPECTED = 5
# Added to every bin of both samples, so that an empty bin does not make PSI infinite.
_SMOOTHING = 0.5


@dataclass(frozen=True)
class Bins:
    """The rows of each sample in each bin. No bin is empty in both."""

    reference: NDArray[np.int64]
    current: NDArray[np.int64]
    rule: str
    """How the bins were made, in counts only."""
    only_missing: bool = False
    """No category was common enough to compare, so only the missing values were."""


def bin_counts(reference: pl.Series, current: pl.Series, bins: int) -> Bins:
    """Count both columns into the same bins.

    The reference must have at least one value. Missing values (null, and for numbers NaN and
    infinity) go in one more bin, if either side has any. Numbers with more than ``bins`` distinct
    values in the reference are cut at its quantiles, and a value equal to an edge falls in the
    lower bin. A value common enough to fill a bin has one of its own.

    Otherwise each value is a category, and so is each text or true/false value. A category that
    is rare in both samples together is pooled with the other rare ones.
    """
    before, after = _present(reference), _present(current)
    values = before.to_numpy() if reference.dtype.is_numeric() else np.empty(0)
    distinct, times = np.unique(values, return_counts=True)
    if len(distinct) > bins:
        # Halved, because the gap between the largest floats would overflow.
        edges = 2 * np.quantile(values / 2, np.arange(1, bins) / bins)
        # Without a bin of its own, a common value could move to a neighbour and nobody would see.
        frequent = distinct[times * bins >= len(values)]
        with np.errstate(over="ignore"):  # just below the lowest float is minus infinity
            edges = np.unique(np.concatenate([edges, frequent, np.nextafter(frequent, -np.inf)]))
        a, b = (
            np.bincount(np.searchsorted(edges, side, side="left"), minlength=len(edges) + 1)
            for side in (values, after.to_numpy())
        )
        kind, pooled = "quantile", 0
    else:
        a, b, pooled = _category_counts(before, after, len(reference), len(current))
        kind = "category"

    used = a + b > 0
    a, b = a[used], b[used]
    common = len(a) - (1 if pooled else 0)
    rule = f"{common} {'bin' if common == 1 else 'bins'}, one per category"
    if kind == "quantile":
        rule = f"{common} quantile {'bin' if common == 1 else 'bins'}"
    if pooled:
        rest = f"1 bin for {pooled} rare {'category' if pooled == 1 else 'categories'}"
        rule = f"{rule}, {rest}" if common else rest
    missing = (len(reference) - len(before), len(current) - len(after))
    only_missing = bool(pooled) and common == 0
    if any(missing):
        a, b = np.append(a, missing[0]), np.append(b, missing[1])
        rule += ", 1 bin for missing values"
    return Bins(a.astype(np.int64), b.astype(np.int64), rule, only_missing)


def _present(column: pl.Series) -> pl.Series:
    """The values that are not missing: numbers as Float64, everything else as text."""
    if column.dtype.is_numeric():
        return finite_values(column.to_frame(), column.name).drop_nulls()
    return column.drop_nulls().cast(pl.String)


def _category_counts(
    before: pl.Series, after: pl.Series, n: int, m: int
) -> tuple[NDArray[np.int64], NDArray[np.int64], int]:
    """Rows per category, the rare ones pooled into the last bin, and how many were pooled.

    ``n`` and ``m`` are all the rows, missing ones too.
    """
    values = pl.concat([before, after]).alias("value")
    first = pl.Series("first", np.arange(len(values)) < len(before))
    # Sorted, so that the order of the bins, and so the rounding of their sum, never varies.
    table = pl.DataFrame([values, first]).group_by("value").agg(pl.col("first").sum(), pl.len())
    table = table.sort("value")
    a = table["first"].to_numpy().astype(np.int64)
    total = table["len"].to_numpy().astype(np.int64)
    # From both samples together: choosing by the reference alone gave up to 81% false alarms.
    rare = total * min(n, m) < _FEWEST_EXPECTED * (n + m)
    pooled = int(rare.sum())
    b = total - a
    if pooled:
        a, b = (np.append(side[~rare], side[rare].sum()) for side in (a, b))
    return a, b, pooled


def psi(reference: NDArray[np.int64], current: NDArray[np.int64]) -> float:
    """The population stability index of two counts per bin, with 0.5 added to every bin."""
    p, q = (
        (side + _SMOOTHING) / (side.sum() + _SMOOTHING * len(side)) for side in (reference, current)
    )
    return float(np.sum((q - p) * np.log(q / p)))


def chance(psi_value: float, bins: Bins) -> tuple[float, float]:
    """The chi-square statistic for a PSI, and how often chance alone gives one at least as large.

    PSI / (1/n + 1/m) is roughly chi-square with one degree of freedom fewer than there are bins,
    when both samples come from one source.
    """
    statistic = psi_value / (1 / int(bins.reference.sum()) + 1 / int(bins.current.sum()))
    freedom = len(bins.reference) - 1
    if freedom == 0:
        return statistic, 1.0
    # Imported here because drift checks alone need it. Much quicker than scipy.stats.
    from scipy.special import chdtrc

    return statistic, float(chdtrc(freedom, statistic))


class BinnedCheck(DriftCheck):
    """A detector that compares the share of rows in each bin.

    Null hypothesis: both samples have the same share of rows in every bin. The p-value is that of
    PSI's chi-square approximation, whichever effect is compared with the threshold. Bins, rare
    categories and missing values are treated as in ``bin_counts``.
    """

    _test: ClassVar[str]
    """The effect, the test and the smoothing, for ``method``."""

    bins: Annotated[int, Field(ge=2, le=100, strict=True)] = 10

    def _compare(self, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Comparison:
        before, after = reference[column], current[column]
        fewest = min(len(before), len(after))
        samples = tuple(Sample(len(s), len(s) - len(_present(s))) for s in (before, after))
        if samples[0].missing == samples[0].rows:
            return not_compared(f"column '{column}' has no values in the reference", *samples)
        if fewest < _FEWEST_EXPECTED:  # the 0.5 added to every bin would hide any difference
            return not_compared(f"{fewest} rows are too few to compare shares", *samples)
        counted = bin_counts(before, after, self.bins)
        statistic, p_value = chance(psi(counted.reference, counted.current), counted)
        effect, false_alarm_rate = self._measure(counted)
        result = self._result(
            *samples,
            method=(
                f"{self._test}; null hypothesis: both samples have the same share of rows in "
                f"every bin; {counted.rule}; missing values (null, and for numbers NaN and "
                "infinity), if there are any, are counted in one more bin"
            ),
            effect=effect,
            statistic=statistic,
            p_value=p_value,
            false_alarm_rate=false_alarm_rate,
        )
        if counted.only_missing and result.outcome is not Outcome.DRIFT:
            why = f"column '{column}' has no category that is common enough to compare"
            return not_compared(why, *samples)
        return result

    def _measure(self, bins: Bins) -> tuple[float, float | None]:
        """The effect, and how often chance alone puts it above the threshold, where known."""
        raise NotImplementedError
