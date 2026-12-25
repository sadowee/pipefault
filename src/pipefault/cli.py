"""The ``pipefault`` command."""

from __future__ import annotations

import sys
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

import typer

from pipefault import __version__
from pipefault.config import load_config
from pipefault.demo import write_demo
from pipefault.errors import ConfigError
from pipefault.models import EXIT_CODES, EXIT_CONFIG_ERROR, SuiteReport, SuiteStatus
from pipefault.reporting import (
    render_console,
    render_failure,
    render_failure_markdown,
    render_markdown,
    write_github_summary,
    write_reports,
)
from pipefault.runner import run_suite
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
) -> None:
    """Run a suite and report whether the pipeline honours its contract.

    Exit codes: 0 no blocking failure, 1 a blocking failure, 2 a configuration mistake,
    3 the pipeline fails on clean input, 4 an error in pipefault or its environment.

    This imports and runs the Python function named in the config, so use it only with
    code you trust.

    In GitHub Actions, the report also appears on the run's summary page.
    """
    report = _run_and_report(config, include_error_messages=include_error_messages, summary=True)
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
        typer.echo(f"{config} already exists, so nothing was changed", err=True)
        raise typer.Exit(EXIT_CONFIG_ERROR) from error
    except OSError as error:
        typer.echo(f"Could not write {config}: {error}", err=True)
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error
    typer.echo(
        f"Created {config}. It expects a function pipelines.orders:transform and test data in\n"
        "data/orders.parquet. Edit the lines marked CHANGE to use your own, then run:\n"
        f"pipefault run{'' if config == Path('pipefault.yaml') else f' -c {config}'}"
    )


@app.command()
def demo() -> None:
    """Break two versions of a small pipeline and compare how they cope."""
    directory = Path(".pipefault/demo")
    try:
        naive, hardened = write_demo(directory)
    except OSError as error:
        typer.echo(f"Could not write the demo to {directory}: {error}", err=True)
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error

    typer.echo("Two pipelines add up revenue per customer from the same 500 made-up orders.\n")
    typer.echo("1. The naive pipeline. It works on clean data.\n")
    first = _run_and_report(naive)
    typer.echo(
        "\nSome orders arrived twice, so revenue is too high. The output has no nulls and no\n"
        "duplicate customers, so ordinary checks pass. Comparing with the clean run finds it.\n"
    )
    typer.echo(
        "2. The hardened pipeline. It counts each order once and labels unknown customers.\n"
    )
    second = _run_and_report(hardened)

    if (first.status, second.status) != (SuiteStatus.FAILED, SuiteStatus.PASSED):
        typer.echo("\nThe demo did not behave as designed. Please report this.", err=True)
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR])
    typer.echo(f"\nThe failure above is the point of the demo. Try it: pipefault run -c {naive}")


def _run_and_report(
    config: Path, *, include_error_messages: bool = False, summary: bool = False
) -> SuiteReport:
    """Run one suite, save its reports and print the result, or exit with 2 or 4."""
    try:
        loaded = load_config(config)
        report = run_suite(loaded, include_error_messages=include_error_messages)
        directory = write_reports(report, loaded.base_dir / loaded.config.run.output_dir)
        typer.echo(render_console(report), nl=False)
        typer.echo(f"Reports: {_relative(directory)}")
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        typer.echo(render_failure(error, include_error_messages=include_error_messages), err=True)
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
        typer.echo(f"Warning: could not write the GitHub summary: {error}", err=True)


def _relative(path: Path) -> Path:
    return path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path
