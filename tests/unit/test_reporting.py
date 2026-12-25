import json
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from pipefault.config import load_config
from pipefault.errors import ConfigError
from pipefault.models import (
    AssertionResult,
    BaselineResult,
    InputInfo,
    PipelineFailure,
    RunInfo,
    ScenarioResult,
    Status,
    SuiteReport,
    SuiteStatus,
)
from pipefault.reporting import (
    render_console,
    render_failure,
    render_failure_markdown,
    render_json,
    render_markdown,
    write_reports,
)
from pipefault.reporting.console import plain, report_view

NASTY = "a|b\nc`d<img src=x>"


def check(status: Status = Status.PASSED, **over: Any) -> AssertionResult:
    values: dict[str, Any] = {
        "name": "unique(customer_id)",
        "type": "unique",
        "status": status,
        "blocking": True,
        "message": "3 duplicate keys",
    }
    return AssertionResult(**(values | over))


def scenario(
    scenario_id: str = "duplicate_rows", status: Status = Status.PASSED, **over: Any
) -> ScenarioResult:
    values: dict[str, Any] = {
        "id": scenario_id,
        "type": "duplicate_rows",
        "status": status,
        "expect": "contract",
        "reason": "all checks passed",
        "settings": {"fraction": 0.05},
        "rows_before": 500,
        "summary": "appended 25 duplicate rows",
        "assertions": [check()],
    }
    return ScenarioResult(**(values | over))


def report(status: SuiteStatus = SuiteStatus.PASSED, **over: Any) -> SuiteReport:
    values: dict[str, Any] = {
        "run": RunInfo(id="run-1", started_at="2026-12-24T10:00:00Z", duration_seconds=1.5),
        "status": status,
        "seed": 42,
        "callable": "pipelines.orders:transform",
        "engine": "polars",
        "input": InputInfo(
            path="data/orders.parquet", sha256="0123456789abcdef" * 4, rows=500, columns=4
        ),
        "versions": {"pipefault": "0.1.0", "polars": "1.30.0"},
        "baseline": BaselineResult(status=Status.PASSED, rows_in=500, rows_out=100),
        "scenarios": [scenario()],
    }
    return SuiteReport(**(values | over))


def failed_report() -> SuiteReport:
    return report(
        SuiteStatus.FAILED,
        scenarios=[
            scenario(
                status=Status.FAILED,
                reason="1 check failed",
                assertions=[
                    check(),
                    check(
                        Status.FAILED,
                        name="matches_baseline(customer_id)",
                        message="12 rows differ in column total",
                    ),
                ],
            ),
            scenario(
                "nulls",
                Status.SKIPPED,
                reason="every check was skipped",
                assertions=[check(Status.SKIPPED, message="no rows to check")],
            ),
            scenario(
                "crash",
                Status.FAILED,
                reason="the pipeline raised",
                assertions=[],
                pipeline_failure=PipelineFailure(
                    exception_type="KeyError", location="orders.py:12"
                ),
            ),
            scenario("shuffle"),
        ],
    )


def invalid_report() -> SuiteReport:
    return report(
        SuiteStatus.BASELINE_INVALID,
        scenarios=[],
        not_run=["duplicate_rows", "nulls"],
        baseline=BaselineResult(
            status=Status.FAILED,
            rows_in=500,
            rows_out=100,
            assertions=[check(Status.FAILED)],
            problem="two clean runs differ",
        ),
    )


def table_rows(markdown: str) -> list[str]:
    return [line for line in markdown.splitlines() if line.startswith("|")]


def cells(row: str) -> int:
    return len(re.findall(r"(?<!\\)\|", row)) - 1


def test_json_is_indented_ends_with_newline_and_has_schema_version() -> None:
    text = render_json(report())
    assert text.endswith("}\n")
    assert '\n  "' in text
    assert json.loads(text)["schema_version"] == 1


def test_json_outside_run_is_identical_and_ignores_dict_insertion_order() -> None:
    first = report(versions={"a": "1", "b": "2"})
    second = report(
        versions={"b": "2", "a": "1"},
        run=RunInfo(id="run-2", started_at="2027-01-01T00:00:00Z", duration_seconds=9.0),
    )
    one, two = (json.loads(render_json(r)) for r in (first, second))
    assert one.pop("run") != two.pop("run")
    assert json.dumps(one) == json.dumps(two)


def test_markdown_leads_with_verdict_then_reason_then_table() -> None:
    lines = [line for line in render_markdown(failed_report()).splitlines() if line]
    assert lines[0].startswith("## ")
    assert "failed" in lines[0].lower()
    assert lines[1] == "Of 4 scenarios: 2 failed, 1 passed, 1 skipped (nothing was checked)."
    assert lines[2] == "| Scenario | Fault injected | Result | Reason |"


def test_markdown_details_only_scenarios_that_did_not_pass() -> None:
    text = render_markdown(failed_report())
    assert "### duplicate_rows: failed" in text
    assert "matches_baseline(customer_id): 12 rows differ in column total" in text
    assert "### nulls: skipped (nothing was checked)" in text
    assert "no rows to check" in text
    assert "### crash: failed" in text
    assert "Pipeline failure: KeyError at orders.py:12" in text
    assert "### shuffle" not in text
    assert "3 duplicate keys" not in text


def test_markdown_ends_with_baseline_and_run_facts() -> None:
    text = render_markdown(report())
    assert "Result: passed. 500 rows in, 100 rows out." in text
    last = text.rstrip().splitlines()[-1]
    for fact in ("seed 42", "data/orders.parquet", "500 rows", "0123456789ab", "polars 1.30.0"):
        assert fact in last
    assert "0123456789abc" not in last


@pytest.mark.parametrize("render", [render_markdown, render_console])
def test_invalid_baseline_is_stated_and_not_run_scenarios_listed(render: Any) -> None:
    text = render(invalid_report())
    assert "baseline" in text.lower()
    assert re.search(r"Did not run: duplicate.{0,2}rows, nulls", text)
    assert "two clean runs differ" in text
    assert "3 duplicate keys" in text


@pytest.mark.parametrize("render", [render_markdown, render_console])
def test_harness_error_says_the_run_proves_nothing(render: Any) -> None:
    text = render(report(SuiteStatus.ERROR, error="input file changed during the run"))
    assert "harness failed" in text.lower()
    assert "proves nothing" in text
    assert "input file changed during the run" in text
    assert "passed" not in text.splitlines()[0].lower()


@pytest.mark.parametrize("render", [render_markdown, render_console])
def test_skips_never_read_as_a_pass(render: Any) -> None:
    skipped = report(
        SuiteStatus.SKIPPED,
        scenarios=[scenario(status=Status.SKIPPED, assertions=[check(Status.SKIPPED)])],
    )
    text = render(skipped)
    assert "nothing was checked" in text.splitlines()[0]
    partly = report(scenarios=[scenario(assertions=[check(), check(Status.SKIPPED)])])
    assert "nothing was checked" in render(partly)


def test_warning_is_worded() -> None:
    warned = report(
        SuiteStatus.WARNING,
        scenarios=[
            scenario(status=Status.WARNING, assertions=[check(Status.WARNING, blocking=False)])
        ],
    )
    text = render_markdown(warned)
    assert "warning" in text.splitlines()[0].lower()
    assert "- warning: unique(customer_id): 3 duplicate keys" in text


def nasty_report() -> SuiteReport:
    bad = check(Status.FAILED, name=f"not_null({NASTY})", message=f"nulls in {NASTY}")
    return report(
        SuiteStatus.FAILED,
        scenarios=[
            scenario(
                NASTY,
                Status.FAILED,
                reason=NASTY,
                summary=NASTY,
                assertions=[bad],
                pipeline_failure=PipelineFailure(
                    exception_type=NASTY, location=NASTY, message=NASTY
                ),
            )
        ],
        input=InputInfo(path=NASTY, sha256="0" * 64, rows=1, columns=1),
        error=NASTY,
    )


def test_markdown_escapes_user_text() -> None:
    text = render_markdown(nasty_report())
    rows = table_rows(text)
    assert len(rows) == 3
    assert [cells(row) for row in rows] == [4, 4, 4]
    assert "<img" not in text
    assert "&lt;img src=x&gt;" in text
    assert not re.search(r"(?<!\\)`", text)
    assert not any(line.startswith(("c\\`d", "c`d")) for line in text.splitlines())


def test_markdown_does_not_mention_people() -> None:
    """GitHub still links ``\\@name`` and ``&#64;name``. A zero-width space stops it."""
    at = "@octocat"
    bad = check(Status.FAILED, name=f"not_null({at})", message=at)
    failure = PipelineFailure(exception_type=at, location=at, message=at)
    text = render_markdown(
        report(
            SuiteStatus.FAILED,
            scenarios=[
                scenario(
                    at,
                    Status.FAILED,
                    reason=at,
                    summary=at,
                    assertions=[bad],
                    pipeline_failure=failure,
                )
            ],
            baseline=BaselineResult(status=Status.PASSED, rows_in=1, rows_out=1, problem=at),
            input=InputInfo(path=at, sha256="0" * 64, rows=1, columns=1),
            not_run=[at],
        )
    )

    assert text.count("@") == text.count("@&#8203;octocat") >= 12


def test_markdown_does_not_let_a_name_draw_a_link_an_emoji_or_maths() -> None:
    """A column name can come from the data. GitHub's own renderer decided what to split."""
    name = "https://evil.example www.evil.example :white_check_mark: $x$"
    text = render_markdown(report(SuiteStatus.ERROR, error=name))
    assert "https:&#8203;//evil.example www&#8203;.evil.example :&#8203;white_check_mark: " in text
    assert "<span>$</span>x<span>$</span>" in text
    assert "12:30:45" in render_markdown(report(SuiteStatus.ERROR, error="at 12:30:45"))


@pytest.mark.parametrize("render", [render_failure, render_failure_markdown])
@pytest.mark.parametrize(
    "error",
    [
        ConfigError("column 'x\x1b[2J\n::error::forged' holds Time values", "pipeline.input"),
        RuntimeError("x\x1b[2J\n::error::forged"),
    ],
)
def test_an_error_cannot_start_a_line_or_send_terminal_codes(render: Any, error: Exception) -> None:
    """GitHub obeys a log line that starts with ``::``."""
    error.__cause__ = ValueError("y\x1b[2J\n::error::forged")
    text = render(error, include_error_messages=True)
    assert "\x1b" not in text
    assert "forged" in text
    assert not any(line.lstrip().startswith("::") for line in text.splitlines())


def test_each_config_mistake_has_a_line_of_its_own(tmp_path: Path) -> None:
    path = tmp_path / "pipefault.yaml"
    path.write_text('version: 2\n"x\\n::error::forged": 1\n')
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    lines = render_failure(caught.value, include_error_messages=False).splitlines()
    assert any(line.startswith("version: ") for line in lines)
    assert any(line.startswith("x ::error::forged: ") for line in lines)


FAILED = """\
 FAILED  2 of 4 scenarios failed, 1 check skipped
 pipelines.orders:transform on data/orders.parquet

 passed   clean input     500 rows in, 100 rows out

 failed   duplicate_rows  appended 25 duplicate rows
            failed   matches_baseline(customer_id): 12 rows differ in column total
            passed   1 other check

 skipped  nulls           appended 25 duplicate rows
            skipped  unique(customer_id): nothing was checked: no rows to check

 failed   crash           appended 25 duplicate rows
            the pipeline raised
            KeyError at orders.py:12

 passed   shuffle         appended 25 duplicate rows, 1 check passed

 2 failed, 1 passed, 1 skipped
 seed 42, input data/orders.parquet, 500 rows, sha256 0123456789ab, engine polars, \
pipefault 0.1.0, polars 1.30.0
"""


def test_the_console_puts_the_verdict_first_and_each_problem_under_its_fault() -> None:
    assert render_console(failed_report()) == FAILED


def test_marks_go_before_the_words() -> None:
    lines = plain(report_view(failed_report(), marks=True)).splitlines()
    assert " ✓ passed   clean input     500 rows in, 100 rows out" in lines
    assert " ✗ failed   duplicate_rows  appended 25 duplicate rows" in lines
    assert " - skipped  nulls           appended 25 duplicate rows" in lines


@pytest.mark.parametrize(
    ("result", "first_line"),
    [
        (report(), " PASSED  1 of 1 scenario passed"),
        (
            report(scenarios=[scenario(assertions=[check(), check(Status.SKIPPED)])]),
            " PASSED  1 of 1 scenario passed, 1 check skipped",
        ),
        (
            report(SuiteStatus.WARNING, scenarios=[scenario(), scenario("b", Status.WARNING)]),
            " WARNING  1 of 2 scenarios gave a warning. Only non-blocking checks failed.",
        ),
        (
            report(SuiteStatus.SKIPPED, scenarios=[scenario(status=Status.SKIPPED)]),
            " SKIPPED  1 of 1 scenario skipped: nothing was checked",
        ),
        (
            report(SuiteStatus.SKIPPED, scenarios=[]),
            " SKIPPED  No scenarios ran, so nothing was checked.",
        ),
        (
            invalid_report(),
            " BASELINE INVALID  The clean input already fails, so no faults were tested."
            " Fix this first.",
        ),
        (
            report(SuiteStatus.ERROR, error="it broke"),
            " ERROR  The harness failed, so this run proves nothing: it broke",
        ),
        (
            report(SuiteStatus.PASSED, error="it broke"),
            " ERROR  The harness failed, so this run proves nothing: it broke",
        ),
    ],
)
def test_the_first_line_says_how_it_went(result: SuiteReport, first_line: str) -> None:
    assert render_console(result).splitlines()[0] == first_line


def test_a_harness_error_does_not_end_with_a_count_of_passes() -> None:
    assert "\n 1 passed\n" in render_console(report())
    assert "\n 1 passed\n" not in render_console(report(SuiteStatus.ERROR, error="it broke"))


def test_a_clean_input_without_checks_says_nothing_was_checked() -> None:
    unchecked = BaselineResult(status=Status.SKIPPED, rows_in=5, rows_out=5)
    text = render_console(report(baseline=unchecked))
    assert "clean input     5 rows in, 5 rows out, nothing was checked\n" in text


def test_a_pipeline_error_message_stays_on_its_line() -> None:
    failure = PipelineFailure(exception_type="E", location=None, message="a\x1b[31m\n::error::b")
    text = render_console(report(scenarios=[scenario(assertions=[], pipeline_failure=failure)]))
    assert "\n            E: a [31m ::error::b\n" in text


@pytest.mark.parametrize("setting", ["FORCE_COLOR", "TTY_COMPATIBLE"])
def test_plain_text_is_not_wrapped_whatever_the_environment(
    monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    expected = render_console(failed_report())
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv(setting, "1")
    assert render_console(failed_report()) == expected


def test_a_pass_whose_output_changed_still_says_so() -> None:
    changed = scenario(reason="1 check: 1 passed; the output differs from the clean run: 1 row")
    text = render_console(report(scenarios=[changed]))
    assert "\n            the output differs from the clean run: 1 row\n" in text


def in_a_terminal(result: SuiteReport, width: int) -> str:
    screen = Console(force_terminal=True, color_system="standard", no_color=False, width=width)
    with screen.capture() as shown:
        screen.print(report_view(result, marks=True))
    return shown.get()


def test_results_are_coloured_in_a_terminal() -> None:
    shown = in_a_terminal(failed_report(), 100)
    assert "\x1b[32m✓ passed" in shown
    assert "\x1b[31m✗ failed" in shown
    assert "\x1b[33m- skipped" in shown


def test_names_cannot_style_the_output() -> None:
    hostile = report(scenarios=[scenario("[red]x[/red]", summary="[link=http://a.b]:tada:")])
    assert "[red]x[/red]  [link=http://a.b]:tada:" in render_console(hostile)


def test_long_text_wraps_in_its_column_and_is_never_cut() -> None:
    name = "a_very_long_name_" * 5
    long = report(scenarios=[scenario(name, summary="many words " * 20)])

    lines = re.sub(r"\x1b\[[\d;]*m", "", in_a_terminal(long, 60)).splitlines()

    assert max(map(len, lines)) <= 60
    assert " ".join(lines).count("many") == 20
    assert name in render_console(long)
    assert all(line == line.rstrip() for line in render_console(long).splitlines())


def test_console_strips_control_characters_from_user_text() -> None:
    hostile = report(scenarios=[scenario("x\x1b[31m\nFAKE")])
    text = render_console(hostile)
    assert "\x1b" not in text
    assert not any(line.startswith("FAKE") for line in text.splitlines())


def test_write_reports_creates_run_directory(tmp_path: Path) -> None:
    result = report(scenarios=[scenario(summary="café")])
    directory = write_reports(result, tmp_path / "out")
    assert directory == tmp_path / "out" / "run-1"
    assert (directory / "report.json").read_text(encoding="utf-8") == render_json(result)
    assert (directory / "report.md").read_text(encoding="utf-8") == render_markdown(result)


def test_write_reports_never_overwrites(tmp_path: Path) -> None:
    (tmp_path / "run-1").mkdir()
    with pytest.raises(FileExistsError):
        write_reports(report(), tmp_path)
    assert list((tmp_path / "run-1").iterdir()) == []
