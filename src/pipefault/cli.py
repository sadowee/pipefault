"""The ``pipefault`` command."""

from __future__ import annotations

from typing import Annotated

import typer

from pipefault import __version__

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
