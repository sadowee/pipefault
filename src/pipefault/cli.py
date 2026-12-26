"""The ``pipefault`` command."""

from __future__ import annotations

import shlex
import sys
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console, Group, RenderableType
from rich.text import Text

from pipefault import __version__
from pipefault.config import load_config
from pipefault.demo import write_demo
from pipefault.errors import ConfigError
from pipefault.models import EXIT_CODES, EXIT_CONFIG_ERROR, SuiteReport, SuiteStatus
from pipefault.reporting import (
    render_failure_markdown,
    render_markdown,
    write_github_summary,
    write_reports,
)
from pipefault.reporting.console import MARKS, badge, failure_view, one_line, plain, report_view
from pipefault.results_view import read_keys, show_results
from pipefault.runner import Collected, run_suite
from pipefault.starter import STARTER_CONFIG

app = typer.Typer(
    name="pipefault",
    help="Inject reproducible data faults into a pipeline and check its data contracts.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"pipefault {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[  # noqa: ARG001 - handled by its callback
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Print the version and exit."
        ),
    ] = False,
) -> None:
    """Inject reproducible data faults into a pipeline and check its data contracts."""
    # A name the console cannot show must not turn a result into an error.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")


@app.command()
def run(
    config: Annotated[
        Path, typer.Option("--config", "-c", help="The suite to run.", show_default=True)
    ] = Path("pipefault.yaml"),
    include_error_messages: Annotated[
        bool,
        typer.Option(
            "--include-error-messages",
            help="Report the text of exceptions. They can quote values from your data.",
        ),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Then move through the results with the arrow keys, and see the wrong rows.",
        ),
    ] = False,
) -> None:
    """Run a suite and report whether the pipeline honours its contract.

    Exit codes: 0 no blocking failure, 1 a blocking failure, 2 a configuration mistake,
    3 the pipeline fails on clean input, 4 an error in pipefault or its environment.

    This imports and runs the Python function named in the config, so use it only with
    code you trust.

    In GitHub Actions, the report also appears on the run's summary page.
    """
    if interactive and not _has_terminal():
        _show_error("-i needs a terminal, for the screen and the keys. Nothing was run.")
        raise typer.Exit(EXIT_CONFIG_ERROR)
    wrong_rows: Collected | None = {} if interactive else None
    report = _run_and_report(
        config, include_error_messages=include_error_messages, summary=True, wrong_rows=wrong_rows
    )
    if wrong_rows is not None:
        _open_view(report, wrong_rows)
    elif report.exit_code and _has_terminal():
        chosen = "" if config == Path("pipefault.yaml") else f" -c {_quoted(config)}"
        typer.echo(f"\n Look closer: pipefault run -i{chosen}")
    raise typer.Exit(report.exit_code)


@app.command()
def init(
    config: Annotated[
        Path, typer.Option("--config", "-c", help="The file to create.", show_default=True)
    ] = Path("pipefault.yaml"),
) -> None:
    """Create a starter config. Never overwrites a file."""
    try:
        if config.is_symlink():  # Windows would follow a link to nowhere and create its target
            raise FileExistsError
        with config.open("x", encoding="utf-8", newline="\n") as file:
            file.write(STARTER_CONFIG)
    except FileExistsError as error:
        _show_error(f"{config} already exists, so nothing was changed")
        raise typer.Exit(EXIT_CONFIG_ERROR) from error
    except OSError as error:
        _show_error(f"Could not write {config}: {error}")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error
    _show(badge(SuiteStatus.PASSED, one_line(str(config)), "CREATED"))
    typer.echo(
        "\n It expects a function pipelines.orders:transform and test data in data/orders.parquet."
        "\n Edit the lines marked CHANGE to use your own, then run:\n"
        f"\n   pipefault run{'' if config == Path('pipefault.yaml') else f' -c {config}'}"
    )


@app.command()
def demo() -> None:
    """Break two versions of a small pipeline and compare how they cope."""
    directory = Path(".pipefault/demo")
    try:
        naive, hardened = write_demo(directory)
    except OSError as error:
        _show_error(f"Could not write the demo to {directory}: {error}")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error

    typer.echo(" Two pipelines add up revenue per customer from the same 500 made-up orders.\n")
    _show(_heading("1. The naive pipeline", "It works on clean data."))
    first = _run_and_report(naive)
    typer.echo(
        "\n Some orders arrived twice, so revenue is too high. The output has no nulls and no"
        "\n duplicate customers, so ordinary checks pass. Comparing with the clean run finds it.\n"
    )
    _show(
        _heading(
            "2. The hardened pipeline", "It counts each order once and labels unknown customers."
        )
    )
    second = _run_and_report(hardened)

    if (first.status, second.status) != (SuiteStatus.FAILED, SuiteStatus.PASSED):
        typer.echo(err=True)
        _show_error("The demo did not behave as designed. Please report this.")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR])
    typer.echo(
        "\n The first pipeline failed on purpose: that is what a broken contract looks like."
        f"\n Look closer:\n\n   pipefault run -i -c {naive}"
    )


def _heading(title: str, text: str) -> RenderableType:
    return Group(Text(f" {title}", "bold cyan"), Text(f" {text}\n"))


def _show(view: RenderableType, *, err: bool = False) -> None:
    """Print in colour and to the width of a terminal, or as plain text anywhere else."""
    stream = sys.stderr if err else sys.stdout
    if stream is not None and stream.isatty():
        console = Console(file=stream, highlight=False, force_jupyter=False)
        # Columns do not fit in less, and Rich would cut the reason off. The terminal wraps it.
        console.width = max(console.width, 60)
        console.print(view)
    else:
        typer.echo(plain(view), nl=False, err=err)


def _show_error(text: str) -> None:
    _show(badge(SuiteStatus.ERROR, one_line(text)), err=True)


def _can_print_marks() -> bool:
    try:
        MARKS.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _screen() -> Console:
    return Console(file=sys.stdout, highlight=False, force_jupyter=False)


def _has_terminal() -> bool:
    if sys.stdin is None or sys.stdout is None or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    screen = _screen()
    return screen.is_terminal and not screen.is_dumb_terminal and not screen.legacy_windows


def _open_view(report: SuiteReport, wrong_rows: Collected) -> None:
    try:
        with read_keys() as actions:
            show_results(report, wrong_rows, _screen(), actions, marks=_can_print_marks())
    except KeyboardInterrupt:
        pass
    except Exception as error:
        text = f"the results view failed ({type(error).__name__})"
        _show(badge(SuiteStatus.WARNING, text), err=True)


def _quoted(path: Path) -> str:
    if sys.platform == "win32":
        return f'"{path}"' if " " in str(path) else str(path)
    return shlex.quote(str(path))


def _run_and_report(
    config: Path,
    *,
    include_error_messages: bool = False,
    summary: bool = False,
    wrong_rows: Collected | None = None,
) -> SuiteReport:
    """Run one suite, save its reports and print the result, or exit with 2 or 4."""
    try:
        loaded = load_config(config)
        report = run_suite(
            loaded, include_error_messages=include_error_messages, wrong_rows=wrong_rows
        )
        directory = write_reports(report, loaded.base_dir / loaded.config.run.output_dir)
        _show(report_view(report, marks=_can_print_marks()))
        typer.echo(f" Report  {_relative(directory / 'report.md')}")  # never wrapped, to copy it
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        _show(failure_view(error, include_error_messages=include_error_messages), err=True)
        if summary:
            _summarise(
                render_failure_markdown(error, include_error_messages=include_error_messages)
            )
        mistake = isinstance(error, ConfigError)
        raise typer.Exit(EXIT_CONFIG_ERROR if mistake else EXIT_CODES[SuiteStatus.ERROR]) from error
    if summary:
        _summarise(render_markdown(report))
    return report


def _summarise(markdown: str) -> None:
    try:
        write_github_summary(markdown)
    except OSError as error:  # the verdict and the saved reports are still good
        text = one_line(f"could not write the GitHub summary: {error}")
        _show(badge(SuiteStatus.WARNING, text), err=True)


def _relative(path: Path) -> Path:
    return path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path
