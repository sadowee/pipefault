import polars as pl
import pytest
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from pipefault.errors import ConfigError
from pipefault.scenarios.base import scenario_rng
from pipefault.scenarios.schema import AddColumn, CastColumn, DropColumn, RenameColumn

SCHEMA_FAULTS = [
    DropColumn(column="a"),
    AddColumn(column="new", value=1),
    RenameColumn(column="a", to="z"),
    CastColumn(column="a", to="String"),
]


def clean() -> pl.DataFrame:
    return pl.DataFrame({"a": [1, 2], "b": ["x", None]})


def test_drop_column_removes_only_that_column() -> None:
    injection = DropColumn(column="a").apply(clean(), scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, clean().select("b"))
    assert injection.rows_affected == 2
    assert injection.columns_affected == ("a",)
    assert injection.summary == "Dropped column 'a'"


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (pl.DataFrame({"b": [1]}), "column 'a' is not in the input"),
        (pl.DataFrame({"a": [1]}), "only column"),
    ],
    ids=["missing", "only"],
)
def test_drop_column_rejects(frame: pl.DataFrame, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        DropColumn(column="a").check_input(frame)


@pytest.mark.parametrize(
    ("value", "dtype"),
    [(5, pl.Int64), ("SECRET-7", pl.String), (True, pl.Boolean), (1.5, pl.Float64)],
)
def test_add_column_appends_a_typed_constant(
    value: str | int | float | bool, dtype: type[pl.DataType]
) -> None:
    injection = AddColumn(column="new", value=value).apply(clean(), scenario_rng(1, "x"))

    assert injection.frame.columns == ["a", "b", "new"]
    assert_frame_equal(injection.frame.drop("new"), clean())
    assert_frame_equal(
        injection.frame.select("new"), pl.DataFrame({"new": [value] * 2}, schema={"new": dtype})
    )
    assert injection.rows_affected == 2
    assert injection.columns_affected == ()
    assert injection.summary == f"Added column 'new' of type {dtype.__name__}"


def test_add_column_rejects_an_existing_name() -> None:
    with pytest.raises(ConfigError, match="column 'a' is already in the input"):
        AddColumn(column="a", value=1).check_input(clean())


def test_rename_column_keeps_position_and_values() -> None:
    injection = RenameColumn(column="a", to="z").apply(clean(), scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, pl.DataFrame({"z": [1, 2], "b": ["x", None]}))
    assert injection.rows_affected == 2
    assert injection.columns_affected == ("a",)
    assert injection.summary == "Renamed column 'a' to 'z'"


@pytest.mark.parametrize(
    ("to", "message"),
    [("b", "column 'b' is already in the input"), ("z", "column 'a' is not in the input")],
)
def test_rename_column_rejects(to: str, message: str) -> None:
    frame = clean() if to == "b" else clean().drop("a")
    with pytest.raises(ConfigError, match=message):
        RenameColumn(column="a", to=to).check_input(frame)


def test_rename_column_to_itself_is_invalid() -> None:
    with pytest.raises(ValidationError, match="'to' must differ"):
        RenameColumn(column="a", to="a")


def test_cast_column_converts_the_type() -> None:
    scenario = CastColumn(column="a", to="String")
    scenario.check_input(clean())

    injection = scenario.apply(clean(), scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, pl.DataFrame({"a": ["1", "2"], "b": ["x", None]}))
    assert injection.rows_affected == 2
    assert injection.columns_affected == ("a",)
    assert injection.summary == "Converted column 'a' from Int64 to String"


def test_cast_column_does_not_report_categories() -> None:
    frame = pl.DataFrame({"a": ["SECRET-7"]}, schema={"a": pl.Enum(["SECRET-7"])})

    injection = CastColumn(column="a", to="String").apply(frame, scenario_rng(1, "x"))

    assert injection.summary == "Converted column 'a' from Enum to String"


def test_cast_column_cuts_fractions_off_as_polars_does() -> None:
    frame = pl.DataFrame({"a": [1.9, -1.9]})
    scenario = CastColumn(column="a", to="Int64")
    scenario.check_input(frame)

    assert scenario.apply(frame, scenario_rng(1, "x")).frame["a"].to_list() == [1, -1]


def test_cast_column_refuses_values_that_cannot_convert() -> None:
    with pytest.raises(ConfigError, match="1 value in column 'a'") as caught:
        CastColumn(column="a", to="Int64").check_input(pl.DataFrame({"a": ["1", "SECRET-7"]}))

    assert "SECRET-7" not in str(caught.value)


def test_cast_column_can_null_what_cannot_convert() -> None:
    frame = pl.DataFrame({"a": ["1", "SECRET-7", None]})
    scenario = CastColumn(column="a", to="Int64", invalid="null")
    scenario.check_input(frame)

    injection = scenario.apply(frame, scenario_rng(1, "x"))

    assert_frame_equal(injection.frame, pl.DataFrame({"a": [1, None, None]}))
    assert injection.summary == (
        "Converted column 'a' from String to Int64, setting 1 value that could not convert to null"
    )


@pytest.mark.parametrize("invalid", [None, "null"])
def test_yaml_null_and_the_text_null_are_the_same(invalid: str | None) -> None:
    scenario = CastColumn.model_validate({"column": "a", "to": "Int64", "invalid": invalid})

    assert scenario.model_dump()["invalid"] == "null"


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (pl.DataFrame({"a": [["SECRET-7"]]}), "cannot convert column 'a' from List to Int64"),
        # Polars would convert the fields inside and leave a Struct.
        (pl.DataFrame({"a": [{"x": 1}]}), "cannot convert column 'a' from Struct to Int64"),
        (pl.DataFrame({"a": [{"x": "SECRET-7"}]}), "cannot convert column 'a' from Struct"),
        (pl.DataFrame({"a": [1]}), "column 'a' is already Int64"),
        (pl.DataFrame({"b": [1]}), "column 'a' is not in the input"),
    ],
    ids=["list", "struct", "struct_text", "same_type", "missing"],
)
def test_cast_column_rejects(frame: pl.DataFrame, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as caught:
        CastColumn(column="a", to="Int64", invalid="null").check_input(frame)

    assert "SECRET-7" not in str(caught.value)


@pytest.mark.parametrize("scenario", SCHEMA_FAULTS, ids=lambda s: s.id)
def test_schema_faults_work_on_zero_rows(scenario: DropColumn) -> None:
    empty = clean().clear()
    scenario.check_input(empty)

    injection = scenario.apply(empty, scenario_rng(1, "x"))

    assert injection.frame.height == 0
    assert injection.frame.schema != empty.schema
    assert injection.rows_affected == 0
