"""How a detector's alarms are scored. An undefined score is None, never 0 or 1."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

# The normal distribution's 97.5% point, for a two-sided 95% interval.
_Z = 1.959963984540054


@dataclass(frozen=True)
class Confusion:
    """Alarms on changed data are true positives; alarms on unchanged data are false positives."""

    true_positive: int
    false_positive: int
    true_negative: int
    false_negative: int

    @property
    def precision(self) -> float | None:
        return _ratio(self.true_positive, self.true_positive + self.false_positive)

    @property
    def recall(self) -> float | None:
        return _ratio(self.true_positive, self.true_positive + self.false_negative)

    @property
    def f1(self) -> float | None:
        if self.precision is None or self.recall is None:
            return None
        found = 2 * self.true_positive
        return _ratio(found, found + self.false_positive + self.false_negative)

    @property
    def false_positive_rate(self) -> float | None:
        return _ratio(self.false_positive, self.false_positive + self.true_negative)


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def wilson(successes: int, trials: int) -> tuple[float, float]:
    """The 95% Wilson score interval for a rate. ``trials`` must be above zero."""
    rate = successes / trials
    shrink = 1 + _Z**2 / trials
    centre = (rate + _Z**2 / (2 * trials)) / shrink
    half = _Z * math.sqrt(rate * (1 - rate) / trials + _Z**2 / (4 * trials**2)) / shrink
    # Rounding can leave the ends a hair outside 0 to 1.
    return max(0.0, centre - half), min(1.0, centre + half)


def latency(alarms: Sequence[bool], change_at: int) -> tuple[int | None, bool]:
    """Batches to the first alarm from the change on, and whether one came before the change.

    ``alarms[0]`` is batch 1. An alarm on batch ``change_at`` has latency 1. None means that no
    batch from the change on raised an alarm.
    """
    after = alarms[change_at - 1 :]
    return (after.index(True) + 1 if True in after else None), any(alarms[: change_at - 1])


def median_latency(latencies: Sequence[int | None]) -> float | None:
    """The median over all sequences, where "never detected" is later than any number.

    None when the middle of the ranking is a sequence that never detected the change.
    """
    middle = statistics.median(math.inf if value is None else value for value in latencies)
    return None if math.isinf(middle) else float(middle)
