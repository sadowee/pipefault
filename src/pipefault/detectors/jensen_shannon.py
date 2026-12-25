"""Jensen-Shannon divergence: how far apart are the shares of rows in a column's bins?"""

from __future__ import annotations

from typing import ClassVar, Literal

import numpy as np

from pipefault.detectors.base import Threshold
from pipefault.detectors.binning import BinnedCheck, Bins


class JensenShannon(BinnedCheck):
    """The Jensen-Shannon divergence of the bins' shares in bits, from 0 (equal) to 1 (no overlap).

    It is the divergence, not its square root, and nothing is added to the bins.
    """

    label: ClassVar[str] = "Jensen-Shannon divergence"
    # The test is PSI's, on the same bins: the divergence's own chi-square approximation gave up
    # to 76% false alarms with 200 categories.
    _test: ClassVar[str] = (
        "Jensen-Shannon divergence in bits, without smoothing; the p-value is from PSI's "
        "chi-square test, which adds 0.5 to every bin of both samples"
    )

    type: Literal["jensen_shannon"] = "jensen_shannon"
    threshold: Threshold = 0.04

    def _measure(self, bins: Bins) -> tuple[float, None]:
        # Imported here because only drift checks need it.
        from scipy.special import rel_entr

        p, q = (side / side.sum() for side in (bins.reference, bins.current))
        middle = (p + q) / 2
        nats = float(np.sum(rel_entr(p, middle) + rel_entr(q, middle))) / 2
        # Rounding can put shares that barely differ just below zero.
        return max(0.0, nats / float(np.log(2))), None
