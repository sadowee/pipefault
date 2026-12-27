import json
import os
import re
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path

import polars as pl
import pytest
import typer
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
    assert result.stdout.startswith(" PASSED  1 of 1 scenario passed")
    assert [path.name for path in reports(project)] == ["report.json", "report.md"]
    assert json.loads(reports(project)[0].read_text())["status"] == "passed"
    assert reports(project)[1].parent.name in result.stdout
    assert project.data.read_bytes() == before


def test_a_name_the_console_cannot_show_does_not_change_the_result(
    make_project: MakeProject,
) -> None:
    project = make_project(
        assertions='\n  - {type: unique, columns: ["z\\u0142"]}\n',
        frame=pl.DataFrame({"z\u0142": range(20)}),
    )

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pipefault", "run", "--config", str(project.config)],
        capture_output=True,
        check=False,
        env=os.environ | {"PYTHONIOENCODING": "cp1252"},  # usual for redirected Windows output
    )

    assert (result.returncode, result.stderr) == (1, b"")
    assert b"unique(z\\u0142)" in result.stdout
    assert b"\n failed   duplicate_rows  " in result.stdout.replace(b"\r", b"")


class Terminal(StringIO):
    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize("no_color", [False, True])
def test_colour_is_for_terminals_unless_turned_off(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, no_color: bool
) -> None:
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "60")
    monkeypatch.delenv("NO_COLOR", raising=False)
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    screen = Terminal()
    monkeypatch.setattr(sys, "stdout", screen)
    project = make_project()

    with pytest.raises(typer.Exit):
        cli.run(config=project.config)

    shown = screen.getvalue()
    assert "passed" in shown
    assert ("[32m" in shown) is not no_color
    *lines, saved = re.sub(r"\x1b\[[\d;]*m", "", shown).splitlines()
    assert max(map(len, lines)) <= 60
    assert Path(saved.removeprefix(" Report  ")).is_file()  # whole, so that it can be copied


def test_a_tiny_terminal_still_shows_the_reason(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "20")
    screen = Terminal()
    monkeypatch.setattr(sys, "stdout", screen)

    with pytest.raises(typer.Exit):
        cli.run(config=make_project(assertions=UNIQUE).config)

    assert "unique(order_id): " in screen.getvalue()


def test_errors_in_a_terminal_go_to_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    out, err = Terminal(), Terminal()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    with pytest.raises(typer.Exit):
        cli.run(config=Path("nope.yaml"))

    assert "CONFIG ERROR" in err.getvalue()
    assert out.getvalue() == ""


@pytest.mark.parametrize(
    ("options", "code"),
    [({}, 0), ({"assertions": UNIQUE}, 1), ({"scenarios": "  - {type: nope}"}, 2)],
)
def test_closed_output_does_not_change_the_exit_code(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, options: dict[str, str], code: int
) -> None:
    """Python has no stdout or stderr when a job starts with them closed."""
    project = make_project(**options)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    with pytest.raises(typer.Exit) as exit_:
        cli.run(config=project.config)

    assert exit_.value.exit_code == code


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has another error for this")
@pytest.mark.parametrize("first_run", [False, True])
def test_a_reader_that_leaves_early_does_not_change_the_result(
    make_project: MakeProject, first_run: bool
) -> None:
    project = make_project(assertions=UNIQUE)
    arguments = ["-c", project.config.name]
    if first_run:  # it says what it creates before anything is run
        project.config.unlink()
        (project.root / "total.py").write_text(
            "def total(df):\n    return df.group_by('customer_id').sum()\n"
        )
        arguments += ["total.py", project.data.relative_to(project.root).as_posix()]
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "pipefault", "run", *arguments],
        cwd=project.root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdout
        assert process.stderr
        process.stdout.close()  # as `pipefault run | head` can do
        errors = process.stderr.read()

    assert errors == b""
    assert process.returncode == 1
    assert len(reports(project)) == 2


def test_nothing_is_coloured_when_piped(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FORCE_COLOR", "1")  # some build servers set it for every tool

    assert "\x1b" not in run(make_project()).output


def test_a_blocking_failure_exits_1(make_project: MakeProject) -> None:
    project = make_project(assertions=UNIQUE)

    result = run(project)

    assert result.exit_code == 1
    assert result.stdout.startswith(" FAILED  1 of 1 scenario failed")
    assert len(reports(project)) == 2


def test_a_config_mistake_exits_2_and_writes_nothing(make_project: MakeProject) -> None:
    project = make_project(scenarios="  - {type: duplicate_rows, fraction: 7}")

    result = run(project)

    assert result.exit_code == 2
    assert result.stderr.startswith(" CONFIG ERROR  Nothing was run\n\n scenarios[0].fraction: ")
    assert result.stdout == ""
    assert reports(project) == []


def test_without_a_config_it_says_how_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = invoke("run")

    assert result.exit_code == 2
    assert "pipefault run pipelines/orders.py data/orders.csv" in result.stderr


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
    assert result.stdout.startswith(" BASELINE INVALID ")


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

    monkeypatch.setattr(cli, "report_view", panic)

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
    assert "clean input" in result.stdout


def test_an_ordinary_mistake_does_not_suggest_a_hidden_error(make_project: MakeProject) -> None:
    result = run(make_project(scenarios="  - {type: duplicate_rows, fraction: 7}"))

    assert "--include-error-messages" not in result.stderr


@pytest.mark.parametrize("setting", ["pipeline.input", "drift.reference"])
@pytest.mark.parametrize("problem", ["does not exist", "cannot read"])
@pytest.mark.parametrize("inside", [True, False])
def test_a_file_that_cannot_be_loaded_is_named_without_its_full_path(
    make_project: MakeProject,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    problem: str,
    inside: bool,
) -> None:
    project = make_project()
    folder = project.root / "data" if inside else tmp_path_factory.mktemp("elsewhere")
    folder.mkdir(exist_ok=True)
    file, shown = folder / "bad.parquet", "data/bad.parquet" if inside else "bad.parquet"
    if problem == "cannot read":
        file.write_bytes(b"not parquet")
    text = project.config.read_text()
    if setting == "pipeline.input":
        text = text.replace("input: orders.parquet", f"input: {file}")
    else:
        text += f"\ndrift:\n  reference: {file}\n  checks:\n    - {{type: ks, columns: [amount]}}\n"
    project.config.write_text(text)

    printed, summary = failure_texts(project.config, monkeypatch, tmp_path_factory)

    said = f"{shown} does not exist" if problem == "does not exist" else f"cannot read {shown} ("
    assert f"{setting}: {said}" in printed
    assert shown in summary
    assert_no_full_path(printed + summary)


@pytest.mark.parametrize("problem", ["does not exist", "cannot read", "must contain settings"])
@pytest.mark.parametrize("inside", [True, False])
def test_a_bad_config_is_named_without_its_full_path(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
    inside: bool,
) -> None:
    """The working directory stands in for the project, so a mistyped folder still shows."""
    here = tmp_path_factory.mktemp("here")
    config = here / "suites" / "bad.yaml"
    config.parent.mkdir()
    if problem == "cannot read":
        config.mkdir()
    elif problem == "must contain settings":
        config.write_text("just text")
    monkeypatch.chdir(here if inside else tmp_path_factory.mktemp("elsewhere"))

    printed, summary = failure_texts(config, monkeypatch, tmp_path_factory)

    shown = "suites/bad.yaml" if inside else "bad.yaml"
    assert problem in printed
    assert f" {shown}" in printed.replace("\n", " ")
    assert shown in summary
    assert_no_full_path(printed + summary)


@pytest.mark.parametrize(
    ("module", "shown"), [("helper_without_it", "helper_without_it.py"), ("numpy", "__init__.py")]
)
def test_a_failed_import_is_explained_without_a_full_path(
    make_project: MakeProject,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    shown: str,
) -> None:
    project = make_project()
    (project.root / "helper_without_it.py").write_text("")
    (project.root / f"{project.module}.py").write_text(f"from {module} import nope\n")

    printed, summary = failure_texts(project.config, monkeypatch, tmp_path_factory)

    assert f"cannot import name 'nope' from '{module}' ({shown})" in printed
    assert_no_full_path(printed + summary)


def failure_texts(
    config: Path, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> tuple[str, str]:
    """What a run that exits with 2 prints, and what it adds to the GitHub summary."""
    summary = tmp_path_factory.mktemp("github") / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    result = invoke("run", "--config", str(config))

    assert result.exit_code == 2
    # The summary escapes Markdown, so take that out to compare paths.
    return result.output, summary.read_text(encoding="utf-8").replace("\\", "")


def assert_no_full_path(text: str) -> None:
    """Every folder these tests use is below one of these."""
    for folder in (Path(tempfile.gettempdir()), Path(sys.prefix), Path.home()):
        assert str(folder) not in text
        assert str(folder.resolve()) not in text
