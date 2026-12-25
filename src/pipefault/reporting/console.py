"""The plain-text report, and the wording it shares with the Markdown one."""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping

from pipefault.detectors.base import Outcome
from pipefault.errors import ConfigError
from pipefault.models import (
    AssertionResult,
    DriftCheckResult,
    PipelineFailure,
    ScenarioResult,
    Status,
    SuiteReport,
    SuiteStatus,
)

_VERDICTS = {
    SuiteStatus.PASSED: "passed",
    SuiteStatus.FAILED: "failed",
    SuiteStatus.WARNING: "warning, a non-blocking check failed",
    SuiteStatus.SKIPPED: "skipped, nothing was checked in the output",
    SuiteStatus.BASELINE_INVALID: "baseline invalid, no faults were tested",
    SuiteStatus.ERROR: "harness error, this run proves nothing",
}
_STATUS_WORDS = {Status.SKIPPED: "skipped (nothing was checked)"}
_NOTICED = {True: "noticed by", False: "not noticed by", None: "no answer from"}

Escape = Callable[[str], str]


def one_line(text: str) -> str:
    """Replace newlines and control characters, so text cannot start a line or add colour."""
    return "".join(char if char.isprintable() else " " for char in text)


def _harness_failed(report: SuiteReport) -> bool:
    return report.error is not None or report.status is SuiteStatus.ERROR


def headline(report: SuiteReport) -> str:
    status = SuiteStatus.ERROR if _harness_failed(report) else report.status
    return f"pipefault: {_VERDICTS[status]}"


def reason_sentence(report: SuiteReport, escape: Escape) -> str:
    return f"{_pipeline_sentence(report, escape)}{_drift_sentence(report)}"


def _drift_sentence(report: SuiteReport) -> str:
    if report.drift is None:
        return ""
    return f" Drift checks on the clean input: {_counts(c.status for c in report.drift.checks)}."


def _pipeline_sentence(report: SuiteReport, escape: Escape) -> str:
    if _harness_failed(report):
        detail = f": {escape(report.error)}" if report.error else "."
        return f"The harness failed, so this run proves nothing{detail}"
    if report.status is SuiteStatus.BASELINE_INVALID:
        return "The baseline was invalid: the run on clean input cannot be used for comparison."
    if not report.scenarios:
        return "No scenarios ran, so nothing was checked."
    total = len(report.scenarios)
    counts = _counts((s.status for s in report.scenarios), _STATUS_WORDS)
    return f"Of {total} scenario{'s' if total != 1 else ''}: {counts}."


def _counts(statuses: Iterable[Status], words: Mapping[Status, str] = {}) -> str:
    found = Counter(statuses)
    order = (Status.ERROR, Status.FAILED, Status.WARNING, Status.PASSED, Status.SKIPPED)
    return ", ".join(f"{found[s]} {words.get(s, s.value)}" for s in order if found[s])


def status_word(status: Status) -> str:
    return _STATUS_WORDS.get(status, status.value)


def result_word(scenario: ScenarioResult) -> str:
    """The scenario status, plus any skipped checks that a pass would otherwise hide."""
    word = status_word(scenario.status)
    skipped = sum(check.status is Status.SKIPPED for check in scenario.assertions)
    if skipped and scenario.status is not Status.SKIPPED:
        word += f" ({skipped} check{'s' if skipped != 1 else ''} skipped: nothing was checked)"
    return word


def problems(
    checks: list[AssertionResult], failure: PipelineFailure | None, escape: Escape
) -> list[str]:
    """One line for the pipeline failure and for each check that did not pass."""
    lines = []
    if failure:
        line = f"Pipeline failure: {escape(failure.exception_type)}"
        if failure.location:
            line += f" at {escape(failure.location)}"
        if failure.message:
            line += f": {escape(failure.message)}"
        lines.append(line)
    lines += [
        f"{status_word(check.status)}: {escape(check.name)}: {escape(check.message)}"
        for check in checks
        if check.status is not Status.PASSED
    ]
    return lines


def drift_word(check: DriftCheckResult) -> str:
    """The status, and for a skip the reason, because "nothing was checked" can be untrue."""
    if check.status is not Status.SKIPPED:
        return check.status.value
    enough = check.outcome is not Outcome.NOT_ENOUGH_DATA
    return f"skipped ({'not compared' if enough else 'not enough data'})"


def noticed_by(scenario: ScenarioResult, noticed: bool | None, escape: Escape) -> str:
    """The detectors that noticed the fault, that did not, or, for None, that cannot tell."""
    return ", ".join(
        escape(d.name) + (" (could not run)" if d.outcome is None else "")
        for d in scenario.drift
        if d.noticed is noticed
    )


def baseline_result(report: SuiteReport) -> str:
    baseline = report.baseline
    rows_out = "no output" if baseline.rows_out is None else f"{baseline.rows_out} rows out"
    return f"{status_word(baseline.status)}. {baseline.rows_in} rows in, {rows_out}."


def run_facts(report: SuiteReport, escape: Escape) -> list[str]:
    versions = ", ".join(
        f"{escape(name)} {escape(version)}" for name, version in sorted(report.versions.items())
    )
    return [
        f"seed {report.seed}",
        f"input {escape(report.input.path)}",
        f"{report.input.rows} rows",
        f"sha256 {escape(report.input.sha256[:12])}",
        f"engine {escape(report.engine)}",
        versions,
    ]


def render_console(report: SuiteReport) -> str:
    lines = [headline(report), reason_sentence(report, one_line)]
    if report.not_run:
        lines.append(f"Did not run: {', '.join(map(one_line, report.not_run))}")
    for scenario in report.scenarios:
        fault = one_line(scenario.summary or scenario.type)
        lines.append(
            f"  {result_word(scenario)}  {one_line(scenario.id)}: {fault}."
            f" {one_line(scenario.reason)}"
        )
        found = problems(scenario.assertions, scenario.pipeline_failure, one_line)
        lines += [f"      {line}" for line in found]
        seen = [
            f"{words} {names}"
            for noticed, words in _NOTICED.items()
            if (names := noticed_by(scenario, noticed, one_line))
        ]
        if seen:
            lines.append(f"      Drift checks: {'; '.join(seen)}")
    if report.drift:
        lines.append(f"Drift from {one_line(report.drift.reference.path)} (clean input):")
        lines += [
            f"  {drift_word(check)}  {one_line(check.name)}: {one_line(check.message)}"
            for check in report.drift.checks
        ]
    baseline = report.baseline
    lines.append(f"Baseline (clean input): {baseline_result(report)}")
    if baseline.problem:
        lines.append(f"      Problem: {one_line(baseline.problem)}")
    found = problems(baseline.assertions, baseline.pipeline_failure, one_line)
    lines += [f"      {line}" for line in found]
    lines.append(", ".join(run_facts(report, one_line)))
    return "\n".join(lines) + "\n"


def render_failure(error: BaseException, *, include_error_messages: bool) -> str:
    """Say why there is no report. An error's text can quote data, so it needs asking for."""
    if not isinstance(error, ConfigError):
        detail = f": {one_line(str(error))}" if include_error_messages else ""
        return f"pipefault itself failed, so nothing was proven ({type(error).__name__}{detail})"
    lines = str(error).splitlines() if error.multiline else [str(error)]
    text = "\n".join(["Configuration error", *map(one_line, lines)])
    if error.__cause__ and include_error_messages:
        text += f"\nCaused by: {one_line(str(error.__cause__))}"
    elif error.__cause__:
        text += "\nAdd --include-error-messages for the original error."
    return text
