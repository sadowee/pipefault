"""What ``pipefault init`` suggests for a function's input and output."""

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.conftest import ORDERS

from pipefault.config import Config, PipelineConfig, parse_config
from pipefault.starter import STARTER_CONFIG, find_keys, suggest

PIPELINE = PipelineConfig(callable="pipelines.orders:transform", input=Path("data/orders.parquet"))
PER_CUSTOMER = ORDERS.group_by("customer_id", maintain_order=True).agg(pl.col("amount").sum())
DAYS = [date(2026, 1, 1) + timedelta(days=i) for i in range(4)]


def suggested(
    source: pl.DataFrame, output: pl.DataFrame, second: pl.DataFrame | None = None
) -> tuple[Config, str, list[str]]:
    suggestion = suggest(PIPELINE, source, output, output if second is None else second)
    return parse_config(suggestion.text, "pipefault.yaml"), suggestion.text, suggestion.notes


def types(entries: Any) -> list[str]:
    return [entry.type for entry in entries]


def test_the_key_of_a_summary_is_what_it_was_grouped_by() -> None:
    assert find_keys(PER_CUSTOMER, ORDERS) == ("customer_id",)


def test_a_column_of_the_input_beats_an_earlier_new_one() -> None:
    output = PER_CUSTOMER.select("customer_id").with_row_index("rank")

    assert find_keys(output, ORDERS) == ("customer_id",)


def test_a_time_of_the_input_comes_after_its_other_columns() -> None:
    source = pl.DataFrame(
        {"at": [datetime(2026, 1, 1) + timedelta(seconds=i) for i in range(4)], "id": range(4)}
    )

    assert find_keys(source, source) == ("id",)


def test_a_day_made_by_the_function_comes_before_a_later_new_number() -> None:
    output = pl.DataFrame({"day": DAYS, "orders": [4, 5, 6, 7]})

    assert find_keys(output, ORDERS) == ("day",)


def test_a_total_that_keeps_its_name_is_no_key_of_the_input() -> None:
    source = pl.DataFrame(
        {
            "store": ["a", "a", "b", "b"] * 2,
            "day": [1, 2, 1, 2] * 2,
            "quantity": [10, 20, 30, 40, 1, 2, 3, 4],
        }
    )
    output = source.group_by("store", "day", maintain_order=True).agg(pl.col("quantity").sum())

    assert output["quantity"].is_unique().all()
    assert find_keys(output, source) == ("store", "day")


@pytest.mark.parametrize("name", ["*", "^a$"])
def test_a_name_that_polars_reads_as_a_pattern_is_no_key(name: str) -> None:
    source = pl.DataFrame({name: range(4), "id": range(4)})

    assert find_keys(source, source) == ("id",)


def test_several_columns_can_identify_a_row() -> None:
    pairs = pl.DataFrame({"a": [1, 1, 2, 2], "b": [1, 2, 1, 2], "n": [1.5, 2.5, 3.5, 4.5]})
    threes = pl.DataFrame([(a, b, c) for a in "xy" for b in "xy" for c in "xy"], orient="row")

    assert find_keys(pairs, pairs) == ("a", "b")
    assert find_keys(threes, threes) == tuple(threes.columns)


@pytest.mark.parametrize(
    "values",
    [
        [1, 2, 3, None],
        [1, 1, 2, 3],
        [1.0, 2.0, 3.0, 4.0],
        [[1], [2], [3], [4]],
        [{"a": 1}, {"a": 2}, {"a": 3}, {"a": 4}],
        [None] * 4,
    ],
    ids=["null", "repeat", "decimal number", "list", "struct", "only nulls"],
)
def test_no_key(values: list[Any]) -> None:
    output = pl.DataFrame({"x": values})

    assert find_keys(output, output) == ()


def test_a_single_row_has_no_key() -> None:
    assert find_keys(pl.DataFrame({"orders": [100]}), ORDERS) == ()


def test_the_unnamed_index_that_pandas_writes_is_no_key() -> None:
    source = pl.DataFrame({"": range(4), "id": ["a", "b", "c", "d"]})

    assert find_keys(source, source) == ("id",)
    assert find_keys(source.select(""), source) == ()


def test_the_suggestion_for_a_summary() -> None:
    config, text, notes = suggested(ORDERS, PER_CUSTOMER)

    assert config.pipeline == PIPELINE
    assert types(config.scenarios) == [
        "duplicate_rows",
        "shuffle_rows",
        "truncated_batch",
        "null_spike",
    ]
    assert types(config.assertions) == ["not_null", "unique", "matches_baseline"]
    assert text.count("[customer_id]") == 4
    assert "CHANGE" not in text
    assert notes == []


def test_no_fault_for_a_key_that_the_function_made() -> None:
    config, _, notes = suggested(ORDERS, PER_CUSTOMER.rename({"customer_id": "customer"}))

    assert "null_spike" not in types(config.scenarios)
    assert "null_spike" in notes[0]


def test_only_the_faults_that_fit() -> None:
    config, _, _ = suggested(ORDERS.head(1), pl.DataFrame({"n": [1, 2]}))

    assert types(config.scenarios) == ["duplicate_rows"]


def test_without_a_key_only_the_row_count_is_checked() -> None:
    config, text, notes = suggested(ORDERS, pl.DataFrame({"orders": [100]}))

    assert types(config.assertions) == ["row_count"]
    assert "matches_baseline" in text  # how to add it
    assert len(notes) == 1


def test_results_that_change_by_themselves_are_not_compared() -> None:
    second = PER_CUSTOMER.with_columns(pl.col("amount") + 1)
    config, _, notes = suggested(ORDERS, PER_CUSTOMER, second)

    assert types(config.assertions) == ["not_null", "unique"]
    assert "matches_baseline" in notes[0]


def test_a_result_that_cannot_be_compared_still_gives_a_config() -> None:
    output = PER_CUSTOMER.with_columns(pl.Series("x", [object()] * 10, dtype=pl.Object))
    config, _, notes = suggested(ORDERS, output)

    assert types(config.assertions) == ["not_null", "unique"]
    assert "cannot be compared" in notes[0]


def test_only_a_config_with_guesses_mentions_them() -> None:
    assert "GUESS" in suggested(ORDERS, PER_CUSTOMER)[1]
    assert "GUESS" not in suggested(ORDERS, pl.DataFrame({"orders": [100]}))[1]


def test_the_engine_is_written_when_it_is_not_the_usual_one() -> None:
    spark = PIPELINE.model_copy(update={"engine": "spark"})

    text = suggest(spark, ORDERS, PER_CUSTOMER, PER_CUSTOMER).text

    assert parse_config(text, "pipefault.yaml").pipeline == spark
    assert "engine" not in suggested(ORDERS, PER_CUSTOMER)[1]


@given(st.text(min_size=1).filter(lambda name: name != "*" and name[0] != "^"))
def test_any_column_name_survives(name: str) -> None:
    source = pl.DataFrame({name: ["SECRET-1", "SECRET-2"]})
    config, text, _ = suggested(source, source)

    assert config.assertions[0].columns == (name,)  # type: ignore[union-attr]
    assert "SECRET" not in text


@pytest.mark.parametrize("name", ["yes", "null", "1e5", "0x1f", "2026-01-01", "a: b", "# x", "é"])
def test_names_that_yaml_could_misread(name: str) -> None:
    source = pl.DataFrame({name: ["SECRET-1", "SECRET-2"]})

    assert suggested(source, source)[0].assertions[0].columns == (name,)  # type: ignore[union-attr]


def test_the_example_is_unchanged() -> None:
    config = parse_config(STARTER_CONFIG, "pipefault.yaml")

    assert types(config.scenarios) == ["duplicate_rows", "shuffle_rows", "truncated_batch"]
    assert STARTER_CONFIG.count("CHANGE") == 6
