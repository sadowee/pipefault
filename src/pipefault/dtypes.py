"""Column types: their names in the configuration, and the values they can hold."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated

import polars as pl
from pydantic import AfterValidator, PlainValidator

DTYPES: dict[str, type[pl.DataType]] = {
    dtype.__name__: dtype
    for dtype in (
        pl.Boolean,
        *(pl.Int8, pl.Int16, pl.Int32, pl.Int64),
        *(pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64),
        *(pl.Float32, pl.Float64, pl.Decimal),
        *(pl.String, pl.Categorical, pl.Enum, pl.Binary),
        *(pl.Date, pl.Datetime, pl.Time, pl.Duration),
        *(pl.List, pl.Array, pl.Struct),
    )
}
"""Types by the name Polars gives them, without parameters such as a time zone."""

_NEED_PARAMETERS = {"Decimal", "Enum", "List", "Array", "Struct"}


def _scalar(value: object) -> str | int | float | bool:
    if isinstance(value, str | bool):
        return value
    if isinstance(value, int) and -(2**63) <= value < 2**63:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ValueError("must be text, a number or true/false; put dates in quotes")


def _known(name: str) -> str:
    if name not in DTYPES:
        raise ValueError(f"unknown type; use one of {', '.join(DTYPES)}")
    return name


def _castable(name: str) -> str:
    if name not in DTYPES or name in _NEED_PARAMETERS:
        allowed = ", ".join(known for known in DTYPES if known not in _NEED_PARAMETERS)
        raise ValueError(f"cannot convert to this type; use one of {allowed}")
    return name


Scalar = Annotated[str | int | float | bool, PlainValidator(_scalar)]
"""One value from the configuration, never converted to another type."""
TypeName = Annotated[str, AfterValidator(_known)]
CastTypeName = Annotated[str, AfterValidator(_castable)]
"""A type that is complete without parameters, so a column can be converted to it."""


def dtype_name(dtype: pl.DataType) -> str:
    """The outer type only. The full text can hold data, such as an Enum's categories."""
    return dtype.base_type().__name__


def fit_values(values: Sequence[Scalar], dtype: pl.DataType) -> pl.Series | None:
    """Return the values that ``dtype`` can hold exactly, as a series of that type.

    None means the type holds another kind of value altogether, such as numbers for text.
    Float32 rounds a float instead, just as it did for the column's own values.
    """
    kinds = {kind_of(value) for value in values}
    if kinds == {"text"} and isinstance(dtype, pl.String | pl.Categorical | pl.Enum):
        return pl.Series(values, dtype=pl.String).cast(dtype, strict=False).drop_nulls()
    if kinds == {"true/false"} and isinstance(dtype, pl.Boolean):
        return pl.Series(values, dtype=dtype)
    if kinds == {"number"} and dtype.is_numeric():
        held = [_convert(value, dtype) for value in values]
        kept = [s for s, value in zip(held, values, strict=True) if _same_number(s, value)]
        return pl.concat([pl.Series(dtype=dtype), *kept])
    return None


def kind_of(value: Scalar) -> str:
    """Text, number or true/false. To Python, True is also the number 1."""
    if isinstance(value, str):
        return "text"
    return "true/false" if isinstance(value, bool) else "number"


def _convert(value: Scalar, dtype: pl.DataType) -> pl.Series:
    if isinstance(dtype, pl.Decimal):
        # As text: Polars 1.30 cuts digits off a float, and a large one raises.
        return pl.Series([format(Decimal(str(value)), "f")]).cast(dtype, strict=False)
    return pl.Series([value]).cast(dtype, strict=False)


def _same_number(held: pl.Series, value: Scalar) -> bool:
    actual = held.item()
    if actual is None or not math.isfinite(actual):
        return False
    if isinstance(actual, Decimal):
        return actual == Decimal(str(value))
    if isinstance(value, float):
        rounds = held.dtype.is_float() and held.dtype != pl.Float64
        return rounds or float(actual) == value
    return bool(actual == value)
