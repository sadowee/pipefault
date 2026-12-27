"""Who gets the blame, and what counts as a pass (design section 4.4)."""

import json
import sys
from collections.abc import Callable

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.conftest import CHECKS, ORDERS, MakeProject, Project

from pipefault import runner
from pipefault.assertions.base import CheckOutcome, WrongRows
from pipefault.assertions.baseline import MatchesBaseline
from pipefault.config import PipelineConfig, load_config
from pipefault.engines.polars import PolarsEngine
from pipefault.errors import ConfigError, PipelineError
from pipefault.loading import import_path
from pipefault.models import ScenarioResult, Status, SuiteReport, SuiteStatus
from pipefault.runner import Collected, run_clean_twice, run_suite

UNIQUE_ORDERS = """
  - type: unique
    columns: [order_id]
"""
REJECT = "  - {type: duplicate_rows, fraction: 0.05, expect: rejection}"
CRASH_ON_FAULT = "if df.height > 100:\n    raise ValueError('SECRET-7')\nreturn df"


def run(project: Project, *, include_error_messages: bool = False) -> SuiteReport:
    return run_suite(load_config(project.config), include_error_messages=include_error_messages)


def only(report: SuiteReport) -> ScenarioResult:
    (scenario,) = report.scenarios
    return scenario


def test_a_pipeline_that_holds_its_contract_passes(make_project: MakeProject) -> None:
    project = make_project(
        "return df.unique('order_id', maintain_order=True)", assertions=UNIQUE_ORDERS
    )

    report = run(project)

    assert report.status == SuiteStatus.PASSED
    assert report.exit_code == 0
    scenario = only(report)
    assert scenario.status == Status.PASSED
    assert (scenario.rows_before, scenario.rows_after, scenario.rows_out) == (100, 105, 100)
    assert scenario.rows_affected == 5
    assert scenario.settings == {"fraction": 0.05}
    assert report.input.path == "orders.parquet"
    assert set(report.versions) == {"pipefault", "python", "numpy", "polars"}


def test_a_broken_contract_fails(make_project: MakeProject) -> None:
    report = run(make_project(assertions=UNIQUE_ORDERS))

    assert report.baseline.status == Status.PASSED
    assert only(report).status == Status.FAILED
    assert (report.status, report.exit_code) == (SuiteStatus.FAILED, 1)


def test_a_non_blocking_failure_is_a_warning(make_project: MakeProject) -> None:
    report = run(make_project(assertions=UNIQUE_ORDERS + "    blocking: false\n"))

    assert only(report).assertions[0].status == Status.WARNING
    assert (report.status, report.exit_code) == (SuiteStatus.WARNING, 0)


def test_checking_nothing_is_not_passing(make_project: MakeProject) -> None:
    report = run(make_project("return df.head(0)"))

    assert only(report).assertions[0].status == Status.SKIPPED
    assert only(report).status == Status.SKIPPED
    assert (report.status, report.exit_code) == (SuiteStatus.SKIPPED, 0)


COMPARE = "  - {type: matches_baseline, keys: [order_id]}\n"
LOST_AMOUNTS = """  - {type: shuffle_rows}
  - {type: null_spike, columns: [amount], fraction: 0.2}"""
FILL = "return df.with_columns(pl.col('amount').fill_null(-1))"
CHANGED = "; the output differs from the clean run: values differ in amount (20 rows)"


def test_a_pass_says_when_the_output_changed(make_project: MakeProject) -> None:
    report = run(make_project(FILL, scenarios=LOST_AMOUNTS, assertions=CHECKS + COMPARE))

    shuffled, lost = report.scenarios
    assert shuffled.reason == "2 checks: 2 passed"
    assert lost.reason == "1 check: 1 passed" + CHANGED
    assert lost.status == Status.PASSED
    assert len(lost.assertions) == 1
    assert (report.status, report.exit_code) == (SuiteStatus.PASSED, 0)


def test_a_pass_with_unchanged_output_says_nothing_more(make_project: MakeProject) -> None:
    project = make_project(
        "return df.select('order_id', 'customer_id')",
        scenarios=LOST_AMOUNTS,
        assertions=CHECKS + COMPARE,
    )

    assert run(project).scenarios[1].reason == "1 check: 1 passed"


@pytest.mark.parametrize(
    ("transform", "check", "status", "reason"),
    [
        (
            FILL,
            "{type: numeric_range, column: amount, min: 0, blocking: false}",
            Status.WARNING,
            "1 check: 1 warning" + CHANGED,
        ),
        (
            FILL,
            "{type: numeric_range, column: amount, min: 0}",
            Status.FAILED,
            "1 check: 1 failed",
        ),
        (
            "return df.filter(pl.lit(df['amount'].null_count() == 0))",
            "{type: not_null, columns: [customer_id]}",
            Status.SKIPPED,
            "1 check: 1 skipped; the output differs from the clean run: 100 missing key(s)",
        ),
    ],
    ids=["warning", "failed", "skipped"],
)
def test_changed_output_is_mentioned_unless_a_check_failed(
    make_project: MakeProject, transform: str, check: str, status: Status, reason: str
) -> None:
    project = make_project(
        transform, scenarios=LOST_AMOUNTS, assertions=f"\n  - {check}\n{COMPARE}"
    )

    lost = run(project).scenarios[1]

    assert (lost.status, lost.reason) == (status, reason)


def test_a_tolerance_the_user_chose_is_not_second_guessed(make_project: MakeProject) -> None:
    compare = """
  - {type: matches_baseline, keys: [order_id]}
  - {type: matches_baseline, keys: [order_id], scenarios: [null_spike], absolute_tolerance: 1000}
"""
    report = run(make_project(FILL, scenarios=LOST_AMOUNTS, assertions=compare))

    assert report.scenarios[1].reason == "1 check: 1 passed"


def test_a_tolerance_meant_for_one_scenario_does_not_hide_changes_in_others(
    make_project: MakeProject,
) -> None:
    compare = """
  - {type: not_null, columns: [order_id]}
  - {type: matches_baseline, keys: [order_id], scenarios: [shuffle_rows], absolute_tolerance: 1000}
  - {type: matches_baseline, keys: [order_id], scenarios: [shuffle_rows]}
"""
    report = run(make_project(FILL, scenarios=LOST_AMOUNTS, assertions=compare))

    assert report.scenarios[1].reason == "1 check: 1 passed" + CHANGED


def test_a_comparison_that_crashes_is_admitted(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    compare = MatchesBaseline.evaluate

    def crash_on_filled_values(
        self: MatchesBaseline, output: pl.DataFrame, baseline: pl.DataFrame
    ) -> CheckOutcome:
        if output["amount"].min() == -1:
            raise RuntimeError("SECRET-7")
        return compare(self, output, baseline)

    monkeypatch.setattr(MatchesBaseline, "evaluate", crash_on_filled_values)
    lost = run(make_project(FILL, scenarios=LOST_AMOUNTS, assertions=CHECKS + COMPARE)).scenarios[1]

    assert lost.status == Status.PASSED
    assert lost.reason == "1 check: 1 passed; the output could not be compared with the clean run"


def test_a_crash_under_a_fault_is_a_failure(make_project: MakeProject) -> None:
    project = make_project(CRASH_ON_FAULT)

    report = run(project)

    failure = only(report).pipeline_failure
    assert (report.status, report.exit_code) == (SuiteStatus.FAILED, 1)
    assert failure is not None
    assert failure.exception_type == "ValueError"
    assert failure.location == f"{project.module}.py:8"


def test_error_messages_are_left_out_unless_asked_for(make_project: MakeProject) -> None:
    project = make_project(CRASH_ON_FAULT)

    assert "SECRET-7" not in run(project).model_dump_json()
    assert "SECRET-7" in run(project, include_error_messages=True).model_dump_json()


@pytest.mark.parametrize(
    "crash", ["import sys; sys.exit(0)", "raise pl.exceptions.PanicException('x')"]
)
def test_exits_and_panics_are_crashes(make_project: MakeProject, crash: str) -> None:
    """Neither is an ``Exception``, so a careless handler would let them end the run."""
    report = run(make_project(f"if df.height > 100:\n    {crash}\nreturn df"))

    assert only(report).status == Status.FAILED
    assert report.exit_code == 1


@pytest.mark.parametrize("value", ["None", "df.lazy()", "42"])
def test_a_bad_return_is_a_failure(make_project: MakeProject, value: str) -> None:
    report = run(make_project(f"return df if df.height == 100 else {value}"))

    failure = only(report).pipeline_failure
    assert only(report).status == Status.FAILED
    assert failure is not None
    assert failure.exception_type == "BadReturnError"
    assert failure.message is not None  # our own text, so it needs no permission


def test_an_expected_rejection_passes(make_project: MakeProject) -> None:
    report = run(make_project(CRASH_ON_FAULT, scenarios=REJECT))

    assert only(report).status == Status.PASSED
    assert "ValueError" in only(report).reason
    assert only(report).assertions == []


def test_accepting_input_that_should_be_rejected_fails(make_project: MakeProject) -> None:
    report = run(make_project(scenarios=REJECT))

    assert only(report).status == Status.FAILED
    assert report.exit_code == 1


@pytest.mark.parametrize(
    "crash",
    [
        "import no_such_module_here",
        "raise MemoryError",
        "raise RecursionError",
        "raise SystemExit",
        "return None",
    ],
)
def test_some_crashes_are_never_a_rejection(make_project: MakeProject, crash: str) -> None:
    report = run(make_project(f"if df.height > 100:\n    {crash}\nreturn df", scenarios=REJECT))

    assert only(report).status == Status.FAILED


@pytest.mark.parametrize(
    ("error", "status"),
    [("ValueError", Status.PASSED), ("Exception", Status.PASSED), ("KeyError", Status.FAILED)],
)
def test_a_named_rejection(make_project: MakeProject, error: str, status: Status) -> None:
    scenario = REJECT.replace("}", f", error: {error}}}")

    assert only(run(make_project(CRASH_ON_FAULT, scenarios=scenario))).status == status


@pytest.mark.parametrize(
    "transform",
    [
        "raise ValueError('always')",
        "return None",
        "return df.with_columns(customer_id=pl.lit(None))",
        "return df.drop('customer_id')",
    ],
)
def test_a_pipeline_that_fails_on_clean_input(make_project: MakeProject, transform: str) -> None:
    report = run(make_project(transform))

    assert (report.status, report.exit_code) == (SuiteStatus.BASELINE_INVALID, 3)
    assert report.scenarios == []
    assert report.not_run == ["duplicate_rows"]


def test_a_non_blocking_baseline_failure_does_not_stop_the_run(make_project: MakeProject) -> None:
    checks = UNIQUE_ORDERS + "    blocking: false\n"

    report = run(make_project("return df.with_columns(order_id=1)", assertions=checks))

    assert report.baseline.status == Status.WARNING
    assert len(report.scenarios) == 1
    assert report.exit_code == 0


def test_the_baseline_faces_checks_limited_to_other_scenarios(make_project: MakeProject) -> None:
    checks = "\n  - {type: unique, columns: [customer_id], scenarios: [duplicate_rows]}\n"

    assert run(make_project(assertions=checks)).status == SuiteStatus.BASELINE_INVALID


@pytest.mark.parametrize("blocking", ["true", "false"])
def test_a_transform_that_is_not_deterministic(make_project: MakeProject, blocking: str) -> None:
    """Without a second clean run, the fault would get the blame."""
    checks = f"\n  - {{type: matches_baseline, keys: [order_id], blocking: {blocking}}}\n"

    report = run(make_project("return df.with_columns(n=len(calls))", assertions=checks))

    assert report.status == SuiteStatus.BASELINE_INVALID
    assert "identical input" in report.baseline.assertions[0].message


def test_in_place_edits_do_not_leak_between_scenarios(make_project: MakeProject) -> None:
    project = make_project(
        "df[0, 'amount'] = df[0, 'amount'] + 1000\nreturn df.unique('order_id')",
        assertions="\n  - {type: matches_baseline, keys: [order_id]}\n",
    )

    assert run(project).status == SuiteStatus.PASSED


def test_editing_a_returned_frame_later_does_not_change_the_baseline(
    make_project: MakeProject,
) -> None:
    transform = """
        previous = globals().get('previous')
        if previous is not None:
            previous[0, 'amount'] = -1.0
        result = df.unique('order_id', maintain_order=True)
        globals()['previous'] = result
        return result
    """
    checks = "\n  - {type: matches_baseline, keys: [order_id]}\n"

    assert run(make_project(transform, assertions=checks)).status == SuiteStatus.PASSED


def test_input_changed_during_the_run_is_an_error(make_project: MakeProject) -> None:
    project = make_project()
    module = project.root / f"{project.module}.py"
    module.write_text(
        module.read_text().replace(
            "    return df", f"    df.head(1).write_parquet({str(project.data)!r})\n    return df"
        )
    )

    report = run(project)

    assert (report.status, report.exit_code) == (SuiteStatus.ERROR, 4)
    assert "changed during the run" in (report.error or "")


@pytest.mark.parametrize("error", [RuntimeError, pl.exceptions.PanicException])
def test_a_check_that_crashes_is_our_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    from pipefault.assertions.builtins import NotNull

    def crash(*_: object) -> None:
        raise error("SECRET-7")

    monkeypatch.setattr(NotNull, "evaluate", crash)
    report = run(make_project())

    assert (report.status, report.exit_code) == (SuiteStatus.ERROR, 4)
    assert "SECRET-7" not in report.model_dump_json()
    assert "could not run" in (report.baseline.problem or "")


@pytest.mark.parametrize("error", [RuntimeError, pl.exceptions.PanicException])
def test_a_fault_that_crashes_is_our_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    from pipefault.scenarios.duplicates import DuplicateRows

    def crash(*_: object) -> None:
        raise error("x")

    monkeypatch.setattr(DuplicateRows, "apply", crash)
    report = run(make_project())

    assert only(report).status == Status.ERROR
    assert report.exit_code == 4


def test_a_fault_that_does_not_fit_the_input_is_a_config_error(make_project: MakeProject) -> None:
    project = make_project(scenarios="  - {type: null_spike, columns: [nope], fraction: 0.1}")

    with pytest.raises(ConfigError, match="'nope'") as caught:
        run(project)

    assert caught.value.path == "scenarios[0]"


def outside_run_block(report: SuiteReport) -> dict[str, object]:
    data: dict[str, object] = json.loads(report.model_dump_json())
    del data["run"]
    return data


def test_the_same_run_twice_gives_the_same_report(make_project: MakeProject) -> None:
    project = make_project(assertions=UNIQUE_ORDERS)

    first, second = run(project), run(project)

    assert first.run.id != second.run.id
    assert outside_run_block(first) == outside_run_block(second)


def test_other_scenarios_do_not_change_what_a_scenario_injects(make_project: MakeProject) -> None:
    duplicate = "  - {type: duplicate_rows, fraction: 0.05}"
    nulls = "  - {type: null_spike, columns: [amount], fraction: 0.2}"

    def last_input(scenarios: str) -> pl.DataFrame:
        project = make_project(
            "df.write_parquet(__file__ + '.input')\nreturn df", scenarios=scenarios
        )
        run(project)
        return pl.read_parquet(project.root / f"{project.module}.py.input")

    alone = last_input(duplicate)

    assert alone.height == 105
    assert_frame_equal(last_input(f"{nulls}\n{duplicate}"), alone)


def test_the_input_file_is_never_modified(make_project: MakeProject) -> None:
    project = make_project()
    before = project.data.read_bytes()

    run(project)

    assert project.data.read_bytes() == before
    assert pl.read_parquet(project.data).equals(ORDERS)


def test_a_transform_that_fails_on_its_second_clean_run(make_project: MakeProject) -> None:
    checks = "\n  - {type: matches_baseline, keys: [order_id]}\n"

    report = run(
        make_project("if len(calls) == 2:\n    raise OSError\nreturn df", assertions=checks)
    )

    assert report.status == SuiteStatus.BASELINE_INVALID
    assert "run again" in (report.baseline.problem or "")


def test_a_warning_on_clean_input_alone_still_shows(make_project: MakeProject) -> None:
    project = make_project(
        "return df.with_columns(order_id=1) if df.height == 100 else df.unique('order_id')",
        assertions=UNIQUE_ORDERS + "    blocking: false\n",
    )

    report = run(project)

    assert only(report).status == Status.PASSED
    assert report.status == SuiteStatus.WARNING


def test_an_error_outranks_a_failure(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipefault.scenarios.null_spike import NullSpike

    def crash(*_: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(NullSpike, "apply", crash)
    scenarios = (
        "  - {type: duplicate_rows, fraction: 0.05}\n"
        "  - {type: null_spike, columns: [amount], fraction: 0.1}"
    )

    report = run(make_project(scenarios=scenarios, assertions=UNIQUE_ORDERS))

    assert [s.status for s in report.scenarios] == [Status.FAILED, Status.ERROR]
    assert report.exit_code == 4


def test_no_path_outside_the_project_is_reported(make_project: MakeProject) -> None:
    project = make_project()
    outside = project.root / "elsewhere.parquet"
    project.data.rename(outside)
    nested = project.root / "nested"
    nested.mkdir()
    config = nested / "pipefault.yaml"
    config.write_text(project.config.read_text().replace("orders.parquet", str(outside)))
    (project.root / f"{project.module}.py").rename(nested / f"{project.module}.py")

    report = run_suite(load_config(config))

    assert report.input.path == "elsewhere.parquet"
    assert str(project.root) not in report.model_dump_json()


def test_a_crash_inside_a_library_points_at_the_users_line(make_project: MakeProject) -> None:
    """A virtual environment often sits inside the project."""
    project = make_project("from site_library import crash\nif df.height > 100: crash()\nreturn df")
    library = project.root / ".venv" / "site-packages"
    library.mkdir(parents=True)
    (library / "site_library.py").write_text("def crash():\n    raise ValueError\n")

    with import_path(library):
        failure = only(run(project)).pipeline_failure

    assert failure is not None
    assert failure.location == f"{project.module}.py:8"


def test_a_fault_that_changes_a_type_is_a_finding(make_project: MakeProject) -> None:
    """A check that cannot compare the new type must fail, not break down."""
    cast = "  - {type: cast_column, column: amount, to: String}"
    checks = "\n  - {type: numeric_range, column: amount, min: 0}\n"

    report = run(make_project(scenarios=cast, assertions=checks))

    assert only(report).assertions[0].status == Status.FAILED
    assert report.exit_code == 1


def test_only_a_row_count_notices_an_empty_batch(make_project: MakeProject) -> None:
    scenario, minimum = "  - {type: empty_batch}", "  - {type: row_count, min: 1}\n"

    unnoticed = run(make_project(scenarios=scenario))
    noticed = run(make_project(scenarios=scenario, assertions=CHECKS + minimum))

    assert (unnoticed.status, noticed.status) == (SuiteStatus.SKIPPED, SuiteStatus.FAILED)


class FakeEngine(PolarsEngine):
    """An engine that can fail by itself, as Spark can. It runs Polars."""

    versions = {"fake": "1.0"}  # noqa: RUF012 - never changed

    def __init__(
        self,
        refuses: Callable[[pl.DataFrame], Exception | None] = lambda _: None,
        problem: str | None = None,
        breakdown: bool = False,
    ) -> None:
        self.refuses, self.broken = refuses, problem
        self.breakdown, self.closed = breakdown, 0
        self.checked: list[tuple[int, list[str]]] = []

    def check_input(self, frame: pl.DataFrame) -> None:
        self.checked.append((frame.height, list(sys.modules)))

    def problem(self) -> str | None:
        return self.broken

    def close(self) -> None:
        self.closed += 1

    def is_breakdown(self, error: BaseException) -> bool:  # noqa: ARG002
        return self.breakdown

    def to_native(self, frame: pl.DataFrame) -> pl.DataFrame:
        if error := self.refuses(frame):
            raise error
        return super().to_native(frame)


def use(monkeypatch: pytest.MonkeyPatch, engine: FakeEngine) -> FakeEngine:
    monkeypatch.setattr(runner, "get_engine", lambda _: engine)
    return engine


def test_the_engine_is_made_before_the_users_module_is_loaded(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project()
    loaded_already: list[bool] = []

    def make(_: str) -> FakeEngine:
        loaded_already.append(project.module in sys.modules)
        return FakeEngine()

    monkeypatch.setattr(runner, "get_engine", make)
    run(project)

    assert loaded_already == [False]


def test_the_engine_checks_the_input_once_the_module_is_loaded(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project()
    engine = use(monkeypatch, FakeEngine())

    run(project)

    ((rows, modules),) = engine.checked
    assert rows == 100
    assert project.module in modules


def test_an_input_the_engine_cannot_take_is_a_config_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise ConfigError("column 'amount' is unwelcome", "pipeline.input")

    monkeypatch.setattr(FakeEngine, "check_input", refuse)
    use(monkeypatch, FakeEngine())

    with pytest.raises(ConfigError, match="unwelcome"):
        run(make_project())


def test_the_report_names_the_engines_versions(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeEngine())

    assert run(make_project()).versions["fake"] == "1.0"


def test_clean_input_the_engine_cannot_take_is_our_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeEngine(lambda _: RuntimeError("SECRET-7")))

    report = run(make_project(), include_error_messages=True)

    assert (report.status, report.exit_code) == (SuiteStatus.ERROR, 4)
    assert report.baseline.status == Status.ERROR
    assert report.baseline.problem == "the input could not be given to polars (RuntimeError)"
    assert report.not_run == ["duplicate_rows"]
    assert "SECRET-7" not in report.model_dump_json()


@pytest.mark.parametrize(
    ("error", "why"),
    [
        (RuntimeError("SECRET-7"), "RuntimeError"),
        (ConfigError("column 'amount' is unwelcome", "pipeline.input"),
         "column 'amount' is unwelcome"),
    ],
)  # fmt: skip
def test_faulted_input_the_engine_cannot_take_is_our_error(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, error: Exception, why: str
) -> None:
    use(monkeypatch, FakeEngine(lambda frame: error if frame.height > 100 else None))
    scenarios = REJECT + "\n  - {type: shuffle_rows}"

    report = run(make_project(scenarios=scenarios))

    refused, shuffled = report.scenarios
    assert refused.status == Status.ERROR
    assert refused.reason == f"the input could not be given to polars ({why})"
    assert refused.pipeline_failure is None
    assert shuffled.status == Status.PASSED
    assert report.exit_code == 4


def test_a_broken_engine_is_never_a_rejection(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeEngine(problem="the engine stopped"))

    report = run(make_project(CRASH_ON_FAULT, scenarios=REJECT))

    assert (only(report).status, only(report).reason) == (Status.ERROR, "the engine stopped")
    assert only(report).pipeline_failure is None
    assert report.exit_code == 4


@pytest.mark.parametrize(
    "transform",
    [
        "raise ValueError",
        "return None",
        "if len(calls) == 2:\n    raise ValueError\nreturn df",
    ],
    ids=["raises", "bad-return", "second-run"],
)
def test_a_broken_engine_is_not_blamed_on_the_pipeline_on_clean_input(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, transform: str
) -> None:
    use(monkeypatch, FakeEngine(problem="the engine stopped"))
    compare = "\n  - {type: matches_baseline, keys: [order_id]}\n"

    report = run(make_project(transform, assertions=compare))

    assert (report.status, report.exit_code) == (SuiteStatus.ERROR, 4)
    assert report.baseline.problem == "the engine stopped"
    assert report.baseline.pipeline_failure is None


def test_a_breakdown_fails_the_scenario_and_is_never_a_rejection(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, FakeEngine(breakdown=True))

    report = run(make_project(CRASH_ON_FAULT, scenarios=REJECT))

    assert only(report).status == Status.FAILED
    assert "a deliberate error was expected" in only(report).reason


@pytest.mark.parametrize("fails", ["nothing", "module", "check"])
def test_the_engine_is_closed_however_the_run_ends(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    engine = use(monkeypatch, FakeEngine())
    project = make_project()
    if fails == "module":
        (project.root / f"{project.module}.py").write_text("raise RuntimeError\n")
    if fails == "check":

        def refuse(*_: object) -> None:
            raise ConfigError("no", "pipeline.input")

        monkeypatch.setattr(FakeEngine, "check_input", refuse)

    if fails == "nothing":
        run(project)
    else:
        with pytest.raises(ConfigError):
            run(project)

    assert engine.closed == 1


def collect(project: Project) -> tuple[SuiteReport, Collected]:
    rows: Collected = {}
    return run_suite(load_config(project.config), wrong_rows=rows), rows


def test_wrong_rows_are_collected_apart_from_the_report(make_project: MakeProject) -> None:
    project = make_project(
        assertions=CHECKS + UNIQUE_ORDERS, scenarios="  - {type: duplicate_rows, fraction: 0.2}"
    )

    report, rows = collect(project)

    assert [check.status for check in only(report).assertions] == ["passed", "failed"]
    [(place, found)] = rows.items()
    assert place == ("duplicate_rows", 1)
    assert (len(found.rows), found.total, found.rows[0][0][1]) == (10, 20, 2)
    assert report.scenarios == run(project).scenarios


def test_wrong_rows_of_a_warning_are_collected(make_project: MakeProject) -> None:
    project = make_project(
        assertions="\n  - {type: unique, columns: [order_id], blocking: false}\n",
        scenarios="  - {type: duplicate_rows, fraction: 0.2}",
    )

    report, rows = collect(project)

    assert only(report).status is Status.WARNING
    assert list(rows) == [("duplicate_rows", 0)]


def test_wrong_rows_of_the_clean_input_are_collected(make_project: MakeProject) -> None:
    frame = ORDERS.with_columns(order_id=pl.lit(7))

    report, rows = collect(make_project(assertions=UNIQUE_ORDERS, frame=frame))

    assert report.status is SuiteStatus.BASELINE_INVALID
    assert rows[None, 0].rows == [[(7, 100)]]


def test_two_clean_runs_are_named_as_such(make_project: MakeProject) -> None:
    project = make_project(
        "return df.head(1).with_columns(amount=pl.lit(float(len(calls))))",
        assertions="\n  - {type: matches_baseline, keys: [order_id]}\n",
    )

    _, rows = collect(project)

    assert rows[None, 0].columns == ["order_id", "column", "first run", "second run"]
    assert rows[None, 0].rows == [[(0, "amount", 1.0, 2.0)]]


@pytest.mark.parametrize("blocking", ["true", "false"], ids=["passed", "warning"])
def test_changed_rows_are_collected_without_a_failure(
    make_project: MakeProject, blocking: str
) -> None:
    lowest = 0 if blocking == "false" else -1
    checks = f"""
  - {{type: numeric_range, column: amount, min: {lowest}, blocking: {blocking}}}
{COMPARE}"""
    project = make_project(FILL, scenarios=LOST_AMOUNTS, assertions=checks)

    report, rows = collect(project)

    assert report.scenarios[1].status == (Status.PASSED if lowest else Status.WARNING)
    found = rows["null_spike", None]
    assert found.columns == ["order_id", "column", "clean", "with fault"]
    assert (len(found.rows), found.total) == (10, 20)
    assert {(line[1], line[3]) for row in found.rows for line in row} == {("amount", -1.0)}
    assert set(rows) == {("null_spike", None)} | ({("null_spike", 0)} if not lowest else set())
    assert report.scenarios == run(project).scenarios


@pytest.mark.parametrize(
    "transform",
    [
        "return df.select('order_id', 'customer_id')",
        "return df.drop('amount') if df['amount'].null_count() else df",
    ],
    ids=["same output", "other columns"],
)
def test_without_changed_rows_none_are_collected(make_project: MakeProject, transform: str) -> None:
    project = make_project(transform, scenarios=LOST_AMOUNTS, assertions=CHECKS + COMPARE)

    report, rows = collect(project)

    assert (report.status, rows) == (SuiteStatus.PASSED, {})


def test_a_crash_while_finding_changed_rows_changes_no_result(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> WrongRows:
        raise pl.exceptions.PanicException

    monkeypatch.setattr(MatchesBaseline, "wrong_rows", crash)

    report, rows = collect(make_project(FILL, scenarios=LOST_AMOUNTS, assertions=CHECKS + COMPARE))

    assert report.scenarios[1].reason == "1 check: 1 passed" + CHANGED
    assert rows == {}


@pytest.mark.parametrize("error", [ValueError, KeyError, pl.exceptions.PanicException])
def test_a_crash_while_finding_rows_changes_no_result(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def crash(*_: object) -> WrongRows:
        raise error

    monkeypatch.setattr("pipefault.assertions.builtins.Unique.wrong_rows", crash)

    report, rows = collect(make_project(assertions=UNIQUE_ORDERS))

    assert (report.status, rows) == (SuiteStatus.FAILED, {})


@pytest.mark.parametrize(
    ("body", "engine"),
    [
        ("return df.groupby('customer_id').sum()", "pandas"),
        ("return df.withColumn('a', 1)", "spark"),
        ("return df.no_such_method()", None),
        ("raise ValueError", None),
    ],
)
def test_a_function_for_another_engine_is_recognised(
    make_project: MakeProject, body: str, engine: str | None
) -> None:
    baseline = run(make_project(body)).baseline

    assert baseline.status is Status.FAILED
    hint = f"; it seems to use {engine}, so try engine: {engine}" if engine else ""
    assert baseline.problem == f"the transformation fails on clean input{hint}"


def pipeline_of(project: Project) -> PipelineConfig:
    return load_config(project.config).config.pipeline


def test_the_clean_input_can_be_run_twice_without_a_suite(make_project: MakeProject) -> None:
    # The first run must not be able to change what the second one gets.
    project = make_project("return df.insert_column(0, pl.lit(len(calls)).alias('run'))")

    _, source, first, second = run_clean_twice(pipeline_of(project), project.root)

    assert_frame_equal(source, ORDERS)
    assert_frame_equal(first.drop("run"), ORDERS)
    assert (first["run"][0], second["run"][0]) == (1, 2)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("raise ValueError('SECRET-7')", "fails on clean input: ValueError at "),
        ("raise SystemExit('SECRET-7')", "fails on clean input: SystemExit at "),
        (
            "if len(calls) == 2:\n    raise ValueError('SECRET-7')\nreturn df",
            "fails when run again on the same input: ValueError at ",
        ),
        ("return df.lazy()", "returned LazyFrame, not polars.DataFrame. Call .collect() on it"),
    ],
)
def test_a_failure_on_clean_input_says_where_and_quotes_nothing(
    make_project: MakeProject, body: str, expected: str
) -> None:
    project = make_project(body)

    with pytest.raises(PipelineError) as caught:
        run_clean_twice(pipeline_of(project), project.root)

    assert expected in str(caught.value)
    assert "SECRET" not in str(caught.value)
