"""Drift checks compare the input with a reference (design section 3.1, item 5)."""

import json
import re
import sys
from typing import Any

import numpy as np
import polars as pl
import pytest
from tests.conftest import CHECKS, MakeProject, Project
from typer.testing import CliRunner

from pipefault import cli
from pipefault.assertions.builtins import NotNull
from pipefault.config import load_config
from pipefault.detectors.ks import KS
from pipefault.errors import ConfigError
from pipefault.models import DriftCheckResult, Status, SuiteReport, SuiteStatus
from pipefault.reporting import render_console, render_json, render_markdown
from pipefault.runner import run_suite
from pipefault.testing import PipefaultWarning, check_suite

KS_CHECK = "    - {type: ks, columns: [amount]}\n"
BLOCKING = "    - {type: ks, columns: [amount], blocking: true}\n"
KEEP = "  - {type: shuffle_rows}"


def orders(seed: int, rows: int = 400, mean: float = 100.0) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    return pl.DataFrame(
        {
            "customer_id": [f"c{i % 10}" for i in range(rows)],
            "amount": rng.normal(mean, 10, rows),
            "status": rng.choice(["paid", "open", "SECRET-7"], rows, p=[0.6, 0.3, 0.1]),
        }
    )


REFERENCE, SAME, MOVED = orders(1), orders(2), orders(3, mean=120)


def drift_project(
    make_project: MakeProject,
    transform: str = "return df",
    *,
    checks: str = KS_CHECK,
    reference: pl.DataFrame = REFERENCE,
    frame: pl.DataFrame = SAME,
    scenarios: str = KEEP,
    assertions: str = CHECKS,
) -> Project:
    project = make_project(transform, frame=frame, scenarios=scenarios, assertions=assertions)
    reference.write_parquet(project.root / "reference.parquet")
    with project.config.open("a") as config:
        config.write(f"\ndrift:\n  reference: reference.parquet\n  checks:\n{checks}")
    return project


def run(project: Project) -> SuiteReport:
    return run_suite(load_config(project.config))


def only(report: SuiteReport) -> DriftCheckResult:
    assert report.drift is not None
    (result,) = report.drift.checks
    return result


def test_no_drift_passes_and_reports_every_number(make_project: MakeProject) -> None:
    report = run(drift_project(make_project))

    result = only(report)
    assert (report.status, result.status, result.outcome) == ("passed", "passed", "no_drift")
    assert (result.name, result.type, result.column) == ("ks(amount)", "ks", "amount")
    assert result.settings == {"threshold": 0.1, "alpha": 0.01}
    assert (result.reference_rows, result.current_rows) == (400, 400)
    assert result.effect is not None
    assert result.p_value is not None
    assert report.drift is not None
    assert (report.drift.reference.path, report.drift.reference.rows) == ("reference.parquet", 400)
    assert "scipy" in report.versions


@pytest.mark.parametrize(
    ("check", "status", "code"), [(BLOCKING, "failed", 1), (KS_CHECK, "warning", 0)]
)
def test_drift_blocks_only_when_asked(
    make_project: MakeProject, check: str, status: str, code: int
) -> None:
    report = run(drift_project(make_project, checks=check, frame=MOVED))

    assert (only(report).status, report.status, report.exit_code) == (status, status, code)
    assert [scenario.status for scenario in report.scenarios] == ["passed"]
    first_line = render_console(report).splitlines()[0]
    drift = (
        f" {status.upper()}  Drift checks on the clean input: 1 {status}. 1 of 1 scenario passed."
    )
    assert first_line.startswith(drift)


def test_an_invalid_baseline_wins_over_drift(make_project: MakeProject) -> None:
    report = run(drift_project(make_project, "raise ValueError", checks=BLOCKING, frame=MOVED))

    assert (report.exit_code, only(report).status) == (3, Status.FAILED)


def test_a_drift_pass_does_not_hide_that_no_scenario_was_checked(
    make_project: MakeProject,
) -> None:
    report = run(drift_project(make_project, "return df.head(0)"))

    assert (only(report).status, report.status) == (Status.PASSED, SuiteStatus.SKIPPED)


def test_too_few_rows_is_not_a_pass(make_project: MakeProject) -> None:
    report = run(
        drift_project(make_project, checks=BLOCKING, reference=REFERENCE.head(6), frame=SAME)
    )

    result = only(report)
    assert (result.status, result.outcome) == (Status.SKIPPED, "not_enough_data")
    assert "skipped (not enough data)" in render_markdown(report)
    assert re.search(r"skipped +ks\(amount\) +not enough data: ", render_console(report))


def test_comparing_the_input_with_itself_checks_nothing(make_project: MakeProject) -> None:
    shift = "  - {type: numeric_shift, column: amount, shift_std: 2}\n" + KEEP
    report = run(drift_project(make_project, reference=SAME, scenarios=shift))

    result = only(report)
    assert (result.status, result.outcome) == (Status.SKIPPED, "not_compared")
    assert "same data" in result.message
    assert [scenario.drift[0].noticed for scenario in report.scenarios] == [True, False]


FAULTS = """  - {type: numeric_shift, column: amount, shift_std: 2}
  - {type: shuffle_rows}
  - {type: drop_column, column: amount}
  - {type: rename_column, column: amount, to: total}
  - {type: cast_column, column: amount, to: String}"""


def test_the_report_says_which_faults_a_detector_noticed(make_project: MakeProject) -> None:
    report = run(drift_project(make_project, scenarios=FAULTS))

    noticed = {scenario.id: scenario.drift[0].noticed for scenario in report.scenarios}
    assert noticed == {
        "numeric_shift": True,
        "shuffle_rows": False,
        "drop_column": None,
        "rename_column": None,
        "cast_column": None,
    }
    assert {scenario.status for scenario in report.scenarios} == {Status.PASSED}
    assert (report.status, report.exit_code) == (SuiteStatus.PASSED, 0)
    assert report.scenarios[2].drift[0].message == "column 'amount' is not in the input"


def test_nothing_is_noticed_if_the_clean_input_already_drifts(make_project: MakeProject) -> None:
    report = run(drift_project(make_project, scenarios=FAULTS, frame=MOVED))

    assert {scenario.drift[0].noticed for scenario in report.scenarios} == {None}


def test_a_crash_in_a_detector_is_an_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> None:
        raise ZeroDivisionError("SECRET-7")

    monkeypatch.setattr(KS, "_compare", crash)
    report = run(drift_project(make_project))

    assert (only(report).status, report.exit_code) == (Status.ERROR, 4)
    assert "ZeroDivisionError" in only(report).message
    assert report.scenarios[0].status is Status.PASSED
    assert report.scenarios[0].drift[0].noticed is None
    assert "SECRET-7" not in render_json(report)


def test_a_reference_that_changes_during_the_run_is_an_error(make_project: MakeProject) -> None:
    path = "__import__('pathlib').Path(__file__).with_name('reference.parquet')"
    report = run(drift_project(make_project, f"pl.DataFrame().write_parquet({path})\nreturn df"))

    assert report.exit_code == 4
    assert report.error is not None
    assert "reference file changed" in report.error


@pytest.mark.parametrize(
    ("change", "where", "why"),
    [
        ({"reference": REFERENCE.drop("amount")}, "drift.checks[0].columns", "not in the ref"),
        ({"frame": SAME.drop("amount")}, "drift.checks[0].columns", "not in the input"),
        (
            {"reference": REFERENCE.cast({"amount": pl.String})},
            "drift.checks[0].columns",
            "'amount' is String",
        ),
    ],
)
def test_a_check_that_cannot_run_is_a_config_error(
    make_project: MakeProject, change: dict[str, Any], where: str, why: str
) -> None:
    project = drift_project(make_project, "raise SystemExit", **change)

    with pytest.raises(ConfigError, match=why) as caught:
        run(project)

    assert caught.value.path == where


def test_a_missing_reference_is_a_config_error(make_project: MakeProject) -> None:
    project = drift_project(make_project)
    (project.root / "reference.parquet").unlink()

    with pytest.raises(ConfigError, match="does not exist") as caught:
        run(project)

    assert caught.value.path == "drift.reference"


ALL = """    - {type: ks, columns: [amount]}
    - {type: robust_zscore, columns: [amount]}
    - {type: psi, columns: [amount, status]}
    - {type: jensen_shannon, columns: [status, amount]}
"""


def test_reports_are_reproducible_and_hold_no_data(make_project: MakeProject) -> None:
    project = drift_project(make_project, checks=ALL, scenarios=FAULTS)
    first, second = run(project), run(project)

    documents = [json.loads(render_json(report)) for report in (first, second)]
    for document in documents:
        del document["run"]
    assert documents[0] == documents[1]
    assert [check["name"] for check in documents[0]["drift"]["checks"]] == [
        "ks(amount)",
        "robust_zscore(amount)",
        "psi(amount)",
        "psi(status)",
        "jensen_shannon(status)",
        "jensen_shannon(amount)",
    ]
    for text in (render_json(first), render_markdown(first), render_console(first)):
        assert "SECRET-7" not in text


def test_the_command_reports_drift(make_project: MakeProject) -> None:
    project = drift_project(make_project, checks=BLOCKING, frame=MOVED)

    result = CliRunner().invoke(cli.app, ["run", "--config", str(project.config)])

    assert result.exit_code == 1
    assert "Drift checks on the clean input: 1 failed." in result.output


def test_the_pytest_helper_treats_drift_like_the_command(make_project: MakeProject) -> None:
    with pytest.raises(pytest.fail.Exception, match="Drift checks on the clean input: 1 failed"):
        check_suite(drift_project(make_project, checks=BLOCKING, frame=MOVED).config)
    with pytest.warns(PipefaultWarning, match="above"):
        check_suite(drift_project(make_project, frame=MOVED).config)
    with pytest.warns(PipefaultWarning, match="not enough data"):
        check_suite(drift_project(make_project, reference=REFERENCE.head(6)).config)


def test_a_suite_without_drift_checks_has_no_drift_section(make_project: MakeProject) -> None:
    report = run(make_project(scenarios=KEEP))

    assert report.drift is None
    assert "scipy" not in report.versions
    assert "drift" not in (render_console(report) + render_markdown(report)).lower()


def test_reports_show_the_numbers_and_what_was_noticed(make_project: MakeProject) -> None:
    report = run(drift_project(make_project, scenarios=FAULTS))

    console, markdown = render_console(report), render_markdown(report)

    message = only(report).message
    assert message.startswith("D 0.")
    assert "400 and 400 rows" in message
    assert f" passed   ks(amount)  {message}\n" in console
    assert f"- passed: ks(amount): {message}" in markdown
    lines = console.splitlines()
    for scenario, words in (
        ("numeric_shift", "noticed by"),
        ("shuffle_rows", "not noticed by"),
        ("drop_column", "no answer from"),
    ):
        start = next(i for i, line in enumerate(lines) if f"  {scenario} " in line)
        seen = next(line for line in lines[start:] if "Drift checks: " in line)
        assert seen == f"            Drift checks: {words} ks(amount)"
    assert "| numeric_shift | ks(amount) |  |  |" in markdown
    assert "| shuffle_rows |  | ks(amount) |  |" in markdown
    assert "| drop_column |  |  | ks(amount) |" in markdown


def test_column_names_are_escaped(make_project: MakeProject) -> None:
    name = "a|b <img> @octocat"
    report = run(
        drift_project(
            make_project,
            checks=f"    - {{type: ks, columns: ['{name}']}}\n",
            reference=REFERENCE.rename({"amount": name}),
            frame=SAME.rename({"amount": name}),
        )
    )

    markdown = render_markdown(report)

    assert "<img>" not in markdown
    assert "@octocat" not in markdown
    assert "a|b" not in markdown


def test_a_test_that_checked_nothing_is_skipped_even_if_the_input_drifted(
    make_project: MakeProject,
) -> None:
    project = drift_project(make_project, "return df.head(0)", frame=MOVED)

    with (
        pytest.warns(PipefaultWarning, match="above"),
        pytest.raises(pytest.skip.Exception, match="nothing was checked"),
    ):
        check_suite(project.config)


def test_a_crash_on_a_faulted_input_is_shown(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    compare = KS._compare

    def crash(self: KS, reference: pl.DataFrame, current: pl.DataFrame, column: str) -> Any:
        if current.height < 400:
            raise ZeroDivisionError
        return compare(self, reference, current, column)

    monkeypatch.setattr(KS, "_compare", crash)
    project = drift_project(
        make_project, scenarios="  - {type: truncated_batch, keep_fraction: 0.5}"
    )
    report = run(project)

    assert (report.status, report.scenarios[0].drift[0].noticed) == (SuiteStatus.PASSED, None)
    assert "no answer from ks(amount) (could not run)" in render_console(report)
    assert "| ks(amount) (could not run) |" in render_markdown(report)
    with pytest.warns(PipefaultWarning, match="could not run"):
        check_suite(project.config)


def test_ids_that_a_fault_empties_are_noticed(make_project: MakeProject) -> None:
    """Clean ids have no values in common, so only the fault gives an answer."""
    ids = [f"id-{i}" for i in range(400)]
    report = run(
        drift_project(
            make_project,
            checks="    - {type: psi, columns: [id]}\n",
            reference=REFERENCE.with_columns(id=pl.Series(ids)),
            frame=SAME.with_columns(id=pl.Series(ids[::-1])),
            scenarios="  - {type: null_spike, columns: [id], fraction: 0.5}\n" + KEEP,
        )
    )

    assert only(report).outcome == "not_compared"
    assert [scenario.drift[0].noticed for scenario in report.scenarios] == [True, None]


def test_nothing_is_noticed_if_the_clean_input_has_too_little_data(
    make_project: MakeProject,
) -> None:
    report = run(drift_project(make_project, reference=REFERENCE.head(6), scenarios=FAULTS))

    assert only(report).outcome == "not_enough_data"
    assert {scenario.drift[0].noticed for scenario in report.scenarios} == {None}


def test_the_same_data_with_its_columns_reordered_checks_nothing(
    make_project: MakeProject,
) -> None:
    report = run(drift_project(make_project, reference=SAME.select(SAME.columns[::-1])))

    assert "same data" in only(report).message
    with pytest.warns(PipefaultWarning, match="same data"):
        check_suite(drift_project(make_project, reference=SAME).config)


def test_a_harness_error_wins_over_drift(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluate = NotNull.evaluate

    def crash_under_a_fault(self: NotNull, output: pl.DataFrame, baseline: pl.DataFrame) -> Any:
        if not output.equals(MOVED):
            raise ZeroDivisionError
        return evaluate(self, output, baseline)

    monkeypatch.setattr(NotNull, "evaluate", crash_under_a_fault)
    report = run(
        drift_project(
            make_project,
            checks=BLOCKING,
            frame=MOVED,
            assertions="\n  - {type: not_null, columns: [amount]}",
        )
    )

    assert (report.baseline.status, only(report).status) == (Status.PASSED, Status.FAILED)
    assert report.scenarios[0].status is Status.ERROR
    assert report.exit_code == 4


def test_a_baseline_warning_is_kept_when_drift_passes(make_project: MakeProject) -> None:
    warning = CHECKS + "\n  - {type: row_count, min: 1000, blocking: false}"
    report = run(drift_project(make_project, assertions=warning))

    assert (only(report).status, report.status) == (Status.PASSED, SuiteStatus.WARNING)


def test_names_and_paths_are_safe_to_show(make_project: MakeProject) -> None:
    name = "a\\x1b[31m\\nb"
    column = "a\x1b[31m\nb"
    project = drift_project(
        make_project,
        checks=f'    - {{type: ks, columns: ["{name}"]}}\n',
        reference=REFERENCE.rename({"amount": column}),
        frame=SAME.rename({"amount": column}),
    )
    tag = "" if sys.platform == "win32" else "<b>"  # Windows forbids these in file names
    outside = project.root.parent / f"{project.root.name}{tag}.parquet"
    (project.root / "reference.parquet").rename(outside)
    text = project.config.read_text()
    project.config.write_text(text.replace("reference.parquet", outside.as_posix()))

    report = run(project)

    assert report.drift is not None
    assert report.drift.reference.path == outside.name
    assert "\x1b" not in render_console(report) + render_markdown(report)
    assert "[31m\nb" not in render_console(report)
    assert "<b>" not in render_markdown(report)
