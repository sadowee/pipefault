"""Population stability index: have the shares of rows in a column's bins moved?"""

from __future__ import annotations

from typing import ClassVar, Literal

from pipefault.detectors.base import Threshold
from pipefault.detectors.binning import BinnedCheck, Bins, chance, psi


class PSI(BinnedCheck):
    """The population stability index of the bins' shares, with 0.5 added to every bin.

    The usual threshold of 0.2 is a convention: on few rows, chance alone passes it often, so the
    result also says how often.
    """

    label: ClassVar[str] = "PSI"
    _test: ClassVar[str] = (
        "population stability index with a chi-square test; 0.5 is added to every bin of both "
        "samples"
    )

    type: Literal["psi"] = "psi"
    threshold: Threshold = 0.2

    def _measure(self, bins: Bins) -> tuple[float, float]:
        # One bin holds every row of both samples, so chance cannot move PSI at all.
        rate = chance(self.threshold, bins)[1] if len(bins.reference) > 1 else 0.0
        return psi(bins.reference, bins.current), rate
