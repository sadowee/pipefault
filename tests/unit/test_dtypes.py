from decimal import Decimal

import polars as pl
import pytest
from pydantic import BaseModel, ValidationError

from pipefault.dtypes import CastTypeName, Scalar, TypeName, dtype_name, fit_values


class Model(BaseModel):
    value: Scalar = 0
    type: TypeName = "Int64"
    to: CastTypeName = "Int64"


@pytest.mark.parametrize("value", ["a", "", True, 5, -(2**63), 1.5])
def test_scalars_keep_their_type(value: object) -> None:
    loaded = Model.model_validate({"value": value}).value

    assert loaded == value
    assert type(loaded) is type(value)


@pytest.mark.parametrize("value", [None, [1], {"a": 1}, float("nan"), float("inf"), 2**63, b"a"])
def test_other_values_give_one_clear_error(value: object) -> None:
    with pytest.raises(ValidationError) as caught:
        Model.model_validate({"value": value})

    (error,) = caught.value.errors()
    assert error["loc"] == ("value",)
    assert "text, a number or true/false" in error["msg"]


def test_type_names_are_checked_and_suggested() -> None:
    assert Model.model_validate({"type": "Datetime"}).type == "Datetime"
    with pytest.raises(ValidationError, match=r"Int64.*String"):
        Model.model_validate({"type": "int"})


def test_types_that_need_parameters_cannot_be_converted_to() -> None:
    assert Model.model_validate({"to": "String"}).to == "String"
    for name in ("Enum", "Decimal", "List", "nonsense"):
        with pytest.raises(ValidationError, match="cannot convert to this type"):
            Model.model_validate({"to": name})


@pytest.mark.parametrize(
    ("dtype", "name"),
    [
        (pl.Enum(["SECRET-7"]), "Enum"),
        (pl.Struct({"SECRET-7": pl.Int64}), "Struct"),
        (pl.List(pl.Struct({"SECRET-7": pl.Int64})), "List"),
        (pl.Datetime("ns", "UTC"), "Datetime"),
        (pl.Decimal(10, 2), "Decimal"),
        (pl.String(), "String"),
    ],
)
def test_dtype_name_is_the_outer_type_only(dtype: pl.DataType, name: str) -> None:
    assert dtype_name(dtype) == name


@pytest.mark.parametrize(
    ("values", "dtype", "kept"),
    [
        ([1, 1.5, 300], pl.UInt8(), [1]),
        ([2.0], pl.Int64(), [2]),
        ([2**63 - 1, 2**53 + 1], pl.Int64(), [2**63 - 1, 2**53 + 1]),
        ([2**53 + 1], pl.Float64(), []),
        ([2**63 - 1], pl.Float64(), []),
        ([2**53 + 1, 0.5], pl.Int64(), [2**53 + 1]),
        ([1, 0.5], pl.Float64(), [1.0, 0.5]),
        ([1e300], pl.Float32(), []),
        (["a", "b"], pl.String(), ["a", "b"]),
        (["a", "b"], pl.Enum(["b"]), ["b"]),
        (["a"], pl.Categorical(), ["a"]),
        ([True], pl.Boolean(), [True]),
    ],
)
def test_fit_values_keeps_what_the_type_holds_exactly(
    values: list[Scalar], dtype: pl.DataType, kept: list[object]
) -> None:
    fitted = fit_values(values, dtype)

    assert fitted is not None
    assert fitted.dtype == dtype
    assert fitted.to_list() == kept


def test_fit_values_rounds_to_float32_as_the_column_did() -> None:
    fitted = fit_values([0.1], pl.Float32())

    assert fitted is not None
    assert fitted.equals(pl.Series([0.1], dtype=pl.Float32))


@pytest.mark.parametrize(
    ("values", "dtype", "kept"),
    [
        ([0.1, 0.15], pl.Decimal(10, 1), ["0.1"]),
        # Polars 1.30 turns the float 1.15 into 1.14.
        ([1.15, 4.35, 0.29, -0.29, 7], pl.Decimal(10, 2), ["1.15", "4.35", "0.29", "-0.29", "7"]),
        ([1234567.89], pl.Decimal(38, 2), ["1234567.89"]),
        # Too large for the type, on which Polars raises.
        ([1e9, 1e300, 10**12, 5e-324, 5.0], pl.Decimal(10, 2), ["5"]),
        ([1e16], pl.Decimal(18, 2), []),
    ],
)
def test_fit_values_in_a_decimal(values: list[Scalar], dtype: pl.DataType, kept: list[str]) -> None:
    fitted = fit_values(values, dtype)

    assert fitted is not None
    assert fitted.dtype == dtype
    assert fitted.to_list() == [Decimal(value) for value in kept]


@pytest.mark.parametrize(
    ("values", "dtype"),
    [
        (["a"], pl.Int64()),
        ([1], pl.Boolean()),
        ([True], pl.Int64()),
        ([1], pl.String()),
        (["2026-01-01"], pl.Date()),
        ([1], pl.Duration()),
        (["a"], pl.List(pl.String())),
        (["a"], pl.Null()),
    ],
)
def test_fit_values_refuses_another_kind_of_value(values: list[Scalar], dtype: pl.DataType) -> None:
    assert fit_values(values, dtype) is None
