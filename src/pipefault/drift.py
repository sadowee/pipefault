"""Compares the pipeline's input with a reference dataset, clean and with each fault.

Only the comparison with the clean input can affect a run. For a faulted input, the report says
whether a detector noticed the fault, which is a fact about the detector.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from functools import cached_property
from typing import Any

import polars as pl

from pipefault.config import AnyDriftCheck, DriftConfig
from pipefault.detectors.base import Outcome
from pipefault.errors import ConfigError
from pipefault.models import DriftCheckResult, DriftObservation, Status

_STATUSES = {
    Outcome.DRIFT: Status.FAILED,
    Outcome.NO_DRIFT: Status.PASSED,
    Outcome.NOT_ENOUGH_DATA: Status.SKIPPED,
    Outcome.NOT_COMPARED: Status.SKIPPED,
}


@dataclass(frozen=True)
class DriftChecks:
    """The configured checks and the two datasets they compare."""

    config: DriftConfig
    reference: pl.DataFrame
    clean: pl.DataFrame

    def check_fit(self) -> None:
        """Raise ``ConfigError`` if a check cannot run on the clean input."""
        for i, check in enumerate(self.config.checks):
            for column in check.columns:
                problem = check.problem(self.reference, self.clean, column)
                if problem:
                    raise ConfigError(problem, f"drift.checks[{i}].columns")

    def on_clean_input(self) -> list[DriftCheckResult]:
        results = []
        for check, column in self._each():
            if self._same_data:
                facts = _not_compared(self.reference, self.clean)
            else:
                facts = _compare(check, self.reference, self.clean, column)
            outcome = facts["outcome"]
            status = Status.ERROR if outcome is None else _STATUSES[outcome]
            if status is Status.FAILED and not check.blocking:
                status = Status.WARNING
            results.append(
                DriftCheckResult(
                    **_identity(check, column), **facts, status=status, blocking=check.blocking
                )
            )
        return results

    def on_faulted_input(
        self, faulted: pl.DataFrame, clean: list[DriftCheckResult]
    ) -> list[DriftObservation]:
        results = []
        for (check, column), before in zip(self._each(), clean, strict=True):
            facts = _compare(check, self.reference, faulted, column)
            clean_outcome = Outcome.NO_DRIFT if self._same_data else before.outcome
            results.append(
                DriftObservation(
                    **_identity(check, column),
                    **facts,
                    noticed=_noticed(clean_outcome, facts["outcome"]),
                )
            )
        return results

    @cached_property
    def _same_data(self) -> bool:
        if set(self.reference.columns) != set(self.clean.columns):
            return False
        return self.reference.equals(self.clean.select(self.reference.columns))

    def _each(self) -> Iterator[tuple[AnyDriftCheck, str]]:
        return ((check, column) for check in self.config.checks for column in check.columns)


def _noticed(clean: Outcome | None, faulted: Outcome | None) -> bool | None:
    """Whether the fault caused an alarm, or None if there is no telling.

    If the clean input already drifts, or might, then an alarm proves nothing about the fault.
    """
    if faulted is Outcome.DRIFT and clean in (Outcome.NO_DRIFT, Outcome.NOT_COMPARED):
        return True
    if faulted is Outcome.NO_DRIFT and clean is Outcome.NO_DRIFT:
        return False
    return None


def _identity(check: AnyDriftCheck, column: str) -> dict[str, Any]:
    return {
        "name": f"{check.type}({column})",
        "type": check.type,
        "column": column,
        "settings": check.model_dump(mode="json", exclude={"type", "columns", "blocking"}),
    }


def _compare(
    check: AnyDriftCheck, reference: pl.DataFrame, current: pl.DataFrame, column: str
) -> dict[str, Any]:
    try:
        return asdict(check.compare(reference, current, column))
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        return {
            "outcome": None,
            "message": f"this check could not run ({type(error).__name__})",
            "reference_rows": reference.height,
            "current_rows": current.height,
        }


def _not_compared(reference: pl.DataFrame, current: pl.DataFrame) -> dict[str, Any]:
    return {
        "outcome": Outcome.NOT_COMPARED,
        "message": "the reference and the input are the same data",
        "reference_rows": reference.height,
        "current_rows": current.height,
    }
