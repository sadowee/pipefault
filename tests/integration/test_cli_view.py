"""``pipefault run -i``: the results view, from the command line."""

from __future__ import annotations

import os
import re
import select
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

import polars as pl
import pytest
import typer
from tests.conftest import CHECKS, ORDERS, MakeProject, Project
from tests.integration.test_cli_run import Terminal, reports
from tests.integration.test_cli_run import run as run_command

from pipefault import cli

UNIQUE = "\n  - {type: unique, columns: [customer_id]}\n"
SECRETS = ORDERS.with_columns(customer_id=pl.format("SECRET-{}", "order_id"))
needs_unix = pytest.mark.skipif(sys.platform == "win32", reason="needs a Unix terminal")


def scripted(*actions: str) -> object:
    @contextmanager
    def keys() -> Iterator[Iterator[str]]:
        yield iter([*actions, "quit"])

    return keys


def use_terminal(monkeypatch: pytest.MonkeyPatch) -> Terminal:
    """Not a fixture, because pytest replaces stdout again before the test starts."""
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "90")
    monkeypatch.setenv("LINES", "40")
    monkeypatch.delenv("NO_COLOR", raising=False)
    # On Windows, Rich asks the real console, and a test run on GitHub has none.
    monkeypatch.setattr("rich.console.detect_legacy_windows", lambda: False)
    terminal = Terminal()
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(sys, "stdin", Terminal())
    return terminal


def exit_code(project: Project, *, interactive: bool) -> int:
    with pytest.raises(typer.Exit) as exit_:
        cli.run(config=project.config, interactive=interactive)
    return int(exit_.value.exit_code)


@pytest.mark.parametrize("option", ["-i", "--interactive"])
def test_without_a_terminal_nothing_runs(make_project: MakeProject, option: str) -> None:
    project = make_project()

    result = run_command(project, option)

    assert result.exit_code == 2
    assert "needs a terminal" in result.stderr
    assert result.stdout == ""
    assert reports(project) == []


@pytest.mark.parametrize("missing", ["keyboard", "screen", "abilities"])
def test_half_a_terminal_is_not_enough(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    use_terminal(monkeypatch)
    if missing == "abilities":
        monkeypatch.setenv("TERM", "dumb")
    else:
        monkeypatch.setattr(sys, "stdin" if missing == "keyboard" else "stdout", StringIO())
    project = make_project()

    assert exit_code(project, interactive=True) == 2
    assert reports(project) == []


def test_values_are_on_the_screen_and_nowhere_else(
    make_project: MakeProject,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    screen = use_terminal(monkeypatch)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(cli, "read_keys", scripted("open"))
    project = make_project(assertions=UNIQUE, frame=SECRETS)

    assert exit_code(project, interactive=True) == 1

    before, _, view = screen.getvalue().partition("\x1b[?1049h")
    during, _, after = view.partition("\x1b[?1049l")
    assert "SECRET-" in during
    assert "FAILED" in before
    written = [path.read_text(encoding="utf-8") for path in (*reports(project), summary)]
    assert len(written) == 3
    assert "SECRET-" not in "".join([before, after, *written])


@pytest.mark.parametrize(
    ("options", "code"),
    [({}, 0), ({"assertions": UNIQUE}, 1), ({"transform": "raise ValueError"}, 3)],
)
def test_the_view_does_not_change_the_exit_code(
    make_project: MakeProject,
    monkeypatch: pytest.MonkeyPatch,
    options: dict[str, str],
    code: int,
) -> None:
    use_terminal(monkeypatch)
    monkeypatch.setattr(cli, "read_keys", scripted("open", "down", "open"))
    frame = ORDERS.with_columns(customer_id=pl.col("order_id"))
    project = make_project(**options, frame=frame)

    assert exit_code(project, interactive=False) == code
    assert exit_code(project, interactive=True) == code


@pytest.mark.parametrize("error", [RuntimeError("SECRET-7"), KeyboardInterrupt()])
def test_a_broken_or_interrupted_view_keeps_the_verdict(
    make_project: MakeProject,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
) -> None:
    def crash(*_: object, **__: object) -> None:
        raise error

    use_terminal(monkeypatch)
    monkeypatch.setattr(cli, "read_keys", scripted())
    monkeypatch.setattr(cli, "show_results", crash)

    assert exit_code(make_project(), interactive=True) == 0

    shown = capsys.readouterr().err
    assert ("RuntimeError" in shown) is isinstance(error, RuntimeError)
    assert "SECRET-7" not in shown


def test_a_failed_run_in_a_terminal_mentions_the_view(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = use_terminal(monkeypatch)
    project = make_project(assertions=CHECKS + UNIQUE)
    exit_code(project, interactive=False)
    assert screen.getvalue().endswith(f" Look closer: pipefault run -i -c {project.config}\n")


@needs_unix
def test_the_mentioned_command_can_be_pasted() -> None:
    assert cli._quoted(Path("a&b/$x.yaml")) == "'a&b/$x.yaml'"
    assert cli._quoted(Path("a/b.yaml")) == "a/b.yaml"


def test_a_passing_run_does_not_mention_the_view(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = use_terminal(monkeypatch)
    exit_code(make_project(), interactive=False)
    assert "Look closer" not in screen.getvalue()


def test_a_piped_run_does_not_mention_the_view(make_project: MakeProject) -> None:
    assert "Look closer" not in run_command(make_project(assertions=UNIQUE)).stdout


@needs_unix
@pytest.mark.parametrize("leave", [b"q", b"\x1b", b"\x03"], ids=["q", "escape", "ctrl_c"])
def test_a_real_terminal(make_project: MakeProject, leave: bytes) -> None:
    """Holds an arrow key down, leaves, and looks at what the terminal is left with."""
    if sys.platform == "win32":
        return  # for mypy, which does not know the mark
    import fcntl
    import pty
    import struct
    import termios

    faults = "\n".join(f"  - {{id: fault_{i}, type: shuffle_rows}}" for i in range(20))
    project = make_project(scenarios=faults)
    ours, theirs = pty.openpty()
    fcntl.ioctl(ours, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 90, 0, 0))
    before = termios.tcgetattr(theirs)
    command = [sys.executable, "-m", "pipefault", "run", "-i", "-c", str(project.config)]
    environment = {k: v for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")}
    process = subprocess.Popen(  # noqa: S603
        command, stdin=theirs, stdout=theirs, stderr=theirs, env=environment | {"TERM": "xterm"}
    )
    output = ""

    def wait_for(pattern: str) -> None:
        nonlocal output
        deadline = time.monotonic() + 30
        while not re.search(pattern, re.sub(r"\x1b\[[\d;]*m", "", output)):
            assert time.monotonic() < deadline, output[-2000:]
            if select.select([ours], [], [], 0.1)[0]:
                output += os.read(ours, 65536).decode()

    try:
        wait_for("q quit")
        output = ""
        for _ in range(20):
            os.write(ours, b"\x1b[B")
        wait_for(r"> \S+ passed +fault_19")
        os.write(ours, leave)
        wait_for(r"\x1b\[\?1049l\x1b\[\?25h")
        assert process.wait(timeout=30) == 0
        assert termios.tcgetattr(theirs) == before
    finally:
        process.kill()
        process.wait()
        os.close(ours)
        os.close(theirs)
