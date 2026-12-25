"""Transformations that take and return ``pyspark.sql.DataFrame`` (ADR 0002).

PySpark is an optional extra, so it is imported only inside the functions that need it.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from typing import Any

import polars as pl

from pipefault.dtypes import dtype_name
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

# Only for a session that we start. A session the user's code started is theirs.
_SETTINGS = {
    "spark.master": "local[2]",
    "spark.driver.host": "127.0.0.1",
    "spark.driver.bindAddress": "127.0.0.1",
    "spark.ui.enabled": "false",
    "spark.ui.showConsoleProgress": "false",
    "spark.sql.session.timeZone": "UTC",
    "spark.sql.shuffle.partitions": "2",
    "spark.sql.execution.pythonUDF.arrow.enabled": "false",  # needs PyArrow, which we do not
}
_ZONE = "spark.sql.session.timeZone"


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
        # Spark's helper processes would otherwise use whichever python3 is on the path.
        os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
        self._versions = {"pyspark": str(pyspark.__version__)}
        self._session: Any = None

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
            self._connect()
        # So that the helper processes can import the user's modules, as this process can.
        self._session.sparkContext.environment["PYTHONPATH"] = os.pathsep.join(sys.path)
        _to_spark(frame)

    def to_native(self, frame: pl.DataFrame) -> Any:
        sendable, schema = _to_spark(frame)
        return self._session.createDataFrame(sendable.rows(), schema)

    def to_polars(self, result: Any) -> pl.DataFrame:
        from pyspark.sql import DataFrame

        if not isinstance(result, DataFrame):
            raise BadReturnError(
                f"the transformation returned {type(result).__name__}, not a Spark dataframe."
            )
        fields = result.schema.fields
        _refuse_repeats([field.name for field in fields])
        dtypes = [_from_spark(field.dataType, field.name) for field in fields]
        rows = _in_utc(result).collect()
        return pl.DataFrame(
            [
                pl.Series(field.name, [_plain(row[i], field.dataType) for row in rows], dtype)
                for i, (field, dtype) in enumerate(zip(fields, dtypes, strict=True))
            ]
        )

    def _connect(self) -> None:
        try:
            from pyspark import SparkContext
            from pyspark.sql import SparkSession

            running = SparkContext._active_spark_context is not None
            # With no options, getOrCreate changes nothing and also works from another thread.
            self._session = SparkSession.builder.getOrCreate() if running else _start()
            java = self._session.sparkContext._jvm.java.lang.System
            self._versions["java"] = str(java.getProperty("java.version"))
        except Exception as error:
            raise ConfigError(
                f"Spark could not start ({type(error).__name__}). Install Java 17 or 21, and set "
                "JAVA_HOME to its folder if Spark does not find it",
                "pipeline.engine",
            ) from error


def _start() -> Any:
    """A small private session that listens only on this computer and logs nothing."""
    from pyspark.sql import SparkSession

    warehouse = tempfile.mkdtemp(prefix="pipefault-spark-")
    atexit.register(shutil.rmtree, warehouse, ignore_errors=True)
    builder = SparkSession.builder.config("spark.sql.warehouse.dir", warehouse)
    for key, value in _SETTINGS.items():
        builder = builder.config(key, value)
    # Without it, Spark's startup warnings name the computer and its network address.
    own_address = "SPARK_LOCAL_IP" not in os.environ
    if own_address:
        os.environ["SPARK_LOCAL_IP"] = "127.0.0.1"
    try:
        session = builder.getOrCreate()
    finally:
        if own_address:
            del os.environ["SPARK_LOCAL_IP"]
    session.sparkContext.setLogLevel("OFF")  # Spark's log quotes data
    return session


def _to_spark(frame: pl.DataFrame) -> tuple[pl.DataFrame, Any]:
    """The frame as Spark can take it, and its schema. Refuses what would not arrive exactly."""
    from pyspark.sql import types

    columns, fields = [], []
    for series in frame:
        sendable = series.cast(_sendable(series.dtype))
        if sendable.dtype != series.dtype and not sendable.cast(series.dtype).equals(series):
            raise ConfigError(
                f"column '{series.name}' has times finer than a microsecond, "
                "which Spark cannot hold",
                "pipeline.input",
            )
        columns.append(sendable)
        fields.append(types.StructField(series.name, _spark_type(sendable.dtype, series.name)))
    return pl.DataFrame(columns), types.StructType(fields)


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
            f"column '{column}' holds {dtype_name(dtype)} values, which Spark has no type for",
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


def _refuse_repeats(names: list[str]) -> None:
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        listed = ", ".join(f"'{name}'" for name in repeated)
        raise BadReturnError(f"the transformation returned more than one column named {listed}")


def _in_utc(result: Any) -> Any:
    """Have Spark turn timestamps into UTC ones without a zone before they are collected.

    ``collect`` alone gives them in the computer's time zone, and fails on the first and last days
    that Python supports.
    """
    fields = result.schema.fields
    wanted = [_without_zone(field.dataType) for field in fields]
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


def _without_zone(spark_type: Any) -> Any:
    from pyspark.sql import types

    if isinstance(spark_type, types.TimestampType):
        return types.TimestampNTZType()
    if isinstance(spark_type, types.ArrayType):
        return types.ArrayType(_without_zone(spark_type.elementType), spark_type.containsNull)
    if isinstance(spark_type, types.StructType):
        return types.StructType(
            [
                types.StructField(f.name, _without_zone(f.dataType), f.nullable)
                for f in spark_type.fields
            ]
        )
    return spark_type


def _plain(value: Any, spark_type: Any) -> Any:
    """Spark gives a struct as a ``Row``, which Polars would read by position."""
    from pyspark.sql import types

    if value is None:
        return None
    if isinstance(spark_type, types.ArrayType):
        return [_plain(item, spark_type.elementType) for item in value]
    if isinstance(spark_type, types.StructType):
        return {
            field.name: _plain(item, field.dataType)
            for field, item in zip(spark_type.fields, value, strict=True)
        }
    return value
