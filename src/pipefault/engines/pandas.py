"""Transformations that take and return ``pandas.DataFrame``."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
import polars as pl

from pipefault.engines.polars import PolarsEngine
from pipefault.errors import BadReturnError, ConfigError

# What a column of Python objects may hold, one kind at a time. The first match counts, as a
# datetime is also a date. PyArrow converts some mixes too, and then drops a time or a time zone.
_KINDS: tuple[tuple[type, ...], ...] = (
    (bool, np.bool_),
    (timedelta, np.timedelta64),
    (int, float, Decimal, np.integer, np.floating),
    (str,),
    (bytes,),
    (datetime,),
    (date,),
    (time,),
    (list, tuple, np.ndarray),
    (dict,),
)


class PandasEngine(PolarsEngine):
    """Like Polars, it keeps no state, so there is nothing to close and nothing to break down."""

    name = "pandas"

    def __init__(self) -> None:
        try:
            import pandas
            import pyarrow
        except ImportError as error:
            raise ConfigError(
                'needs pandas and PyArrow; install them with pip install "pipefault[pandas]"',
                "pipeline.engine",
            ) from error
        self.versions = {"pandas": str(pandas.__version__), "pyarrow": str(pyarrow.__version__)}

    def check_input(self, frame: pl.DataFrame) -> None:
        for column in frame.clear():  # the type decides, so no rows are needed
            try:
                _to_pandas(column.to_frame())
            except Exception as error:
                raise ConfigError(
                    f"column '{column.name}' has type {column.dtype}, which pandas cannot hold",
                    "pipeline.input",
                ) from error

    def to_native(self, frame: pl.DataFrame) -> Any:
        return _to_pandas(frame).copy()  # the conversion can share memory with ours

    def to_polars(self, result: Any) -> pl.DataFrame:
        import pandas as pd

        if not isinstance(result, pd.DataFrame):
            kind = (
                "a polars DataFrame" if isinstance(result, pl.DataFrame) else type(result).__name__
            )
            hint = " Call .to_frame() on it first." if isinstance(result, pd.Series) else ""
            raise BadReturnError(
                f"the transformation returned {kind}, not a pandas DataFrame.{hint}"
            )
        if result.columns.nlevels > 1:
            raise BadReturnError(
                "the transformation returned column names in several levels. "
                "Give each column one name, for example with .agg(total=('amount', 'sum'))."
            )
        columns = [*_named_levels(result), *(result.iloc[:, i] for i in range(result.shape[1]))]
        names = [*(str(name) for name in result.index.names if name is not None)]
        names += [str(name) for name in result.columns]
        if repeated := [name for name, count in Counter(names).items() if count > 1]:
            listed = ", ".join(f"'{name}'" for name in repeated)
            if set(repeated) & set(names[: len(columns) - result.shape[1]]):
                raise BadReturnError(
                    f"the transformation returned an index and a column both named {listed}; "
                    "rename one of them"
                )
            raise BadReturnError(f"the transformation returned more than one column named {listed}")
        # A dictionary, because a list would rename a column named "".
        return pl.DataFrame(
            {name: _to_series(name, column) for name, column in zip(names, columns, strict=True)}
        )


def _to_pandas(frame: pl.DataFrame) -> Any:
    return frame.to_pandas(date_as_object=True)  # as pd.read_parquet does


def _named_levels(result: Any) -> list[Any]:
    """The index as columns, because grouping puts the keys there. Row numbers are left out."""
    import pandas as pd

    index = result.index
    if all(name is None for name in index.names) and (
        index.empty or pd.api.types.is_integer_dtype(index.dtype)
    ):
        return []
    if None in index.names:
        raise BadReturnError(
            "the transformation returned an index without a name, so its meaning is unclear. "
            "Name it to keep it, or call .reset_index(drop=True)."
        )
    return [index.get_level_values(i).to_series() for i in range(index.nlevels)]


def _to_series(name: str, column: Any) -> pl.Series:
    import pandas as pd

    dtype = column.dtype
    held = dtype.categories.dtype if isinstance(dtype, pd.CategoricalDtype) else dtype
    # Newer versions of Polars keep these as numbers with a label that no check understands.
    if isinstance(held, pd.PeriodDtype | pd.IntervalDtype) or (
        pd.api.types.is_object_dtype(dtype) and not _is_one_kind(column)
    ):
        raise _cannot_hold(name, dtype)
    if isinstance(dtype, pd.CategoricalDtype) and dtype.categories.empty:
        return pl.Series([None] * len(column), dtype=pl.Categorical)
    try:
        # A copy, in case the user's code keeps the frame and edits it later.
        series = pl.Series(pl.from_pandas(column.copy()))
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # Polars panics are not Exceptions. The text can quote a value.
        raise _cannot_hold(name, dtype) from error
    if isinstance(series.dtype, pl.Decimal):  # its precision follows the largest value
        series = series.cast(pl.Decimal(38, series.dtype.scale))
    return series


def _is_one_kind(column: Any) -> bool:
    values = column.dropna()
    kinds = {
        next((kind for kind in _KINDS if issubclass(found, kind)), None)
        for found in set(map(type, values))
    }
    if kinds == {(datetime,)}:
        return len({value.tzinfo is None for value in values}) == 1
    return len(kinds) < 2 and None not in kinds


def _cannot_hold(name: str, dtype: Any) -> BadReturnError:
    return BadReturnError(
        f"column '{name}' has pandas type {dtype} with values that pipefault cannot read "
        "as one type. Convert it, for example with .astype(str)."
    )
