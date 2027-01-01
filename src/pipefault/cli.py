"""The ``pipefault`` command."""

from __future__ import annotations

import os
import re
import shlex
import sys
from contextlib import suppress
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console, Group, RenderableType
from rich.text import Text

from pipefault import __version__
from pipefault.config import (
    HOW_TO_START,
    DialectName,
    EngineName,
    PipelineConfig,
    is_query,
    load_config,
    parse_config,
)
from pipefault.dbt import find_model
from pipefault.demo import write_demo
from pipefault.engines import get_engine
from pipefault.engines.duckdb import find_tables
from pipefault.errors import ConfigError, PipelineError
from pipefault.loading import find_function, shown_path
from pipefault.models import EXIT_CODES, EXIT_CONFIG_ERROR, SuiteReport, SuiteStatus
from pipefault.reporting import (
    render_failure_markdown,
    render_markdown,
    write_github_summary,
    write_reports,
)
from pipefault.reporting.console import MARKS, badge, failure_view, one_line, plain, report_view
from pipefault.results_view import read_keys, show_results
from pipefault.runner import Collected, run_clean_twice, run_suite
from pipefault.starter import STARTER_CONFIG, Suggestion, suggest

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


_Function = Annotated[
    str | None,
    typer.Argument(
        help="Your function's file, or a .sql file. If a file has several functions, add the "
        "name, as in file.py:function.",
        show_default=False,
    ),
]
_Data = Annotated[
    Path | None,
    typer.Argument(help="A Parquet or CSV file of test data for it.", show_default=False),
]
_Dialect = Annotated[
    DialectName | None,
    typer.Option(
        help="Whose SQL a .sql file is in, the first time. Found out in a dbt project, and "
        "otherwise duckdb.",
        show_default=False,
    ),
]


@app.command()
def run(
    function: _Function = None,
    data: _Data = None,
    config: Annotated[
        Path, typer.Option("--config", "-c", help="The suite to run.", show_default=True)
    ] = Path("pipefault.yaml"),
    dialect: _Dialect = None,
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

    The first time, name your function's file and test data. That writes the config, as
    pipefault init does. From then on, pipefault run alone is enough.

    Exit codes: 0 no blocking failure, 1 a blocking failure, 2 a configuration mistake,
    3 the pipeline fails on clean input, 4 an error in pipefault or its environment.

    This imports and runs your Python function, so use it only with code you trust.

    In GitHub Actions, the report also appears on the run's summary page.
    """
    if interactive and not _has_terminal():
        _show_error("-i needs a terminal, for the screen and the keys. Nothing was run.")
        raise typer.Exit(EXIT_CONFIG_ERROR)
    if function is not None or data is not None or dialect is not None:
        _start(function, data, config, dialect)
    wrong_rows: Collected | None = {} if interactive else None
    report = _run_and_report(
        config, include_error_messages=include_error_messages, summary=True, wrong_rows=wrong_rows
    )
    if wrong_rows is not None:
        _open_view(report, wrong_rows)
    elif report.exit_code and _has_terminal():
        chosen = "" if config == Path("pipefault.yaml") else f" -c {_quoted(config)}"
        _say(f"\n Look closer: pipefault run -i{chosen}")
    raise typer.Exit(report.exit_code)


@app.command()
def init(
    function: _Function = None,
    data: _Data = None,
    config: Annotated[
        Path, typer.Option("--config", "-c", help="The file to create.", show_default=True)
    ] = Path("pipefault.yaml"),
    engine: Annotated[
        EngineName | None,
        typer.Option(help="The kind of dataframe your function takes. Found out if not given."),
    ] = None,
    dialect: _Dialect = None,
) -> None:
    """Create a config. Never overwrites a file.

    With a function and data, this runs the function twice and suggests faults and checks that
    fit its result, so use it only with code you trust. Without them, it writes an example to edit.

    Exit codes: 0 created, 2 a mistake in the command or an existing file, 3 the function fails
    on this data, 4 an error in pipefault or its environment.
    """
    command = f"pipefault run{'' if config == Path('pipefault.yaml') else f' -c {_quoted(config)}'}"
    if function is None and data is None and engine is None and dialect is None:
        _create(config, STARTER_CONFIG)
        _say(
            "\n It expects a function pipelines.orders:transform and test data in "
            "data/orders.parquet.\n Edit the lines marked CHANGE to use your own, then run:\n"
            f"\n   {command}"
        )
        return
    if function is None or data is None:
        _show_error("give both a function and a data file, or neither for an example")
        raise typer.Exit(EXIT_CONFIG_ERROR)

    suggestion = _create_for(function, data, engine, config, dialect)
    todo = "Read the lines marked GUESS" if suggestion.keys else "Read the file"
    _say(f" {todo}, then run:\n\n   {command}")


def _start(
    function: str | None, data: Path | None, config: Path, dialect: DialectName | None
) -> None:
    """Create the config for a function and its data, unless it is there already."""
    if function is None or data is None:
        _show_error(
            f"give both a function's file and a data file, as in {HOW_TO_START}, or neither. "
            "Another config goes after -c"
            + (", and --dialect goes with a .sql file" if dialect else "")
        )
        raise typer.Exit(EXIT_CONFIG_ERROR)
    if not config.exists():
        if _create_for(function, data, None, config, dialect).keys:
            _say(" If that is wrong, change the lines marked GUESS.")
        _say()
        return
    base_dir = config.resolve().parent
    try:
        there = load_config(config).config.pipeline
    except ConfigError:
        return  # the run will say what is wrong with the file
    if function.endswith(".py"):  # the config knows which function, however many there are now
        function += f":{there.callable.partition(':')[2]}"
    try:
        asked = _pipeline(function, data, None, base_dir, dialect)
    except ConfigError as error:
        _show_error(error.message)
        raise typer.Exit(EXIT_CONFIG_ERROR) from error
    its_data = base_dir / there.input
    same_data = os.path.realpath(base_dir / asked.input) == os.path.realpath(its_data)
    if dialect and dialect != there.dialect:
        _show_error(f"{config} says dialect: {there.dialect}, so nothing was run. Change it there")
        raise typer.Exit(EXIT_CONFIG_ERROR)
    if asked.callable != there.callable or not same_data:
        _show_error(
            f"{config} is for {there.callable} on {shown_path(its_data, base_dir)}, so nothing "
            "was run. Add -c and a new file name, such as -c other.yaml, to keep both"
        )
        raise typer.Exit(EXIT_CONFIG_ERROR)


def _create_for(
    function: str,
    data: Path,
    engine: EngineName | None,
    config: Path,
    dialect: DialectName | None,
) -> Suggestion:
    """Create the config that fits a function and its data, and say what was guessed."""
    # Before the function runs, which can take a while.
    _refuse_existing(config)
    if not config.parent.is_dir():
        _show_error(f"Could not write {config}: its folder does not exist")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR])
    suggestion = _suggest(function, data, engine, config, dialect)
    _create(config, suggestion.text)
    _say()
    if suggestion.keys:
        keys = " and ".join(one_line(key) for key in suggestion.keys)
        _say(f" One row of your result seems to be identified by {keys}.")
    for note in suggestion.notes:
        _say(f" {note}")
    return suggestion


def _pipeline(
    function: str,
    data: Path,
    engine: EngineName | None,
    base_dir: Path,
    dialect: DialectName | None,
) -> PipelineConfig:
    data = data.parent.resolve() / data.name  # a link to the data keeps its own name
    # Windows has no relative path from one drive to another.
    with suppress(ValueError):
        data = Path(os.path.relpath(data, base_dir))
    if is_query(function):
        file = Path(function) if Path(function).is_file() else base_dir / function
        with suppress(ValueError):
            file = Path(os.path.relpath(file.parent.resolve() / file.name, base_dir))
        function = file.as_posix()
        engine = engine or "duckdb"
    if named := re.fullmatch(r"(.+\.py)(:\w+)?", function):
        # From the current folder, as any path in a command, or else from the config's.
        file = Path(named[1]) if Path(named[1]).is_file() else base_dir / named[1]
        name = named[2] or f":{find_function(file, base_dir)}"
        file = file.parent.resolve() / file.name
        if not file.is_relative_to(base_dir):
            raise ConfigError(f"{file.name} is not in the config's folder, where imports start")
        function = f"{file.relative_to(base_dir).as_posix()}{name}"
    try:
        return PipelineConfig.model_validate(
            {"callable": function, "engine": engine or "polars", "input": data}
            | ({"dialect": dialect} if dialect else {})
        )
    except ValidationError as error:
        why = error.errors()[0]["msg"].removeprefix("Value error, ")
        if engine == "duckdb" or dialect or is_query(function):
            raise ConfigError(why) from None
        raise ConfigError(f"'{function}' does not name a function: {why}") from None


def _suggest(
    function: str,
    data: Path,
    engine: EngineName | None,
    config: Path,
    dialect: DialectName | None,
) -> Suggestion:
    """Run the function on the data, or exit with 2, 3 or 4."""
    base_dir = config.resolve().parent
    try:
        pipeline = _pipeline(function, data, engine, base_dir, dialect)
        if is_query(pipeline.callable):
            get_engine(pipeline.engine)  # says how to install it if it is missing
            if dialect is None and (model := find_model(base_dir / pipeline.callable)):
                pipeline = pipeline.model_copy(update={"dialect": model.dialect})
            pipeline = pipeline.model_copy(update={"tables": find_tables(pipeline, base_dir)})
        pipeline, source, first, second = run_clean_twice(
            pipeline, base_dir, guess_engine=engine is None
        )
        if first.is_empty():
            raise PipelineError(
                "the transformation returns no rows for this data, so there is nothing to check"
            )
        suggestion = suggest(pipeline, source, first, second)
        parse_config(suggestion.text, str(config))
        for name, path in pipeline.tables.items():
            _say(f" {one_line(name)} comes from {one_line(path.as_posix())}, and gets no faults.")
        if engine is None and pipeline.engine not in ("polars", "duckdb"):
            used = pipeline.engine
            _say(f" Your function uses {used}, so the config says engine: {used}.")
        return suggestion
    except KeyboardInterrupt:
        raise
    except PipelineError as error:
        other = error.engine
        _show_error(
            f"{error}{f'. It seems to use {other}, so try --engine {other}' if other else ''}"
        )
        raise typer.Exit(EXIT_CODES[SuiteStatus.BASELINE_INVALID]) from error
    except ConfigError as error:
        about = ""
        if error.path == "pipeline.engine":
            about = f"--engine {engine}: " if engine else f"{function} "
        _show_error(f"{about}{error.message}")
        raise typer.Exit(EXIT_CONFIG_ERROR) from error
    except BaseException as error:  # Polars panics are not Exceptions
        _show(failure_view(error, include_error_messages=False), err=True)
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error


def _refuse_existing(config: Path) -> None:
    # A link to nowhere does not exist, but Windows would follow it and create its target.
    if config.exists() or config.is_symlink():
        _show_error(f"{config} already exists, so nothing was changed")
        raise typer.Exit(EXIT_CONFIG_ERROR)


def _create(config: Path, text: str) -> None:
    _refuse_existing(config)
    try:
        with config.open("x", encoding="utf-8", newline="\n") as file:  # x never overwrites
            file.write(text)
    except OSError as error:
        _show_error(f"Could not write {config}: {error}")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error
    _show(badge(SuiteStatus.PASSED, one_line(str(config)), "CREATED"))


@app.command()
def demo() -> None:
    """Break two versions of a small pipeline and compare how they cope."""
    directory = Path(".pipefault/demo")
    try:
        naive, hardened = write_demo(directory)
    except OSError as error:
        _show_error(f"Could not write the demo to {directory}: {error}")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR]) from error

    _say(" Two pipelines add up revenue per customer from the same 500 made-up orders.\n")
    _show(_heading("1. The naive pipeline", "It works on clean data."))
    first = _run_and_report(naive)
    _say(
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
        _say(err=True)
        _show_error("The demo did not behave as designed. Please report this.")
        raise typer.Exit(EXIT_CODES[SuiteStatus.ERROR])
    _say(
        "\n The first pipeline failed on purpose: that is what a broken contract looks like."
        f"\n Look closer:\n\n   pipefault run -i -c {naive}"
    )


def _heading(title: str, text: str) -> RenderableType:
    return Group(Text(f" {title}", "bold cyan"), Text(f" {text}\n"))


def _say(text: str = "", *, end: str = "\n", err: bool = False) -> None:
    try:
        typer.echo(f"{text}{end}", nl=False, err=err)
    except BrokenPipeError:
        # The reader has left, as with "| head". That says nothing about the pipeline.
        stream = sys.stderr if err else sys.stdout
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def _show(view: RenderableType, *, err: bool = False) -> None:
    """Print in colour and to the width of a terminal, or as plain text anywhere else."""
    stream = sys.stderr if err else sys.stdout
    if stream is not None and stream.isatty():
        console = Console(file=stream, highlight=False, force_jupyter=False)
        # Columns do not fit in less, and Rich would cut the reason off. The terminal wraps it.
        console.width = max(console.width, 60)
        console.print(view)
    else:
        _say(plain(view), end="", err=err)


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
        _say(f" Report  {_relative(directory / 'report.md')}")  # never wrapped, to copy it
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
