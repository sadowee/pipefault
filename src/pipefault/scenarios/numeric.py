"""Rules shared by the faults that change numbers."""

from __future__ import annotations

from decimal import Context, Decimal

import polars as pl

from pipefault.dtypes import dtype_name
from pipefault.errors import ConfigError
from pipefault.scenarios.base import require_columns


def finite_values(frame: pl.DataFrame, column: str) -> pl.Series:
    """The column as Float64, with null wherever it has no finite value."""
    require_columns(frame, (column,))
    series = frame[column]
    if not series.dtype.is_numeric():
        raise ConfigError(
            f"column '{column}' is {dtype_name(series.dtype)}, but this fault needs numbers"
        )
    values = series.cast(pl.Float64)
    return values.set(~values.is_finite().fill_null(False), None)


def to_column_type(values: pl.Series, dtype: pl.DataType) -> pl.Series:
    """Convert computed Float64 values to a number column's type, rounding where it must.

    Nulls stay null. A value that is not finite comes from an overflow, so it does not fit.
    """
    misfit = ConfigError(
        f"a new value for column '{values.name}' does not fit its type {dtype_name(dtype)}"
    )
    nulls = values.null_count()
    if not values.is_finite().all():
        raise misfit
    if dtype.is_integer():
        values = values.round()
    elif isinstance(dtype, pl.Decimal):
        values = _rounded_text(values, dtype)
    converted = values.cast(dtype, strict=False)
    if converted.null_count() != nulls or (dtype.is_float() and not converted.is_finite().all()):
        raise misfit
    return converted


def _rounded_text(values: pl.Series, dtype: pl.Decimal) -> pl.Series:
    """Each value rounded to the type's scale, as text that converts to it exactly.

    Null if it has too many digits. Polars 1.30 cuts digits off when it converts a float to
    Decimal, and accepts some text with too many digits.
    """
    # shortcut: one Python step per Decimal value; vectorise once Polars 1.30 is unsupported.
    quantum, context = Decimal(1).scaleb(-dtype.scale), Context(prec=400)  # any finite float fits
    limit = Decimal(1).scaleb((dtype.precision or 38) - dtype.scale)
    texts = []
    for value in values:
        rounded = None if value is None else Decimal(value).quantize(quantum, context=context)
        texts.append(None if rounded is None or abs(rounded) >= limit else format(rounded, "f"))
    return pl.Series(values.name, texts, dtype=pl.String)
