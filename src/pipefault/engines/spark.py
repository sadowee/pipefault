"""Transformations that take and return ``pyspark.sql.DataFrame`` (ADR 0002).

PySpark is an optional extra, so it is imported only inside the functions that need it.
"""

from __future__ import annotations

import os
import sys
import sysconfig
import uuid
from contextlib import suppress
from datetime import datetime
from typing import Any

import polars as pl

from pipefault.dtypes import dtype_name
from pipefault.engines import spark_session
from pipefault.errors import BadReturnError, ConfigError

_TYPES: dict[type[pl.DataType], str] = {
    pl.Boolean: "BooleanType",
    pl.Int8: "ByteType",
    pl.Int16: "ShortType",
    pl.Int32: "IntegerType",
    pl.Int64: "LongType",
    pl.UInt8: "ShortType",
    pl.UInt16: "IntegerType",
    pl.UInt32: "LongType",
    pl.Float32: "FloatType",
    pl.Float64: "DoubleType",
    pl.String: "StringType",
    pl.Categorical: "StringType",
    pl.Enum: "StringType",
    pl.Binary: "BinaryType",
    pl.Date: "DateType",
    pl.Null: "NullType",
}
"""Polars types to Spark's. Decimals, timestamps, lists and structs take parameters."""

_BACK = {
    spark: polars
    for polars, spark in _TYPES.items()
    if not polars.is_unsigned_integer() and polars not in (pl.Categorical, pl.Enum)
}

_ZONE = "spark.sql.session.timeZone"
# What Spark reports when a process of its own broke, which no transformation does on purpose.
_BREAKDOWNS = (
    "Python worker exited unexpectedly",
    "java.lang.OutOfMemoryError",
    "java.lang.StackOverflowError",
)
# The same, as the last line of a traceback from a Python worker.
_WORKER_BREAKDOWNS = ("ImportError", "ModuleNotFoundError", "MemoryError", "RecursionError")


class SparkEngine:
    name = "spark"

    def __init__(self) -> None:
        try:
            import pyspark
        except ImportError as error:
            raise ConfigError(
                'needs PySpark; install it with pip install "pipefault[spark]"',
                "pipeline.engine",
            ) from error
        self._python = os.environ.get("PYSPARK_PYTHON")
        # Spark's helper processes would otherwise use whichever python3 is on the path.
        os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
        self._unsilence = spark_session.silence_loggers()
        self._versions = {"pyspark": str(pyspark.__version__)}
        self._session: Any = None
        self._suite = uuid.uuid4().hex
        self._path: str | None = None  # the PYTHONPATH the session had for its workers
        self._before_run: spark_session.State | None = None
        self._on_close: tuple[Any, spark_session.State] | None = None
        # A session from before the user's module is loaded. If Java is gone, _connect says so.
        with suppress(Exception):
            if session := spark_session.running():
                self._on_close = (session, spark_session.snapshot(session))

    @property
    def versions(self) -> dict[str, str]:
        return self._versions

    def problem(self) -> str | None:
        """Why Spark can run nothing more, or None."""
        if self._session is None:
            return None
        try:
            context = self._session.sparkContext
            if context._jsc is None or context._jsc.sc().isStopped():
                return (
                    "the Spark session was stopped while the transformation ran; "
                    "remove the call that stops it"
                )
        except Exception as error:
            return f"Spark's Java process can no longer be reached ({type(error).__name__})"
        return None

    def check_input(self, frame: pl.DataFrame) -> None:
        if self._session is None:
            self._session = self._connect()
            self._path = self._session.sparkContext.environment.get("PYTHONPATH")
        environment = self._session.sparkContext.environment
        # So that the helper processes can import the user's modules, as this process can.
        # The standard library goes first, or a random.py in the project breaks Spark's worker.
        environment["PYTHONPATH"] = os.pathsep.join([sysconfig.get_path("stdlib"), *sys.path])
        # Spark reuses a helper process, with the code it has imported, while this is the same.
        environment["PIPEFAULT_SUITE"] = self._suite
        _to_spark(frame)
        self._before_run = spark_session.snapshot(self._session)

    def to_native(self, frame: pl.DataFrame) -> Any:
        if self._before_run is not None:  # nothing from one run may reach the next
            spark_session.restore(self._session, self._before_run)
        rows, schema = _to_spark(frame)
        return self._session.createDataFrame(rows, schema)

    def close(self) -> None:
        """Put back what this engine and the run changed in the process."""
        if self._session is not None:
            environment = self._session.sparkContext.environment
            environment.pop("PIPEFAULT_SUITE", None)
            if self._path is None:
                environment.pop("PYTHONPATH", None)
            else:
                environment["PYTHONPATH"] = self._path
        if self._on_close is not None:
            with suppress(Exception):  # Spark may be stopped or gone, with nothing to put back
                spark_session.restore(*self._on_close)
        if self._python is None:
            os.environ.pop("PYSPARK_PYTHON", None)
        self._unsilence()

    def is_breakdown(self, error: BaseException) -> bool:
        if not type(error).__module__.startswith(("pyspark.", "py4j.")):
            return False
        from pyspark.errors import PythonException

        return _breaks_down(str(error), isinstance(error, PythonException))

    def explain(self, error: BaseException) -> str | None:  # noqa: ARG002
        return None

    def to_polars(self, result: Any) -> pl.DataFrame:
        from pyspark.sql import DataFrame

        if not isinstance(result, DataFrame):
            raise BadReturnError(
                f"the transformation returned {type(result).__name__}, not a Spark dataframe."
            )
        fields = result.schema.fields
        _refuse_repeats([field.name for field in fields])
        dtypes = [_from_spark(field.dataType, field.name) for field in fields]
        try:
            rows = _times_as_text(result).collect()
            columns = [
                [_plain(row[i], field.dataType) for row in rows] for i, field in enumerate(fields)
            ]
        except (ValueError, OverflowError) as error:  # from a UDF it is a PythonException
            times = [f"'{field.name}'" for field in fields if _holds_times(field.dataType)]
            if not times:
                raise
            raise BadReturnError(
                "the transformation returned a date or timestamp outside the years 1 to 9999, "
                f"which Python cannot hold, in column {' or '.join(times)}"
            ) from error
        # A dictionary, because a list would rename a column named "".
        return pl.DataFrame(
            {
                field.name: pl.Series(field.name, values, dtype)
                for field, values, dtype in zip(fields, columns, dtypes, strict=True)
            }
        )

    def _connect(self) -> Any:
        try:
            session = spark_session.running()
            if session is None:
                session = spark_session.start()
                self._on_close = (session, spark_session.snapshot(session))
            java = session.sparkContext._jvm.java.lang.System
            self._versions["java"] = str(java.getProperty("java.version"))
        except Exception as error:
            raise ConfigError(
                f"Spark could not start ({type(error).__name__}). Install Java 17 or 21, and set "
                "JAVA_HOME to its folder if Spark does not find it",
                "pipeline.engine",
            ) from error
        return session


def _breaks_down(text: str, python_worker: bool) -> bool:
    if any(sign in text for sign in _BREAKDOWNS):
        return True
    _, found, trace = text.rpartition("Traceback (most recent call last):")
    if not (python_worker and found):
        return False
    # The frames are indented; the exception is the first line after them that is not.
    last = next((line for line in trace.splitlines()[1:] if line and not line[0].isspace()), "")
    return last.partition(":")[0] in _WORKER_BREAKDOWNS


def _to_spark(frame: pl.DataFrame) -> tuple[list[tuple[Any, ...]], Any]:
    """The frame's rows as Spark takes them, and its schema.

    Refuses what would not arrive exactly.
    """
    from pyspark.sql import types

    columns, fields = [], []
    for series in frame:
        try:
            sendable = series.cast(_sendable(series.dtype))
            values = sendable.to_list()
        except (pl.exceptions.InvalidOperationError, ValueError, OverflowError) as error:
            raise ConfigError(
                f"column '{series.name}' has a date or timestamp outside the years 1 to 9999, "
                "which pipefault cannot send to Spark",
                "pipeline.input",
            ) from error
        if sendable.dtype != series.dtype and not sendable.cast(series.dtype).equals(series):
            raise ConfigError(
                f"column '{series.name}' has times finer than a microsecond, "
                "which Spark cannot hold",
                "pipeline.input",
            )
        fields.append(types.StructField(series.name, _spark_type(sendable.dtype, series.name)))
        columns.append(values)
    return list(zip(*columns, strict=True)), types.StructType(fields)


def _sendable(dtype: Any) -> Any:
    """Polars rows hold what Spark accepts once they have this type."""
    if dtype == pl.UInt64:
        return pl.Decimal(20, 0)  # Spark has no unsigned types, and takes no int for a decimal
    if isinstance(dtype, pl.Datetime):
        return pl.Datetime("us", "UTC" if dtype.time_zone else None)
    if isinstance(dtype, pl.List | pl.Array):
        return pl.List(_sendable(dtype.inner))
    if isinstance(dtype, pl.Struct):
        return pl.Struct({field.name: _sendable(field.dtype) for field in dtype.fields})
    return dtype


def _spark_type(dtype: Any, column: str) -> Any:
    from pyspark.sql import types

    if isinstance(dtype, pl.Decimal):
        return types.DecimalType(dtype.precision or 38, dtype.scale)
    if isinstance(dtype, pl.Datetime):
        return types.TimestampType() if dtype.time_zone else types.TimestampNTZType()
    if isinstance(dtype, pl.List):
        return types.ArrayType(_spark_type(dtype.inner, column))
    if isinstance(dtype, pl.Struct):
        return types.StructType(
            [types.StructField(f.name, _spark_type(f.dtype, column)) for f in dtype.fields]
        )
    name = _TYPES.get(dtype.base_type())
    if name is None:
        raise ConfigError(
            f"column '{column}' holds {dtype_name(dtype)} values, "
            "which pipefault cannot send to Spark",
            "pipeline.input",
        )
    return getattr(types, name)()


def _from_spark(spark_type: Any, column: str) -> Any:
    """The Polars type of a result column."""
    from pyspark.sql import types

    if isinstance(spark_type, types.DecimalType):
        return pl.Decimal(spark_type.precision, spark_type.scale)
    if isinstance(spark_type, types.TimestampType):
        return pl.Datetime("us", "UTC")
    if isinstance(spark_type, types.TimestampNTZType):
        return pl.Datetime("us")
    if isinstance(spark_type, types.ArrayType):
        return pl.List(_from_spark(spark_type.elementType, column))
    if isinstance(spark_type, types.StructType):
        _refuse_repeats([field.name for field in spark_type.fields])
        return pl.Struct(
            {field.name: _from_spark(field.dataType, column) for field in spark_type.fields}
        )
    name = type(spark_type).__name__
    if name not in _BACK:
        raise BadReturnError(
            f"column '{column}' has Spark type {spark_type.typeName()}, which pipefault cannot read"
        )
    return _BACK[name]


def _holds_times(spark_type: Any) -> bool:
    from pyspark.sql import types

    if isinstance(spark_type, types.ArrayType):
        return _holds_times(spark_type.elementType)
    if isinstance(spark_type, types.StructType):
        return any(_holds_times(field.dataType) for field in spark_type.fields)
    return isinstance(spark_type, types.DateType | types.TimestampType | types.TimestampNTZType)


def _refuse_repeats(names: list[str]) -> None:
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        listed = ", ".join(f"'{name}'" for name in repeated)
        raise BadReturnError(f"the transformation returned more than one column named {listed}")


def _times_as_text(result: Any) -> Any:
    """Have Spark write timestamps as text, in UTC, before they are collected.

    ``collect`` alone gives them in the computer's time zone, and fails on the first and last days
    that Python supports. On Windows it fails on every day before 1970 or after the year 3000.
    """
    fields = result.schema.fields
    wanted = [_with_text_for_times(field.dataType) for field in fields]
    if wanted == [field.dataType for field in fields]:
        return result
    # Temporary names, because a dot or a repeated name would confuse the selection.
    renamed = result.toDF(*[f"c{i}" for i in range(len(fields))])
    conf = result.sparkSession.conf
    zone = conf.get(_ZONE)
    conf.set(_ZONE, "UTC")  # the cast takes the zone when it is selected, not when collected
    try:
        return renamed.select([renamed[f"c{i}"].cast(kind) for i, kind in enumerate(wanted)])
    finally:
        conf.set(_ZONE, zone)


def _with_text_for_times(spark_type: Any) -> Any:
    from pyspark.sql import types

    if isinstance(spark_type, types.TimestampType | types.TimestampNTZType):
        return types.StringType()
    if isinstance(spark_type, types.ArrayType):
        return types.ArrayType(
            _with_text_for_times(spark_type.elementType), spark_type.containsNull
        )
    if isinstance(spark_type, types.StructType):
        return types.StructType(
            [
                types.StructField(f.name, _with_text_for_times(f.dataType), f.nullable)
                for f in spark_type.fields
            ]
        )
    return spark_type


def _plain(value: Any, spark_type: Any) -> Any:
    """A value from Spark as Polars takes it. Polars would read a ``Row`` by position."""
    from pyspark.sql import types

    if value is None:
        return None
    if isinstance(spark_type, types.BinaryType):
        return bytes(value)  # Spark 3.5 gives a bytearray
    if isinstance(spark_type, types.TimestampType | types.TimestampNTZType):
        return datetime.fromisoformat(value)  # from _times_as_text
    if isinstance(spark_type, types.ArrayType):
        return [_plain(item, spark_type.elementType) for item in value]
    if isinstance(spark_type, types.StructType):
        return {
            field.name: _plain(item, field.dataType)
            for field, item in zip(spark_type.fields, value, strict=True)
        }
    return value
