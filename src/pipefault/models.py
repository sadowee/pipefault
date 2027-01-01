"""Results of a run. These models define the JSON report."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from pipefault.detectors.base import Outcome

SCHEMA_VERSION = 1


class Status(StrEnum):
    """Result of one assertion or one scenario."""

    PASSED = "passed"
    FAILED = "failed"
    WARNING = "warning"
    SKIPPED = "skipped"
    ERROR = "error"


class SuiteStatus(StrEnum):
    """Result of a whole run."""

    PASSED = "passed"
    FAILED = "failed"
    WARNING = "warning"
    SKIPPED = "skipped"
    BASELINE_INVALID = "baseline_invalid"
    ERROR = "error"


EXIT_CONFIG_ERROR = 2
EXIT_CODES = {
    SuiteStatus.PASSED: 0,
    SuiteStatus.WARNING: 0,
    SuiteStatus.SKIPPED: 0,
    SuiteStatus.FAILED: 1,
    SuiteStatus.BASELINE_INVALID: 3,
    SuiteStatus.ERROR: 4,
}


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AssertionResult(_Result):
    name: str
    type: str
    status: Status
    blocking: bool
    message: str
    details: dict[str, int | float | list[str]] = {}


class PipelineFailure(_Result):
    """The user's transformation raised, or returned something unusable."""

    exception_type: str
    location: str | None
    """``file:line`` in the user's code, relative to the config file."""
    message: str | None = None
    """Our own hint, or the exception's text if it was asked for, because that can quote data."""


class BaselineResult(_Result):
    status: Status
    rows_in: int
    rows_out: int | None
    assertions: list[AssertionResult] = []
    pipeline_failure: PipelineFailure | None = None
    problem: str | None = None
    """Why the baseline is invalid, in words, when no single assertion says so."""


class DriftResult(_Result):
    """One detector's comparison of one column with the reference."""

    name: str
    type: str
    column: str
    settings: dict[str, Any]
    outcome: Outcome | None
    """None if the detector itself failed."""
    message: str
    method: str = ""
    reference_rows: int
    current_rows: int
    reference_missing: int | None = None
    current_missing: int | None = None
    effect: float | None = None
    statistic: float | None = None
    p_value: float | None = None
    false_alarm_rate: float | None = None


class DriftCheckResult(DriftResult):
    """A comparison with the clean input, which can fail the run."""

    status: Status
    blocking: bool


class DriftObservation(DriftResult):
    """A comparison with a faulted input, which cannot affect the run."""

    noticed: bool | None
    """None if there is no telling, for example because the clean input already drifts."""


class ScenarioResult(_Result):
    id: str
    type: str
    status: Status
    expect: str
    reason: str
    settings: dict[str, Any]
    rows_before: int
    rows_after: int | None = None
    rows_affected: int | None = None
    columns_affected: list[str] = []
    summary: str | None = None
    rows_out: int | None = None
    assertions: list[AssertionResult] = []
    pipeline_failure: PipelineFailure | None = None
    drift: list[DriftObservation] = []


class RunInfo(_Result):
    """Everything that differs between two otherwise identical runs."""

    id: str
    started_at: str
    duration_seconds: float


class InputInfo(_Result):
    path: str
    sha256: str
    rows: int
    columns: int


class DriftReport(_Result):
    reference: InputInfo
    checks: list[DriftCheckResult]


class SuiteReport(_Result):
    schema_version: int = SCHEMA_VERSION
    run: RunInfo
    status: SuiteStatus
    seed: int
    callable: str
    engine: str
    input: InputInfo
    tables: dict[str, InputInfo] = {}
    """The other tables of a query, by name."""
    translated_from: str | None = None
    """The dialect of a query that DuckDB ran in translation."""
    untested: list[str] = []
    """What the query uses whose translation pipefault's own tests do not cover."""
    versions: dict[str, str]
    baseline: BaselineResult
    scenarios: list[ScenarioResult] = []
    drift: DriftReport | None = None
    not_run: list[str] = []
    """Scenario ids that did not run because the baseline was invalid."""
    error: str | None = None
    """A harness problem that affects the whole run."""

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.status]
