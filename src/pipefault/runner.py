"""Runs a suite and decides what each result means.

Every status decision about the pipeline lives here. The central rule is who caused a problem:
an exception from the user's transformation is a finding about their pipeline, and an exception
from anything else is an error in the harness, which proves nothing about the pipeline.
"""

from __future__ import annotations

import inspect
import platform
import secrets
import time
import traceback
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from pipefault import __version__
from pipefault.assertions.base import Assertion, CheckOutcome, WrongRows
from pipefault.assertions.baseline import MatchesBaseline
from pipefault.config import Config, LoadedConfig, PipelineConfig, is_query
from pipefault.drift import DriftChecks
from pipefault.engines import Engine, get_engine
from pipefault.engines.duckdb import NOT_DUCKDB, Query, load_query
from pipefault.errors import BadReturnError, ConfigError, EngineError, PipelineError
from pipefault.loading import file_sha256, import_path, load_callable, load_frame, shown_path
from pipefault.models import (
    AssertionResult,
    BaselineResult,
    DriftObservation,
    DriftReport,
    InputInfo,
    PipelineFailure,
    RunInfo,
    ScenarioResult,
    Status,
    SuiteReport,
    SuiteStatus,
)
from pipefault.scenarios.base import Scenario, scenario_rng

_NEVER_A_REJECTION = (BadReturnError, ImportError, MemoryError, RecursionError)
# Common methods that the dataframes of only one engine have.
_ONLY_IN = {
    "polars": {"group_by", "with_columns", "with_row_index"},
    "pandas": {"groupby", "assign", "copy", "loc", "iloc", "merge", "reset_index", "sort_values"}
    | {"dropna", "fillna", "astype", "drop_duplicates"},
    "spark": {"groupBy", "withColumn", "withColumnRenamed", "createOrReplaceTempView"},
}
_BASELINE_PROBLEMS = {
    Status.FAILED: "the pipeline does not honour its contract on clean input",
    Status.ERROR: "a check could not run on the clean output",
}
_SEVERITY = (Status.ERROR, Status.FAILED, Status.WARNING, Status.PASSED, Status.SKIPPED)


Collected = dict[tuple[str | None, int | None], WrongRows]
"""Wrong rows by scenario id, None for the clean input, and the position of the check.

The position is None for a changed output that no check compared."""

_WRONG_ROWS_LIMIT = 10


def run_suite(
    loaded: LoadedConfig,
    *,
    include_error_messages: bool = False,
    wrong_rows: Collected | None = None,
) -> SuiteReport:
    """Run the baseline and every scenario. Raises ``ConfigError`` before anything runs.

    ``wrong_rows`` is filled with rows that break a check. They hold data values, which a report
    must not, so they are found only on request and stay out of the result.
    """
    started, clock = datetime.now(UTC), time.perf_counter()
    config, base_dir = loaded.config, loaded.base_dir
    input_path = base_dir / config.pipeline.input
    frame = load_frame(input_path, base_dir)
    input_info = _input_info(input_path, base_dir, frame)

    drift = None
    if config.drift is not None:
        reference_path = base_dir / config.drift.reference
        reference = load_frame(reference_path, base_dir, "drift.reference")
        reference_info = _input_info(reference_path, base_dir, reference)
        drift = DriftChecks(config.drift, reference, frame)
        drift.check_fit()

    # The engine comes before the user's module, or a missing PySpark would look like their
    # failed import.
    with import_path(base_dir), closing(get_engine(config.pipeline.engine)) as engine:
        transform = _transform(config.pipeline, base_dir)
        query = transform if isinstance(transform, Query) else None
        joined = query.tables if query else {}
        table_infos = {
            name: _input_info(base_dir / path, base_dir, joined[name])
            for name, path in config.pipeline.tables.items()
        }
        _check_scenarios_fit(config, frame)
        engine.check_input(frame)  # after their module, to find a session that it started
        pipeline = _Pipeline(transform, engine, base_dir, include_error_messages)
        baseline, clean_output = _run_baseline(pipeline, config.assertions, frame, wrong_rows)
        drift_checks = drift.on_clean_input() if drift else []
        translated_from = query.dialect if query and query.dialect != "duckdb" else None

        def observe(faulted: pl.DataFrame) -> list[DriftObservation]:
            return drift.on_faulted_input(faulted, drift_checks) if drift else []

        scenarios = [
            _run_scenario(pipeline, scenario, config, frame, clean_output, observe, wrong_rows)
            for scenario in config.scenarios
            if clean_output is not None
        ]

    error = None
    if _changed(input_path, input_info):
        error = "the input file changed during the run, so results cannot be trusted"
    elif drift and _changed(reference_path, reference_info):
        error = "the reference file changed during the run, so results cannot be trusted"
    for name, path in config.pipeline.tables.items():
        if error is None and _changed(base_dir / path, table_infos[name]):
            error = f"{table_infos[name].path} changed during the run, so results cannot be trusted"
    return SuiteReport(
        run=RunInfo(
            id=f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}",
            started_at=started.isoformat(timespec="seconds"),
            duration_seconds=round(time.perf_counter() - clock, 3),
        ),
        status=_suite_status(
            baseline, clean_output is not None, scenarios, [c.status for c in drift_checks], error
        ),
        seed=config.run.seed,
        callable=query.file if query else config.pipeline.callable,
        engine=config.pipeline.engine,
        input=input_info,
        tables=table_infos,
        translated_from=translated_from,
        untested=list(query.untested) if query else [],
        versions={
            "pipefault": __version__,
            "python": platform.python_version(),
            "numpy": np.__version__,
            "polars": pl.__version__,
        }
        | ({"scipy": version("scipy")} if drift else {})
        | ({"sqlglot": version("sqlglot")} if translated_from else {})
        | engine.versions,
        baseline=baseline,
        scenarios=scenarios,
        drift=DriftReport(reference=reference_info, checks=drift_checks) if drift else None,
        not_run=[] if clean_output is not None else [s.id for s in config.scenarios],
        error=error,
    )


def run_clean_twice(
    config: PipelineConfig, base_dir: Path, *, guess_engine: bool = False
) -> tuple[PipelineConfig, pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    """The input, and what the transformation makes of it in each of two runs.

    With ``guess_engine``, the engine that the user's file imports is tried first, then the one
    of ``config``, then any that an error points to. The config returned names the one that worked.

    Raises ``ConfigError`` before anything runs, ``PipelineError`` if the transformation fails
    and ``EngineError`` if the engine does.
    """
    frame = load_frame(base_dir / config.input, base_dir)
    if frame.is_empty():
        raise ConfigError(f"{shown_path(base_dir / config.input, base_dir)} has no rows")
    with import_path(base_dir):
        transform = _transform(config, base_dir)
        engines: list[str] = [config.engine]
        imported = _imported_engine(transform) if guess_engine else None
        if imported and imported != config.engine:
            engines.insert(0, imported)
        failures: dict[str, PipelineError] = {}
        for name in engines:  # grows when an error points to another one
            try:
                with closing(_engine(name, guessed=name != config.engine)) as engine:
                    engine.check_input(frame)
                    pipeline = _Pipeline(transform, engine, base_dir, include_error_messages=False)
                    first = _clean_output(pipeline, frame, "on clean input")
                    second = _clean_output(pipeline, frame, "when run again on the same input")
                return config.model_copy(update={"engine": name}), frame, first, second
            except PipelineError as error:
                failures[name] = error
                if guess_engine and error.engine and error.engine not in engines:
                    engines.append(error.engine)
    if len(failures) == 1:
        raise failures[config.engine]
    # Any of the guesses can be wrong, so any of the errors can be the one that matters.
    raise PipelineError("; ".join(f"With {name}: {error}" for name, error in failures.items()))


def _transform(pipeline: PipelineConfig, base_dir: Path) -> Callable[..., Any]:
    if is_query(pipeline.callable):
        return load_query(pipeline, base_dir)
    return load_callable(pipeline.callable, base_dir)


def _engine(name: str, *, guessed: bool) -> Engine:
    try:
        return get_engine(name)
    except ConfigError as error:
        if guessed:
            raise ConfigError(f"your function uses {name}, which {error.message}") from error
        raise


def _imported_engine(transform: Callable[..., Any]) -> str | None:
    """The engine of the one dataframe library that the user's file imports."""
    known = getattr(inspect.unwrap(transform), "__globals__", {})
    used = {v.__name__.partition(".")[0] for v in known.values() if inspect.ismodule(v)}
    used = {"spark" if name == "pyspark" else name for name in used} & set(_ONLY_IN)
    return used.pop() if len(used) == 1 else None


def _clean_output(pipeline: _Pipeline, frame: pl.DataFrame, when: str) -> pl.DataFrame:
    output = pipeline.run(frame)
    if isinstance(output, BadReturnError):
        raise PipelineError(str(output)) from output  # our own text, about types and names
    if isinstance(output, BaseException):
        failure = pipeline.describe(output)
        where = f" at {failure.location}" if failure.location else ""
        engine = pipeline.meant_for(output)
        hint = f". It gets one {pipeline.engine.name} dataframe, not a file, and must return one"
        if pipeline.engine.name == "duckdb":
            hint = f": {failure.message}" if failure.message else ""
            snowflake = getattr(pipeline.transform, "dialect", None) == "snowflake"
            ran_as = "DuckDB ran the query, translated from Snowflake's SQL"
            hint += f". {ran_as if snowflake else NOT_DUCKDB}"
        raise PipelineError(
            f"the transformation fails {when}: {failure.exception_type}{where}"
            f"{'' if engine else hint}",
            engine,
        ) from output
    return output


@dataclass(frozen=True)
class _Pipeline:
    """The user's transformation, with its failures caught and described."""

    transform: Callable[..., Any]
    engine: Engine
    base_dir: Path
    include_error_messages: bool

    def run(self, frame: pl.DataFrame) -> pl.DataFrame | BaseException:
        """Return the output, or whatever the user's code raised.

        Raises ``EngineError`` if the engine failed, which says nothing about their code.
        """
        try:
            native = self.engine.to_native(frame)
        except KeyboardInterrupt:
            raise
        except BaseException as error:
            # The engine's own reason and a ConfigError's text, which names the column, are
            # safe to show. Any other text could quote data.
            named = error.message if isinstance(error, ConfigError) else type(error).__name__
            why = self.engine.problem() or named
            raise EngineError(
                f"the input could not be given to {self.engine.name} ({why})"
            ) from error
        try:
            # Converting is included because lazy engines run the user's code only then.
            return self.engine.to_polars(self.transform(native))
        except KeyboardInterrupt:
            raise
        except BaseException as error:  # sys.exit() and Polars panics are not Exceptions
            if problem := self.engine.problem():
                raise EngineError(problem) from error
            return error

    def describe(self, error: BaseException) -> PipelineFailure:
        return PipelineFailure(
            exception_type=type(error).__name__,
            location=self._location(error),
            # Our own text names columns and types, and says what to return instead.
            message=str(error)
            if self.include_error_messages or isinstance(error, BadReturnError)
            else self.engine.explain(error),
        )

    def meant_for(self, error: BaseException) -> str | None:
        """The other engine that the user's code seems to be written for, if it failed for that."""
        if isinstance(error, BadReturnError):
            return None
        if isinstance(error, AttributeError):
            for engine, methods in _ONLY_IN.items():
                if engine != self.engine.name and error.name in methods:
                    return engine
        imported = _imported_engine(self.transform)
        return imported if imported != self.engine.name else None

    def _location(self, error: BaseException) -> str | None:
        """Find the last line of the user's own code that led to the error."""
        if isinstance(self.transform, Query):
            return self.transform.file
        code = getattr(inspect.unwrap(self.transform), "__code__", None)
        own_file = Path(code.co_filename).resolve() if code else None
        for entry in reversed(traceback.extract_tb(error.__traceback__)):
            file = Path(entry.filename).resolve()
            in_project = file.is_relative_to(self.base_dir) and "site-packages" not in file.parts
            # Compiled code, such as pandas's, names files that are not there.
            if (in_project and file.is_file()) or file == own_file:
                return f"{shown_path(file, self.base_dir)}:{entry.lineno}"
        if code and own_file:  # a bad return raises in our code, so point at the function
            return f"{shown_path(own_file, self.base_dir)}:{code.co_firstlineno}"
        return None


def _check_scenarios_fit(config: Config, frame: pl.DataFrame) -> None:
    for i, scenario in enumerate(config.scenarios):
        try:
            scenario.check_input(frame)
        except ConfigError as error:
            raise ConfigError(error.message, f"scenarios[{i}]") from error.__cause__


def _run_baseline(
    pipeline: _Pipeline,
    assertions: Iterable[Assertion],
    frame: pl.DataFrame,
    wrong_rows: Collected | None,
) -> tuple[BaselineResult, pl.DataFrame | None]:
    """Run on clean input. The output is None if it cannot serve as a baseline."""

    def crashed(error: BaseException, problem: str) -> tuple[BaselineResult, None]:
        result = BaselineResult(
            status=Status.FAILED,
            rows_in=frame.height,
            rows_out=None,
            pipeline_failure=pipeline.describe(error),
            problem=problem,
        )
        return result, None

    try:
        output = pipeline.run(frame)
        if isinstance(output, BaseException):
            problem = "the transformation fails on clean input"
            if engine := pipeline.meant_for(output):
                problem += f"; it seems to use {engine}, so try engine: {engine}"
            return crashed(output, problem)

        # Without a second run, a random transformation would be blamed on the first fault.
        second = output
        if any(isinstance(assertion, MatchesBaseline) for assertion in assertions):
            rerun = pipeline.run(frame)
            if isinstance(rerun, BaseException):
                return crashed(rerun, "the transformation fails when run again on the same input")
            second = rerun
    except EngineError as error:
        result = BaselineResult(
            status=Status.ERROR, rows_in=frame.height, rows_out=None, problem=str(error)
        )
        return result, None

    # The baseline must satisfy every check, including those limited to some scenarios.
    checks = [
        _check(
            # Nothing can be compared with an unusable baseline, so here this check always blocks.
            assertion.model_copy(update={"blocking": True}),
            second,
            output,
            assertion.evaluate_baseline,
        )
        if isinstance(assertion, MatchesBaseline)
        else _check(assertion, second, output)
        for assertion in assertions
    ]
    if wrong_rows is not None:
        places = zip(range(len(checks)), assertions, checks, strict=True)
        _collect(wrong_rows, None, places, second, output)
    status = _worst(check.status for check in checks)
    usable = status not in (Status.FAILED, Status.ERROR)
    result = BaselineResult(
        status=status,
        rows_in=frame.height,
        rows_out=output.height,
        assertions=checks,
        problem=_BASELINE_PROBLEMS.get(status),
    )
    return result, output if usable else None


def _run_scenario(
    pipeline: _Pipeline,
    scenario: Scenario,
    config: Config,
    frame: pl.DataFrame,
    clean_output: pl.DataFrame,
    observe_drift: Callable[[pl.DataFrame], list[DriftObservation]],
    wrong_rows: Collected | None,
) -> ScenarioResult:
    facts: dict[str, Any] = {
        "id": scenario.id,
        "type": scenario.type,
        "expect": scenario.expect,
        "settings": scenario.model_dump(
            mode="json", exclude={"type", "id", "expect"}, exclude_none=True
        ),
        "rows_before": frame.height,
    }
    try:
        injection = scenario.apply(frame, scenario_rng(config.run.seed, scenario.id))
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        return ScenarioResult(
            **facts,
            status=Status.ERROR,
            reason=f"pipefault could not inject this fault ({type(error).__name__})",
        )
    facts |= {
        "rows_after": injection.frame.height,
        "rows_affected": injection.rows_affected,
        "columns_affected": list(injection.columns_affected),
        "summary": injection.summary,
        "drift": observe_drift(injection.frame),
    }

    try:
        output = pipeline.run(injection.frame)
    except EngineError as error:
        return ScenarioResult(**facts, status=Status.ERROR, reason=str(error))
    if isinstance(output, BaseException):
        failure = pipeline.describe(output)
        rejected = (
            scenario.expect == "rejection"
            and not pipeline.engine.is_breakdown(output)
            and _is_rejection(output, scenario.error)
        )
        if rejected:
            reason = f"rejected the faulted input with {failure.exception_type}, as expected"
        elif scenario.expect == "rejection":
            wanted = scenario.error or "a deliberate error"
            reason = f"raised {failure.exception_type}, but {wanted} was expected"
        else:
            reason = f"the transformation raised {failure.exception_type}"
        return ScenarioResult(
            **facts,
            status=Status.PASSED if rejected else Status.FAILED,
            reason=reason,
            pipeline_failure=failure,
        )

    facts["rows_out"] = output.height
    if scenario.expect == "rejection":
        return ScenarioResult(
            **facts,
            status=Status.FAILED,
            reason="accepted faulted input that it was expected to reject",
        )
    assertions = [a for a in config.assertions if a.applies_to(scenario)]
    checks = [_check(assertion, output, clean_output) for assertion in assertions]
    if wrong_rows is not None:
        places = zip(range(len(checks)), assertions, checks, strict=True)
        _collect(wrong_rows, scenario.id, places, output, clean_output)
    status, reason = _worst(check.status for check in checks), _count_checks(checks)
    if status not in (Status.FAILED, Status.ERROR):
        compared = _unchecked_change(config.assertions, checks, output, clean_output)
        if compared:
            reason += _changed_reason(compared[1])
            if wrong_rows is not None:
                _collect(wrong_rows, scenario.id, [(None, *compared)], output, clean_output)
    return ScenarioResult(**facts, status=status, reason=reason, assertions=checks)


def _unchecked_change(
    assertions: Iterable[Assertion],
    checks: Iterable[AssertionResult],
    output: pl.DataFrame,
    clean_output: pl.DataFrame,
) -> tuple[Assertion, AssertionResult] | None:
    """Compare the output with the clean one, if no check did.

    Needs a ``matches_baseline`` in the suite: it knows the keys, and its second clean run
    has shown that a difference comes from the fault. The strictest one is used, because a loose
    tolerance was meant for the scenarios it names.
    """
    compare = min(
        (a for a in assertions if isinstance(a, MatchesBaseline)),
        key=lambda a: (a.relative_tolerance, a.absolute_tolerance),
        default=None,
    )
    if compare is None or any(check.type == compare.type for check in checks):
        return None
    return compare, _check(compare, output, clean_output)


def _changed_reason(result: AssertionResult) -> str:
    if result.status is Status.ERROR:
        return "; the output could not be compared with the clean run"
    if result.status in (Status.FAILED, Status.WARNING):
        return f"; the output differs from the clean run: {result.message}"
    return ""


def _is_rejection(error: BaseException, wanted: str | None) -> bool:
    if not isinstance(error, Exception) or isinstance(error, _NEVER_A_REJECTION):
        return False
    return wanted is None or any(cls.__name__ == wanted for cls in type(error).__mro__)


def _check(
    assertion: Assertion,
    output: pl.DataFrame,
    baseline: pl.DataFrame,
    evaluate: Callable[[pl.DataFrame, pl.DataFrame], CheckOutcome] | None = None,
) -> AssertionResult:
    evaluate = evaluate or assertion.evaluate
    try:
        outcome = evaluate(output, baseline)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions
        return AssertionResult(
            name=assertion.name,
            type=assertion.type,
            status=Status.ERROR,
            blocking=assertion.blocking,
            message=f"this check could not run ({type(error).__name__})",
        )
    status = Status(outcome.state)
    if status is Status.FAILED and not assertion.blocking:
        status = Status.WARNING
    return AssertionResult(
        name=assertion.name,
        type=assertion.type,
        status=status,
        blocking=assertion.blocking,
        message=outcome.message,
        details=outcome.details,
    )


def _collect(
    wrong_rows: Collected,
    scenario_id: str | None,
    checks: Iterable[tuple[int | None, Assertion, AssertionResult]],
    output: pl.DataFrame,
    clean_output: pl.DataFrame,
) -> None:
    for position, assertion, check in checks:
        if check.status not in (Status.FAILED, Status.WARNING):
            continue
        try:
            found = assertion.wrong_rows(output, clean_output, _WRONG_ROWS_LIMIT)
        except KeyboardInterrupt:
            raise
        except BaseException:  # Polars panics are not Exceptions
            found = None  # the check has already said what is wrong, and that must stand
        if found is None:
            continue
        if scenario_id is None and isinstance(assertion, MatchesBaseline):
            # Two runs on the clean input were compared, so no fault was involved.
            found = replace(found, columns=[*found.columns[:-2], "first run", "second run"])
        wrong_rows[scenario_id, position] = found


def _worst(statuses: Iterable[Status]) -> Status:
    """The first of error, failed, warning, passed, skipped. Nothing at all is skipped."""
    return min(statuses, key=_SEVERITY.index, default=Status.SKIPPED)


def _count_checks(checks: list[AssertionResult]) -> str:
    total = f"{len(checks)} check{'s' if len(checks) != 1 else ''}"
    counts = [
        f"{count} {status.value}"
        for status in _SEVERITY
        if (count := sum(check.status is status for check in checks))
    ]
    return f"{total}: {', '.join(counts)}"


def _suite_status(
    baseline: BaselineResult,
    usable: bool,
    scenarios: list[ScenarioResult],
    drift: list[Status],
    error: str | None,
) -> SuiteStatus:
    if baseline.status is Status.FAILED:
        return SuiteStatus.BASELINE_INVALID
    if error is not None or not usable or Status.ERROR in drift:
        return SuiteStatus.ERROR
    status = _worst(scenario.status for scenario in scenarios)
    if status is not Status.ERROR and baseline.status is Status.WARNING:
        status = _worst([status, Status.WARNING])
    # A drift pass or skip says nothing about the pipeline, so it cannot change the result.
    status = _worst([status, *(s for s in drift if s in (Status.FAILED, Status.WARNING))])
    return SuiteStatus(status.value)


def _input_info(path: Path, base_dir: Path, frame: pl.DataFrame) -> InputInfo:
    return InputInfo(
        path=shown_path(path, base_dir),
        sha256=file_sha256(path),
        rows=frame.height,
        columns=frame.width,
    )


def _changed(path: Path, before: InputInfo) -> bool:
    return not path.is_file() or file_sha256(path) != before.sha256
