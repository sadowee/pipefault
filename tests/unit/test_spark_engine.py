"""Data crosses to Spark and back exactly, or is refused with the column's name (ADR 0002)."""

import math
import os
import subprocess
import sys
import textwrap
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipefault.engines.spark import SparkEngine
from pipefault.errors import BadReturnError, ConfigError

spark = pytest.mark.spark
WHEN = datetime(2026, 1, 2, 3, 4, 5, 678901)
UTC_US = pl.Datetime("us", "UTC")


def in_new_process(code: str, **env: str) -> str:
    """Run ``code`` with a fresh Python and Java, and return everything it printed."""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", textwrap.dedent(code)],
        env=os.environ | env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def round_trip(engine: SparkEngine, frame: pl.DataFrame) -> pl.DataFrame:
    return engine.to_polars(engine.to_native(frame))


def column(values: list[Any], dtype: Any) -> pl.DataFrame:
    return pl.DataFrame([pl.Series("c", values, dtype=dtype)])


@spark
@pytest.mark.parametrize(
    ("dtype", "values", "spark_type", "comes_back"),
    [
        (pl.Boolean, [True, False, None], "boolean", pl.Boolean),
        (pl.Int8, [-128, 127, None], "tinyint", pl.Int8),
        (pl.Int16, [-32768, 32767, None], "smallint", pl.Int16),
        (pl.Int32, [-(2**31), 2**31 - 1, None], "int", pl.Int32),
        (pl.Int64, [-(2**63), 2**63 - 1, None], "bigint", pl.Int64),
        (pl.Float32, [1.5, -0.25, None], "float", pl.Float32),
        (pl.Float64, [0.1, -0.25, None], "double", pl.Float64),
        (pl.String, ["a", "", None], "string", pl.String),
        (pl.Binary, [b"", b"\x00\xff", None], "binary", pl.Binary),
        (pl.Date, [date(1, 1, 1), date(9999, 12, 31), None], "date", pl.Date),
        (pl.Decimal(10, 2), [Decimal("-1.25"), None], "decimal(10,2)", pl.Decimal(10, 2)),
        (pl.Null, [None, None], "void", pl.Null),
        (pl.UInt8, [255, None], "smallint", pl.Int16),
        (pl.UInt16, [65535, None], "int", pl.Int32),
        (pl.UInt32, [2**32 - 1, None], "bigint", pl.Int64),
        (pl.UInt64, [2**64 - 1, None], "decimal(20,0)", pl.Decimal(20, 0)),
        (pl.Categorical, ["a", None], "string", pl.String),
        (pl.Enum(["a", "b"]), ["b", None], "string", pl.String),
        (pl.Datetime("us"), [WHEN, None], "timestamp_ntz", pl.Datetime("us")),
        (pl.Datetime("ms"), [datetime(2026, 1, 2), None], "timestamp_ntz", pl.Datetime("us")),
        (UTC_US, [WHEN.replace(tzinfo=UTC), None], "timestamp", UTC_US),
        (
            pl.Datetime("us", "Europe/Warsaw"),
            [WHEN.replace(tzinfo=UTC), None],
            "timestamp",
            UTC_US,
        ),
        (pl.List(pl.UInt64), [[1, None], [], None], "array<decimal(20,0)>",
         pl.List(pl.Decimal(20, 0))),
        (pl.Array(pl.Int64, 2), [[1, None], None], "array<bigint>", pl.List(pl.Int64)),
        (
            pl.Struct({"n": pl.Int64, "at": pl.List(UTC_US)}),
            [{"n": 1, "at": [WHEN.replace(tzinfo=UTC)]}, {"n": None, "at": None}, None],
            "struct<n:bigint,at:array<timestamp>>",
            pl.Struct({"n": pl.Int64, "at": pl.List(UTC_US)}),
        ),
        (
            pl.List(pl.Struct({"d": pl.Date, "s": pl.Struct({"k": pl.Categorical})})),
            [[{"d": date(2026, 1, 1), "s": {"k": "a"}}, None], []],
            "array<struct<d:date,s:struct<k:string>>>",
            pl.List(pl.Struct({"d": pl.Date, "s": pl.Struct({"k": pl.String})})),
        ),
    ],
    ids=str,
)  # fmt: skip
def test_each_column_type(
    spark_engine: SparkEngine, dtype: Any, values: list[Any], spark_type: str, comes_back: Any
) -> None:
    frame = column(values, dtype)

    native = spark_engine.to_native(frame)

    assert native.schema["c"].dataType.simpleString() == spark_type
    assert_frame_equal(spark_engine.to_polars(native), frame.cast({"c": comes_back}))


@spark
@pytest.mark.parametrize(
    "frame",
    [
        column([math.nan, None, math.inf, -math.inf], pl.Float64),
        column([1, None, 2**63 - 1], pl.Int64),
        column([Decimal("9" * 38), Decimal("-" + "9" * 38)], pl.Decimal(38, 0)),
        column([], pl.Int64),
        column([None, None], pl.String),
        column(["\U0001f600", "a\r\nb"], pl.String),
    ],
    ids=["nan-and-null", "gaps-stay-whole", "38-digits", "no-rows", "all-null", "text"],
)
def test_values_come_back_unchanged(spark_engine: SparkEngine, frame: pl.DataFrame) -> None:
    assert_frame_equal(round_trip(spark_engine, frame), frame)


@spark
def test_a_column_name_with_a_dot_beside_a_timestamp(spark_engine: SparkEngine) -> None:
    frame = pl.DataFrame({"a.b": [1]}).with_columns(at=pl.lit(WHEN.replace(tzinfo=UTC), UTC_US))

    assert_frame_equal(round_trip(spark_engine, frame), frame)


@spark
@pytest.mark.usefixtures("spark_engine")
def test_times_survive_a_computer_that_is_not_on_utc() -> None:
    in_new_process(
        """
        from datetime import UTC, datetime
        import polars as pl
        from polars.testing import assert_frame_equal
        from pipefault.engines.spark import SparkEngine

        zoned = [
            datetime(2026, 10, 25, 0, 30), datetime(2026, 10, 25, 1, 30),  # both 02:30 in Warsaw
            datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59, 999999),
        ]
        frame = pl.DataFrame(
            {
                "at": [t.replace(tzinfo=UTC) for t in zoned],
                "wall": [datetime(2026, 3, 29, 2, 30)] * 4,  # that clock skips this time
            }
        )
        engine = SparkEngine()
        engine.check_input(frame)
        assert_frame_equal(engine.to_polars(engine.to_native(frame)), frame)
        """,
        TZ="Europe/Warsaw",
    )


@spark
@pytest.mark.parametrize("dtype", [pl.Time, pl.Duration("us")], ids=str)
def test_types_spark_has_none_for_are_refused(spark_engine: SparkEngine, dtype: Any) -> None:
    value = time(1) if dtype == pl.Time else timedelta(1)
    for frame in (column([value], dtype), column([[value]], pl.List(dtype))):
        for refuse in (spark_engine.check_input, spark_engine.to_native):
            with pytest.raises(ConfigError, match=r"column 'c'.*Spark") as caught:
                refuse(frame)

            assert caught.value.path == "pipeline.input"


@spark
@pytest.mark.parametrize("nested", [False, True])
def test_nanoseconds_are_refused_only_if_they_would_be_lost(
    spark_engine: SparkEngine, nested: bool
) -> None:
    def frame(nanoseconds: int) -> pl.DataFrame:
        series = pl.Series("c", [nanoseconds, None]).cast(pl.Datetime("ns"))
        return pl.DataFrame([series]).select(pl.concat_list("c") if nested else pl.col("c"))

    spark_engine.check_input(frame(1000))
    with pytest.raises(ConfigError, match=r"column 'c'.*microsecond"):
        spark_engine.check_input(frame(1001))


@spark
@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda _: None, "NoneType"),
        (lambda _: pl.DataFrame({"a": [1]}), "DataFrame, not a Spark dataframe"),
        (lambda df: df.collect(), "list"),
        (lambda df: df.join(df, df.id == df.id, "cross"), "'id'"),
        (lambda df: df.selectExpr("struct(id as a, id as a) as s"), "'a'"),
        (lambda df: df.selectExpr("map('k', id) as m"), "'m'"),
    ],
    ids=["none", "polars", "rows", "two-ids", "two-fields", "map"],
)
def test_bad_returns(spark_engine: SparkEngine, make: Any, message: str) -> None:
    native = spark_engine.to_native(pl.DataFrame({"id": [1]}))

    with pytest.raises(BadReturnError, match=message):
        spark_engine.to_polars(make(native))


@spark
def test_an_error_from_spark_is_passed_on(spark_engine: SparkEngine) -> None:
    from pyspark.errors import PythonException
    from pyspark.sql import functions

    native = spark_engine.to_native(pl.DataFrame({"id": [1]}))

    with pytest.raises(PythonException):
        # A lambda, because Spark 4.3 warns about type hints it cannot turn into its own.
        spark_engine.to_polars(native.select(functions.udf(lambda _: 1 / 0, "int")("id")))


def test_without_pyspark_the_error_says_how_to_install_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "pyspark", None)

    with pytest.raises(ConfigError) as caught:
        SparkEngine()

    assert caught.value.path == "pipeline.engine"
    assert caught.value.message == 'needs PySpark; install it with pip install "pipefault[spark]"'


@spark
@pytest.mark.usefixtures("spark_engine")
def test_without_java_the_error_says_what_to_install(tmp_path: Path) -> None:
    printed = in_new_process(
        """
        import polars as pl
        from pipefault.engines.spark import SparkEngine
        from pipefault.errors import ConfigError

        try:
            SparkEngine().check_input(pl.DataFrame({"a": [1]}))
        except ConfigError as error:
            print(error)
        """,
        JAVA_HOME=str(tmp_path),
    )

    assert "pipeline.engine: Spark could not start" in printed
    assert "Java 17 or 21" in printed
    assert "JAVA_HOME" in printed


@spark
def test_a_session_we_start_is_quiet_and_local(spark_engine: SparkEngine) -> None:
    printed = in_new_process(
        """
        import polars as pl
        from pipefault.engines.spark import SparkEngine

        engine = SparkEngine()
        engine.check_input(pl.DataFrame({"a": [1]}))
        conf = engine.to_native(pl.DataFrame({"a": [1]})).sparkSession.conf
        for name in ("spark.driver.host", "spark.driver.bindAddress", "spark.ui.enabled",
                     "spark.sql.execution.pythonUDF.arrow.enabled", "spark.master"):
            print(conf.get(name))
        """
    )

    assert "127.0.0.1\n127.0.0.1\nfalse\nfalse\nlocal[2]\n" in printed
    assert "loopback" not in printed  # Spark's warning, which names the computer and its address
    import pyspark

    assert spark_engine.versions["pyspark"] == pyspark.__version__
    assert spark_engine.versions["java"][:2].isdigit()


@spark
@pytest.mark.usefixtures("spark_engine")
def test_a_session_the_caller_started_is_used_and_left_alone() -> None:
    in_new_process(
        """
        import threading
        from datetime import UTC, datetime
        import polars as pl
        from pyspark.sql import SparkSession
        from pipefault.engines.spark import SparkEngine

        theirs = (
            SparkSession.builder.master("local[1]")
            .config("spark.sql.session.timeZone", "America/New_York")
            .config("spark.sql.shuffle.partitions", "7")
            .getOrCreate()
        )
        frame = pl.DataFrame({"at": [datetime(2026, 1, 1, tzinfo=UTC)]})
        results = []

        def work():
            engine = SparkEngine()
            engine.check_input(frame)
            native = engine.to_native(frame)
            results.append(native.sparkSession is theirs)
            results.append(engine.to_polars(native).equals(frame))

        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        assert results == [True, True], results
        assert theirs.conf.get("spark.sql.session.timeZone") == "America/New_York"
        assert theirs.conf.get("spark.sql.shuffle.partitions") == "7"
        """
    )


@spark
def test_problem_tells_a_stopped_or_dead_spark_from_a_working_one(
    spark_engine: SparkEngine,
) -> None:
    assert spark_engine.problem() is None
    printed = in_new_process(
        """
        import polars as pl
        from pipefault.engines.spark import SparkEngine

        frame = pl.DataFrame({"a": [1]})

        def started():
            engine = SparkEngine()
            engine.check_input(frame)
            assert engine.problem() is None
            return engine, engine.to_native(frame).sparkSession

        engine, session = started()
        session.stop()
        print("stopped:", engine.problem())

        engine, session = started()
        process = session.sparkContext._gateway.proc
        process.kill()
        process.wait()
        print("killed:", engine.problem())
        """
    )

    assert (
        "stopped: the Spark session was stopped while the transformation ran; "
        "remove the call that stops it"
    ) in printed
    assert "killed: Spark's Java process can no longer be reached" in printed


def test_nothing_else_imports_pyspark() -> None:
    in_new_process("import sys; import pipefault.cli; assert 'pyspark' not in sys.modules")
