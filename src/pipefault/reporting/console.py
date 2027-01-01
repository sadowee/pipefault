"""The terminal report, and the wording it shares with the Markdown one."""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from io import StringIO
from typing import NamedTuple

from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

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
# A Status and a SuiteStatus of the same name are the same key.
_COLOURS = {
    "passed": "green",
    "failed": "red",
    "error": "red",
    "baseline_invalid": "red",
    "warning": "yellow",
    "skipped": "yellow",
}
_MARKS = {"passed": "\u2713", "failed": "\u2717", "error": "\u2717", "warning": "!", "skipped": "-"}
MARKS = "".join(_MARKS.values())
_FIRST_LINE_WORDS = {
    Status.ERROR: "could not run",
    Status.FAILED: "failed",
    Status.WARNING: "gave a warning",
    Status.PASSED: "passed",
    Status.SKIPPED: "skipped: nothing was checked",
}
GAP = Text(" ")  # Rich drops an indented line that is empty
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
        lines.append(f"Pipeline failure: {_failure(failure, escape)}")
    lines += [
        f"{status_word(check.status)}: {escape(check.name)}: {escape(check.message)}"
        for check in checks
        if check.status is not Status.PASSED
    ]
    return lines


def _failure(failure: PipelineFailure, escape: Escape) -> str:
    line = escape(failure.exception_type)
    if failure.location:
        line += f" at {escape(failure.location)}"
    if failure.message:
        line += f": {escape(failure.message)}"
    return line


def drift_word(check: DriftCheckResult) -> str:
    """The status, and for a skip the reason, because "nothing was checked" can be untrue."""
    if check.status is not Status.SKIPPED:
        return check.status.value
    return f"skipped ({_why_skipped(check)})"


def _why_skipped(check: DriftCheckResult) -> str:
    return "not enough data" if check.outcome is Outcome.NOT_ENOUGH_DATA else "not compared"


def noticed_by(scenario: ScenarioResult, noticed: bool | None, escape: Escape) -> str:
    """The detectors that noticed the fault, that did not, or, for None, that cannot tell."""
    return ", ".join(
        escape(d.name) + (" (could not run)" if d.outcome is None else "")
        for d in scenario.drift
        if d.noticed is noticed
    )


def baseline_result(report: SuiteReport) -> str:
    return f"{status_word(report.baseline.status)}. {_baseline_rows(report)}."


def _baseline_rows(report: SuiteReport) -> str:
    baseline = report.baseline
    rows_out = "no output" if baseline.rows_out is None else f"{baseline.rows_out} rows out"
    return f"{baseline.rows_in} rows in, {rows_out}"


def run_facts(report: SuiteReport, escape: Escape) -> list[str]:
    versions = ", ".join(
        f"{escape(name)} {escape(version)}" for name, version in sorted(report.versions.items())
    )
    return [
        f"seed {report.seed}",
        f"input {escape(report.input.path)}",
        f"{report.input.rows} rows",
        f"sha256 {escape(report.input.sha256[:12])}",
        *(
            f"{escape(name)} from {escape(table.path)}, {table.rows} rows, "
            f"sha256 {escape(table.sha256[:12])}"
            for name, table in report.tables.items()
        ),
        f"engine {escape(report.engine)}",
        *([f"translated from {report.translated_from.title()}"] if report.translated_from else []),
        *(
            [f"translation not tested by pipefault: {escape(', '.join(report.untested))}"]
            if report.untested
            else []
        ),
        versions,
    ]


def render_console(report: SuiteReport) -> str:
    """The report as plain text, without marks, which pytest may print where they do not exist."""
    return plain(report_view(report, marks=False))


def plain(view: RenderableType) -> str:
    """The text of a view: no colour codes, and no line wrapped or cut."""
    file = StringIO()
    Console(
        file=file,
        width=1_000_000,
        height=25,  # Rich ignores the width without it if TERM=dumb
        color_system=None,
        legacy_windows=False,
        force_jupyter=False,
    ).print(view)
    return "".join(f"{line.rstrip()}\n" for line in file.getvalue().splitlines())


def badge(status: SuiteStatus, text: str, label: str = "") -> RenderableType:
    """A coloured label, and what it means for the reader."""
    label = label or status.value.replace("_", " ").upper()
    style = (
        "bold white on red" if _COLOURS[status] == "red" else f"bold black on {_COLOURS[status]}"
    )
    return side_by_side(Text(f" {label} ", style), Text(text, "bold"), gap=1)


def report_view(report: SuiteReport, *, marks: bool) -> RenderableType:
    """The verdict, then the clean input and each scenario with its problems beneath."""
    items = result_items(report, marks=marks)
    what = f"{one_line(report.callable)} on {one_line(report.input.path)}"
    parts = [Text(what, "dim"), GAP, *_rows(items, marks), GAP]
    if report.not_run:
        parts += [Text(f"Did not run: {', '.join(map(one_line, report.not_run))}"), GAP]
    if report.drift:
        parts += [
            Text(f"Drift from {one_line(report.drift.reference.path)} (clean input)", "bold"),
            GAP,
            *_rows(drift_items(report), marks),
            GAP,
        ]
    if report.scenarios and not _harness_failed(report):
        parts.append(_coloured_counts(scenario.status for scenario in report.scenarios))
    parts.append(Text(", ".join(run_facts(report, one_line)), "dim"))
    return Group(verdict(report), *(indent(part, 1) for part in parts))


def verdict(report: SuiteReport) -> RenderableType:
    status = SuiteStatus.ERROR if _harness_failed(report) else report.status
    return badge(status, _first_line(report))


class Item(NamedTuple):
    """One result: a line, and what belongs beneath it."""

    status: Status
    name: str
    text: Text
    details: list[RenderableType]


Tables = Mapping[tuple[str | None, int | None], RenderableType]
"""What to show beneath a check, by scenario id, None for the clean input, and its position.

The position is None for what belongs beneath the note that the output changed."""


def result_items(report: SuiteReport, *, marks: bool, tables: Tables | None = None) -> list[Item]:
    """The clean input and each scenario. With ``tables``, passed checks are listed too."""
    baseline = report.baseline
    problem = [Text(one_line(baseline.problem))] if baseline.problem else []
    unchecked = ", nothing was checked" if baseline.status is Status.SKIPPED else ""
    clean_input = Item(
        baseline.status,
        "clean input",
        Text(f"{_baseline_rows(report)}{unchecked}"),
        problem + _problems(None, baseline.assertions, baseline.pipeline_failure, marks, tables),
    )
    return [clean_input, *(_scenario(scenario, marks, tables) for scenario in report.scenarios)]


def drift_items(report: SuiteReport) -> list[Item]:
    return [_drift(check) for check in report.drift.checks] if report.drift else []


def _first_line(report: SuiteReport) -> str:
    """How many scenarios share the worst result, and what a pass would otherwise hide."""
    if report.status is SuiteStatus.BASELINE_INVALID and not _harness_failed(report):
        return "The clean input already fails, so no faults were tested. Fix this first."
    if _harness_failed(report) or not report.scenarios:
        return reason_sentence(report, one_line)
    total, statuses = len(report.scenarios), Counter(s.status for s in report.scenarios)
    worst = next(status for status in _FIRST_LINE_WORDS if statuses[status])
    line = f"{statuses[worst]} of {total} scenario{'s' if total != 1 else ''}"
    line += f" {_FIRST_LINE_WORDS[worst]}"
    skipped = sum(
        check.status is Status.SKIPPED
        for scenario in report.scenarios
        for check in scenario.assertions
        if worst is not Status.SKIPPED
    )
    if skipped:
        line += f", {skipped} check{'s' if skipped != 1 else ''} skipped"
    sentences = [line]
    if drift := _drift_sentence(report).strip(" ."):
        # When only the drift checks explain the verdict, they come first.
        scenarios_are_fine = worst in (Status.PASSED, Status.SKIPPED)
        sentences.insert(0 if scenarios_are_fine else 1, drift)
    if report.status is SuiteStatus.WARNING:
        sentences.append("Only non-blocking checks failed")
    return ". ".join(sentences) + ("." if len(sentences) > 1 else "")


def _scenario(scenario: ScenarioResult, marks: bool, tables: Tables | None) -> Item:
    text = Text(one_line(scenario.summary or scenario.type))
    details = _problems(scenario.id, scenario.assertions, scenario.pipeline_failure, marks, tables)
    passed = sum(check.status is Status.PASSED for check in scenario.assertions)
    checks = f"check{'s' if passed != 1 else ''}"
    if passed == len(scenario.assertions) and passed:
        text.append(f", {passed} {checks} passed", "dim")
    elif passed and tables is None:
        details.append(
            side_by_side(word(Status.PASSED, marks), Text(f"{passed} other {checks}", "dim"))
        )
    # With checks, the reason starts by counting them, which the lines above already show.
    reason = one_line(scenario.reason)
    if reason := reason.partition("; ")[2] if scenario.assertions else reason:
        table = tables.get((scenario.id, None)) if tables else None
        details[:0] = [Text(reason), GAP, table, GAP] if table else [Text(reason)]
    details += [
        Text(f"Drift checks: {words} {names}", "dim")
        for noticed, words in _NOTICED.items()
        if (names := noticed_by(scenario, noticed, one_line))
    ]
    return Item(scenario.status, scenario.id, text, details)


def _problems(
    scenario_id: str | None,
    checks: list[AssertionResult],
    failure: PipelineFailure | None,
    marks: bool,
    tables: Tables | None,
) -> list[RenderableType]:
    lines: list[RenderableType] = [Text(_failure(failure, one_line), "dim")] if failure else []
    places = list(enumerate(checks))
    if tables is not None:
        places.sort(key=lambda place: place[1].status is Status.PASSED)  # problems come first
    for position, check in places:
        if check.status is not Status.PASSED or tables is not None:
            nothing = "nothing was checked: " if check.status is Status.SKIPPED else ""
            text = f"{one_line(check.name)}: {nothing}{one_line(check.message)}"
            lines.append(side_by_side(word(check.status, marks), Text(text)))
        if tables and (table := tables.get((scenario_id, position))):
            lines += [GAP, table, GAP]
    return lines


def _drift(check: DriftCheckResult) -> Item:
    why = f"{_why_skipped(check)}: " if check.status is Status.SKIPPED else ""
    return Item(check.status, check.name, Text(f"{why}{one_line(check.message)}"), [])


def _rows(items: list[Item], marks: bool) -> Iterable[RenderableType]:
    """One line for each item, and an empty line around those with details beneath."""
    names = [Text(one_line(item.name), "bold") for item in items]
    # A long name moves only its own text, so one of them does not squeeze every line.
    width = min(max(name.cell_len for name in names), 30)
    for index, (item, name) in enumerate(zip(items, names, strict=True)):
        if index and (item.details or items[index - 1].details):
            yield GAP
        name.pad_right(width - name.cell_len)
        head = side_by_side(word(item.status, marks), name, item.text)
        yield Group(head, *(indent(detail, 13 if marks else 11) for detail in item.details))


def word(status: Status, marks: bool) -> Text:
    word = f"{_MARKS[status]} {status.value}" if marks else status.value
    return Text(word.ljust(9 if marks else 7), _COLOURS[status])


def _coloured_counts(statuses: Iterable[Status]) -> Text:
    parts = _counts(statuses).split(", ")
    return Text(", ").join(Text(part, _COLOURS[part.split()[1]]) for part in parts)


def side_by_side(*cells: Text, gap: int = 2) -> RenderableType:
    """Cells side by side. In a narrow terminal, the last ones wrap within their column."""
    grid = Table.grid(padding=(0, gap))
    grid.add_column(no_wrap=True)
    for _ in cells[1:]:
        grid.add_column(overflow="fold")
    grid.add_row(*cells)
    return grid


def indent(view: RenderableType, by: int) -> RenderableType:
    return Padding(view, (0, 0, 0, by), expand=False)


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


def failure_view(error: BaseException, *, include_error_messages: bool) -> RenderableType:
    title, *lines = render_failure(
        error, include_error_messages=include_error_messages
    ).splitlines()
    if not isinstance(error, ConfigError):
        return badge(SuiteStatus.ERROR, title)
    return Group(
        badge(SuiteStatus.ERROR, "Nothing was run", "CONFIG ERROR"),
        GAP,
        *(indent(Text(line), 1) for line in lines),
    )
