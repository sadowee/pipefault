"""The Markdown report, written to be read as a pull request summary."""

import re

from pipefault.models import Status, SuiteReport, SuiteStatus
from pipefault.reporting.console import (
    baseline_result,
    drift_word,
    headline,
    noticed_by,
    one_line,
    problems,
    reason_sentence,
    render_failure,
    result_word,
    run_facts,
    status_word,
)

_SPECIAL = str.maketrans(
    # GitHub turns even an escaped @name into a mention, unless something invisible splits it.
    # An escaped $ still starts maths, unless it has an element of its own.
    {"&": "&amp;", "<": "&lt;", ">": "&gt;", "@": "@&#8203;", "$": "<span>$</span>"}
    | {char: f"\\{char}" for char in "\\`*[]|~#"}
)
# An underscore inside a word is literal in GitHub Markdown; only the others need escaping.
_EDGE_UNDERSCORE = re.compile(r"(?<![^\W_])_|_(?![^\W_])")
# Where a web address or an emoji such as :tada: can be split to keep it plain text.
_LINK_OR_EMOJI = re.compile(r":(?=//|(?!\d\d:)[\w+-]+:)|(?<=www)(?=\.)")


def _escape(text: str) -> str:
    """Make user text safe in headings, table cells and list items."""
    escaped = _EDGE_UNDERSCORE.sub(r"\\_", one_line(text).translate(_SPECIAL))
    return _LINK_OR_EMOJI.sub(r"\g<0>&#8203;", escaped)


def _bullets(lines: list[str]) -> list[str]:
    return ["", *(f"- {line}" for line in lines)] if lines else []


def render_markdown(report: SuiteReport) -> str:
    lines = [f"## {headline(report)}", "", reason_sentence(report, _escape)]
    if report.not_run:
        lines += ["", f"Did not run: {', '.join(map(_escape, report.not_run))}"]

    if report.scenarios:
        lines += ["", "| Scenario | Fault injected | Result | Reason |", "|---|---|---|---|"]
        for scenario in report.scenarios:
            fault = scenario.type
            if scenario.summary:
                fault += f": {scenario.summary}"
            cells = (
                _escape(scenario.id),
                _escape(fault),
                result_word(scenario),
                _escape(scenario.reason),
            )
            lines.append(f"| {' | '.join(cells)} |")

    for scenario in report.scenarios:
        if scenario.status is Status.PASSED:
            continue
        lines += ["", f"### {_escape(scenario.id)}: {status_word(scenario.status)}"]
        lines += ["", _escape(scenario.reason)]
        lines += _bullets(problems(scenario.assertions, scenario.pipeline_failure, _escape))

    if report.drift:
        path = _escape(report.drift.reference.path)
        lines += ["", "## Drift from the reference", "", f"Clean input against {path}:"]
        lines += _bullets(
            [
                f"{drift_word(check)}: {_escape(check.name)}: {_escape(check.message)}"
                for check in report.drift.checks
            ]
        )
        if report.scenarios:
            lines += ["", "| Fault | Noticed by | Not noticed by | No answer from |"]
            lines.append("|---|---|---|---|")
        for scenario in report.scenarios:
            seen = (noticed_by(scenario, noticed, _escape) for noticed in (True, False, None))
            lines.append(f"| {' | '.join((_escape(scenario.id), *seen))} |")

    baseline = report.baseline
    lines += ["", "## Baseline (clean input)", ""]
    if report.status is SuiteStatus.BASELINE_INVALID:
        lines += ["**The baseline was invalid.**", ""]
    lines.append(f"Result: {baseline_result(report)}")
    if baseline.problem:
        lines += ["", f"Problem: {_escape(baseline.problem)}"]
    lines += _bullets(problems(baseline.assertions, baseline.pipeline_failure, _escape))

    lines += ["", " · ".join(run_facts(report, _escape))]
    return "\n".join(lines) + "\n"


def render_failure_markdown(error: BaseException, *, include_error_messages: bool) -> str:
    """The summary of a run that has no report."""
    text = render_failure(error, include_error_messages=include_error_messages)
    return "\n\n".join(["## pipefault: error", *map(_escape, text.splitlines())]) + "\n"
