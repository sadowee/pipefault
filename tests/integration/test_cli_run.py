import json
from pathlib import Path

import polars as pl
import pytest
from tests.conftest import CHECKS, MakeProject, Project
from typer.testing import CliRunner, Result

from pipefault import cli

UNIQUE = "\n  - {type: unique, columns: [order_id]}\n"


def invoke(*arguments: str) -> Result:
    return CliRunner().invoke(cli.app, list(arguments))


def run(project: Project, *options: str) -> Result:
    return invoke("run", "--config", str(project.config), *options)


def reports(project: Project) -> list[Path]:
    return sorted((project.root / ".pipefault" / "runs").glob("*/report.*"))


def test_success_exits_0_and_writes_both_reports(make_project: MakeProject) -> None:
    project = make_project()
    before = project.data.read_bytes()

    result = run(project)

    assert result.exit_code == 0
    assert "pipefault: passed" in result.stdout
    assert [path.name for path in reports(project)] == ["report.json", "report.md"]
    assert json.loads(reports(project)[0].read_text())["status"] == "passed"
    assert reports(project)[1].parent.name in result.stdout
    assert project.data.read_bytes() == before


def test_a_blocking_failure_exits_1(make_project: MakeProject) -> None:
    project = make_project(assertions=UNIQUE)

    result = run(project)

    assert result.exit_code == 1
    assert "pipefault: failed" in result.stdout
    assert len(reports(project)) == 2


def test_a_config_mistake_exits_2_and_writes_nothing(make_project: MakeProject) -> None:
    project = make_project(scenarios="  - {type: duplicate_rows, fraction: 7}")

    result = run(project)

    assert result.exit_code == 2
    assert "scenarios[0].fraction" in result.stderr
    assert result.stdout == ""
    assert reports(project) == []


def test_a_missing_config_exits_2(tmp_path: Path) -> None:
    result = invoke("run", "--config", str(tmp_path / "nope.yaml"))

    assert result.exit_code == 2
    assert "does not exist" in result.stderr


@pytest.mark.parametrize(
    ("scenario", "config"),
    [
        ("{type: null_spike, columns: [nope], fraction: 0.1}", None),
        ("{type: shuffle_rows}", "nope.yaml"),
        ("[", None),
    ],
    ids=["column", "missing_config", "bad_yaml"],
)
def test_a_complete_message_does_not_offer_more(
    make_project: MakeProject, scenario: str, config: str | None
) -> None:
    project = make_project(scenarios=f"  - {scenario}")
    path = project.root / config if config else project.config

    result = invoke("run", "--config", str(path))

    assert result.exit_code == 2
    assert "--include-error-messages" not in result.stderr


def test_the_original_error_is_still_offered(make_project: MakeProject) -> None:
    project = make_project(scenarios="  - {type: cast_column, column: order_id, to: Categorical}")

    quiet, verbose = run(project), run(project, "--include-error-messages")

    assert quiet.exit_code == verbose.exit_code == 2
    assert "--include-error-messages" in quiet.stderr
    assert "Caused by" in verbose.stderr


def test_an_invalid_baseline_exits_3(make_project: MakeProject) -> None:
    result = run(make_project("raise ValueError('SECRET-7')"))

    assert result.exit_code == 3
    assert "baseline invalid" in result.stdout


def test_a_harness_error_exits_4(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("SECRET-7")

    monkeypatch.setattr(cli, "run_suite", crash)

    result = run(make_project())

    assert result.exit_code == 4
    assert "RuntimeError" in result.stderr
    assert "SECRET-7" not in result.output


def test_an_unwritable_report_directory_exits_4(make_project: MakeProject) -> None:
    """The checks passed, but claiming success without a report would mislead."""
    project = make_project()
    (project.root / ".pipefault").write_text("a file where the directory should go")

    assert run(project).exit_code == 4


def test_error_messages_appear_only_on_request(make_project: MakeProject) -> None:
    project = make_project("raise ValueError('SECRET-7')")

    assert "SECRET-7" not in run(project).output
    assert "SECRET-7" in run(project, "--include-error-messages").output


def test_config_defaults_to_the_current_directory(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(make_project().root)

    assert invoke("run").exit_code == 0


def test_a_panic_outside_the_pipeline_exits_4(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def panic(*_: object) -> None:
        raise pl.exceptions.PanicException("SECRET-7")

    monkeypatch.setattr(cli, "render_console", panic)

    result = run(make_project())

    assert result.exit_code == 4
    assert "SECRET-7" not in result.output


@pytest.mark.parametrize("where", ["import", "csv"])
def test_config_errors_quote_data_only_on_request(make_project: MakeProject, where: str) -> None:
    project = make_project()
    if where == "import":
        (project.root / f"{project.module}.py").write_text("int('SECRET-7')\n")
    else:
        project.data.with_name("bad.csv").write_text('a,b\n1,2\n1,2,"SECRET-7\n')
        project.config.write_text(project.config.read_text().replace("orders.parquet", "bad.csv"))

    quiet, verbose = run(project), run(project, "--include-error-messages")

    assert (quiet.exit_code, verbose.exit_code) == (2, 2)
    assert "SECRET-7" not in quiet.output
    assert "--include-error-messages" in quiet.stderr
    if where == "import":
        assert "SECRET-7" in verbose.stderr


def test_run_writes_the_github_summary_when_asked_to(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    project = make_project(assertions=UNIQUE)

    assert run(project).exit_code == 1

    assert summary.read_text() == reports(project)[1].read_text()


def test_a_run_that_could_not_finish_says_so_in_the_github_summary(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Otherwise a job with two suites could show only the one that passed."""
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    assert run(make_project()).exit_code == 0
    assert run(make_project(scenarios="  - {type: '@octocat'}")).exit_code == 2
    config_error = summary.read_text()

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("SECRET-7")

    monkeypatch.setattr(cli, "run_suite", crash)
    assert run(make_project()).exit_code == 4
    crashed = summary.read_text().removeprefix(config_error)

    assert "\n\n## pipefault: error\n\nConfiguration error\n\n" in config_error
    assert "scenarios\\[0\\]" in config_error
    assert "@octocat" not in config_error
    assert crashed.startswith("\n## pipefault: error\n\npipefault itself failed")
    assert "SECRET-7" not in crashed


def test_the_demo_does_not_write_a_github_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Its first pipeline fails on purpose, which would look like a real failure."""
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.chdir(tmp_path)

    assert invoke("demo").exit_code == 0

    assert not (tmp_path / "summary.md").exists()


@pytest.mark.parametrize(("assertions", "exit_code"), [(CHECKS, 0), (UNIQUE, 1)])
def test_an_unwritable_github_summary_does_not_change_the_verdict(
    make_project: MakeProject,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    assertions: str,
    exit_code: int,
) -> None:
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "no" / "summary.md"))

    result = run(make_project(assertions=assertions))

    assert result.exit_code == exit_code
    assert "could not write the GitHub summary" in result.stderr
    assert "pipefault: " in result.stdout


def test_an_ordinary_mistake_does_not_suggest_a_hidden_error(make_project: MakeProject) -> None:
    result = run(make_project(scenarios="  - {type: duplicate_rows, fraction: 7}"))

    assert "--include-error-messages" not in result.stderr
