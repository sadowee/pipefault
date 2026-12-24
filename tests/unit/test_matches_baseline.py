from datetime import date
from decimal import Decimal
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError

from pipefault.assertions.base import CheckOutcome
from pipefault.assertions.baseline import MatchesBaseline
from pipefault.scenarios.base import Scenario
from pipefault.scenarios.duplicates import DuplicateRows

INF = float("inf")
NAN = float("nan")


def check(**settings: Any) -> MatchesBaseline:
    return MatchesBaseline(**{"keys": ["id"], **settings})


def table(**columns: list[Any]) -> pl.DataFrame:
    return pl.DataFrame({"id": list(range(len(next(iter(columns.values()))))), **columns})


def floats(*values: float | None) -> pl.DataFrame:
    return pl.DataFrame(
        {"id": range(len(values)), "x": values}, schema={"id": pl.Int64, "x": pl.Float64}
    )


def state(output: pl.DataFrame, baseline: pl.DataFrame, **settings: Any) -> str:
    return check(**settings).evaluate(output, baseline).state


def test_name_type_and_defaults() -> None:
    built = check(keys=["a", "b"])

    assert built.type == "matches_baseline"
    assert built.name == "matches_baseline(a, b)"
    assert built.relative_tolerance == built.absolute_tolerance == 1e-9


@pytest.mark.parametrize(
    "settings",
    [
        {"keys": []},
        {"keys": ["a", "a"]},
        {"relative_tolerance": -1.0},
        {"absolute_tolerance": -1.0},
        {"relative_tolerance": INF},
        {"absolute_tolerance": NAN},
    ],
)
def test_rejects_bad_settings(settings: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        check(**settings)


@pytest.mark.parametrize(
    ("scenario_type", "applies"),
    [("duplicate_rows", True), ("shuffle_rows", True), ("null_spike", False)],
)
def test_default_scope(scenario_type: str, applies: bool) -> None:
    assert check().applies_to(Scenario(type=scenario_type)) is applies


def test_explicit_scope_wins() -> None:
    assert not check(scenarios=["other"]).applies_to(DuplicateRows(fraction=0.5))


def test_row_and_column_order_are_ignored() -> None:
    baseline = table(x=[1, 2, 3], y=["a", "b", "c"])
    output = baseline.reverse().select("y", "x", "id")

    assert state(output, baseline) == "passed"


def test_missing_and_extra_columns_fail_even_when_empty() -> None:
    baseline = table(x=[1]).clear()

    outcome = check().evaluate(baseline.rename({"x": "z"}), baseline)

    assert outcome.state == "failed"
    assert outcome.details == {"missing_columns": ["x"], "extra_columns": ["z"]}


def test_a_key_missing_from_both_frames_fails() -> None:
    frame = pl.DataFrame({"x": [1]})

    outcome = check().evaluate(frame, frame)

    assert outcome.state == "failed"
    assert outcome.details["missing_columns"] == ["id"]


@pytest.mark.parametrize(
    "other", [pl.Int32, pl.Float64, pl.String], ids=["narrower", "float", "string"]
)
def test_changed_dtype_fails(other: type[pl.DataType]) -> None:
    baseline = table(x=[1, 2])

    outcome = check().evaluate(baseline.with_columns(pl.col("x").cast(other)), baseline)

    assert outcome.state == "failed"
    assert outcome.details == {"changed_dtype_columns": ["x"]}


def test_both_empty_is_skipped() -> None:
    empty = table(x=[1]).clear()

    assert state(empty, empty) == "skipped"


def test_one_side_empty_counts_every_key() -> None:
    full = table(x=[1, 2])

    assert check().evaluate(full.clear(), full).details["missing_keys"] == 2
    assert check().evaluate(full, full.clear()).details["extra_keys"] == 2


def test_collects_every_row_problem() -> None:
    baseline = pl.DataFrame(
        {"id": [1, 2, 3, 4, 5], "x": [1, 2, 3, 4, 5], "y": ["a", "b", "c", "d", "e"]}
    )
    output = pl.DataFrame(
        {"id": [1, 2, 4, 4, 6, 7], "x": [1, 9, 4, 4, 0, 0], "y": ["z", "z", "d", "d", "q", "q"]}
    )

    outcome = check().evaluate(output, baseline)

    assert outcome.state == "failed"
    assert outcome.details == {
        "missing_keys": 2,
        "extra_keys": 2,
        "duplicated_keys": 1,
        "differing_columns": ["x", "y"],
        "differing_rows[x]": 1,
        "differing_rows[y]": 2,
    }


def test_repeated_keys_fail_even_when_both_sides_repeat_them() -> None:
    frame = pl.DataFrame({"id": [1, 1], "x": [1, 2]})

    outcome = check().evaluate(frame, frame)

    assert outcome.state == "failed"
    assert outcome.details["duplicated_keys"] == 1


@pytest.mark.parametrize("key", [None, NAN])
def test_null_and_nan_keys_match_each_other(key: float | None) -> None:
    baseline = pl.DataFrame({"id": [key, 1.0], "x": [1, 2]})

    assert state(baseline.reverse(), baseline) == "passed"


def test_null_key_does_not_match_nan_key() -> None:
    baseline = pl.DataFrame({"id": [None], "x": [1]}, schema={"id": pl.Float64, "x": pl.Int64})
    output = baseline.with_columns(id=pl.lit(NAN))

    outcome = check().evaluate(output, baseline)

    assert (outcome.details["missing_keys"], outcome.details["extra_keys"]) == (1, 1)


def test_composite_keys_with_a_null_part() -> None:
    baseline = pl.DataFrame({"a": [1, 1], "b": [None, "u"], "x": [1, 2]})

    assert state(baseline.reverse(), baseline, keys=["a", "b"]) == "passed"


def test_user_column_names_cannot_collide_with_internal_ones() -> None:
    names = ["__row_output", "__row_baseline", "x", "x_right"]
    baseline = pl.DataFrame({name: [1, 2] for name in names})

    for keys in (["__row_output"], ["__row_baseline", "__row_output"]):
        assert state(baseline.reverse(), baseline, keys=keys) == "passed"


def test_only_keys() -> None:
    frame = pl.DataFrame({"id": [1, 2]})

    assert state(frame.reverse(), frame) == "passed"


@pytest.mark.parametrize(
    "values",
    [
        pl.Series([None, NAN, INF, -INF, 0.0]),
        pl.Series([1.5, None], dtype=pl.Float32),
        pl.Series([Decimal("1.10"), None]),
        pl.Series([date(2024, 1, 1), None]),
        pl.Series([[1.0, None, NAN], [], None]),
        pl.Series([{"a": None, "b": NAN}, None]),
        pl.Series([[[1], [None]], None], dtype=pl.List(pl.Array(pl.Int64, 1))),
        pl.Series(["u", None], dtype=pl.Categorical),
        pl.Series([None, None], dtype=pl.Null),
    ],
    ids=lambda series: str(series.dtype),
)
def test_equal_values_of_any_type_pass(values: pl.Series) -> None:
    frame = pl.DataFrame({"id": range(len(values)), "x": values})

    assert state(frame.clone(), frame) == "passed"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (pl.Series([Decimal("1.10")]), pl.Series([Decimal("1.11")])),
        (pl.Series([[1.0]]), pl.Series([[1.0 + 1e-12]])),
        (pl.Series([{"a": 1}]), pl.Series([{"a": None}], dtype=pl.Struct({"a": pl.Int64}))),
        (pl.Series([1]), pl.Series([None], dtype=pl.Int64)),
    ],
    ids=["decimal", "nested-float", "nested-null", "null"],
)
def test_other_values_must_be_exactly_equal(before: pl.Series, after: pl.Series) -> None:
    baseline = pl.DataFrame({"id": [1], "x": before})
    output = pl.DataFrame({"id": [1], "x": after})

    assert state(output, baseline, relative_tolerance=0.5, absolute_tolerance=1.0) == "failed"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, NAN),
        (NAN, None),
        (None, 0.0),
        (NAN, 0.0),
        (INF, -INF),
        (INF, NAN),
        (INF, 1.0),
        (1.0, INF),
        (-INF, 1.0),
        (1.0, -INF),
    ],
)
def test_special_floats_that_differ_fail(before: float | None, after: float | None) -> None:
    for relative, absolute in ((1e-9, 1e-9), (0.5, 10.0)):
        settings = {"relative_tolerance": relative, "absolute_tolerance": absolute}

        assert state(floats(after), floats(before), **settings) == "failed"


@pytest.mark.parametrize(
    ("before", "after", "relative", "absolute", "expected"),
    [
        # absolute, at and either side of the boundary
        (1.0, 1.5, 0.0, 0.5, "passed"),
        (1.0, 1.5, 0.0, 0.4999, "failed"),
        (1.5, 1.0, 0.0, 0.5, "passed"),
        # relative to the larger magnitude, whichever side it is on
        (100.0, 125.0, 0.2, 0.0, "passed"),
        (125.0, 100.0, 0.2, 0.0, "passed"),
        (100.0, 125.0, 0.1999, 0.0, "failed"),
        # negative numbers
        (-100.0, -125.0, 0.2, 0.0, "passed"),
        (-100.0, -125.0, 0.1999, 0.0, "failed"),
        (-1.0, 1.0, 0.0, 2.0, "passed"),
        (-1.0, 1.0, 0.0, 1.9999, "failed"),
        # near zero, where only the absolute tolerance helps
        (0.0, 1e-10, 1e-9, 1e-9, "passed"),
        (0.0, -1e-10, 1e-9, 1e-9, "passed"),
        (0.0, 2e-9, 1e-9, 1e-9, "failed"),
        (0.0, 1e-10, 1e-9, 0.0, "failed"),
        # zero tolerances still accept equality
        (0.1, 0.1, 0.0, 0.0, "passed"),
        (0.0, -0.0, 0.0, 0.0, "passed"),
    ],
)
def test_tolerance(
    before: float, after: float, relative: float, absolute: float, expected: str
) -> None:
    outcome = state(
        floats(after), floats(before), relative_tolerance=relative, absolute_tolerance=absolute
    )

    assert outcome == expected


def test_float32_uses_the_tolerance() -> None:
    schema = {"id": pl.Int64, "x": pl.Float32}
    baseline = pl.DataFrame({"id": [1], "x": [1.0]}, schema=schema)
    output = pl.DataFrame({"id": [1], "x": [1.25]}, schema=schema)

    assert state(output, baseline, absolute_tolerance=0.25) == "passed"
    assert state(output, baseline) == "failed"


def test_baseline_problem_is_none_for_two_equal_runs() -> None:
    first = table(x=[1.0, 2.0])

    assert check().baseline_problem(first, first.reverse()) is None
    assert check().baseline_problem(first.clear(), first.clear()) is None


def test_baseline_problem_reports_duplicate_keys() -> None:
    first = pl.DataFrame({"id": [1, 1], "x": [1, 1]})

    problem = check().baseline_problem(first, first)

    assert problem is not None
    assert "duplicate" in problem
    assert "id" in problem


@pytest.mark.parametrize(
    "second", [table(x=[1, 3]), table(x=[1]), table(z=[1, 2]), pl.DataFrame({"x": [1, 2]})]
)
def test_baseline_problem_reports_runs_that_differ(second: pl.DataFrame) -> None:
    problem = check().baseline_problem(table(x=[1, 2]), second)

    assert problem is not None
    assert "different results on identical input" in problem


def test_baseline_problem_leaves_missing_keys_to_evaluate() -> None:
    frame = pl.DataFrame({"x": [1, 1]})

    assert check().baseline_problem(frame, frame) is None


def test_no_data_value_is_reported() -> None:
    baseline = pl.DataFrame({"id": ["SECRET-7", "SECRET-7b", "SECRET-7c"], "x": ["SECRET-7"] * 3})
    output = pl.DataFrame({"id": ["SECRET-7", "SECRET-7d", "SECRET-7d"], "x": ["SECRET-7e"] * 3})
    retyped = baseline.with_columns(x=pl.col("x").cast(pl.Categorical))
    outcomes: list[CheckOutcome] = [
        check().evaluate(output, baseline),
        check().evaluate(retyped, baseline),
    ]
    reported = [f"{outcome.message}{outcome.details}" for outcome in outcomes]
    reported.append(str(check().baseline_problem(output, baseline)))
    reported.append(str(check().baseline_problem(baseline, output)))

    assert [outcome.state for outcome in outcomes] == ["failed", "failed"]
    assert not any("SECRET-7" in text for text in reported)
