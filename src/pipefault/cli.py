"""The ``pipefault`` command."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from pipefault import __version__
from pipefault.config import load_config
from pipefault.demo import write_demo
from pipefault.errors import ConfigError
from pipefault.models import EXIT_CODES, EXIT_CONFIG_ERROR, SuiteReport, SuiteStatus
from pipefault.reporting import render_console, write_reports
from pipefault.runner import run_suite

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
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Print the version and exit."
        ),
    ] = False,
) -> None:
    """Inject reproducible data faults into a pipeline and check its data contracts."""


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
    """
    report = _run_and_report(config, include_error_messages=include_error_messages)
    raise typer.Exit(report.exit_code)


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


def _run_and_report(config: Path, *, include_error_messages: bool = False) -> SuiteReport:
    """Run one suite, save its reports and print the result, or exit with 2 or 4."""
    try:
        loaded = load_config(config)
        report = run_suite(loaded, include_error_messages=include_error_messages)
        directory = write_reports(report, loaded.base_dir / loaded.config.run.output_dir)
        typer.echo(render_console(report), nl=False)
        typer.echo(f"Reports: {_relative(directory)}")
    except KeyboardInterrupt:
        raise
    except ConfigError as error:
        typer.echo(f"Configuration error\n{error}", err=True)
        if error.__cause__ and include_error_messages:
            typer.echo(f"Caused by: {error.__cause__}", err=True)
        elif error.__cause__:
            typer.echo("Add --include-error-messages for the original error.", err=True)
        raise typer.Exit(EXIT_CONFIG_ERROR) from error
    except BaseException as error:  # Polars panics are not Exceptions
        # The message is left out because it could quote the user's data.
        detail = f": {error}" if include_error_messages else ""
        typer.echo(
            f"pipefault itself failed, so nothing was proven ({type(error).__name__}{detail})",
            err=True,
        )
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error
    return report


def _relative(path: Path) -> Path:
    return path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path
