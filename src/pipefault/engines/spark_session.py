"""The Spark session: starting it, and putting back what a run changed in it.

PySpark is an optional extra, so it is imported only inside the functions that need it.
"""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple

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
# PySpark 4 logs some errors from Python too, with data values and full paths.
_LOGGERS = ("SQLQueryContextLogger", "DataFrameQueryContextLogger")
_REDACTED = "(redacted)"  # what SET shows in place of a secret


class State(NamedTuple):
    views: set[str]
    settings: dict[str, str]


def running() -> Any:
    """The session that is already there, or None."""
    from pyspark import SparkContext
    from pyspark.sql import SparkSession

    if SparkContext._active_spark_context is None:
        return None
    # With no options, getOrCreate changes nothing and also works from another thread.
    return SparkSession.builder.getOrCreate()


def start() -> Any:
    """A small private session that listens only on this computer and logs nothing."""
    from pyspark.sql import SparkSession

    # There, PySpark waits forever for a Java that is not there. Elsewhere it raises.
    # shortcut: misses a JAVA_HOME set only in spark-env.cmd, change it if someone needs that
    if sys.platform == "win32" and not java_runs():
        raise FileNotFoundError("java")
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


def java_runs() -> bool:
    home = os.environ.get("JAVA_HOME")
    java = str(Path(home, "bin", "java")) if home else "java"
    try:
        return subprocess.run([java, "-version"], capture_output=True).returncode == 0  # noqa: S603
    except OSError:
        return False


def snapshot(session: Any) -> State:
    """The temporary views and SQL settings of the session."""
    views = {table.name for table in session.catalog.listTables() if table.isTemporary}
    settings = {
        row[0]: session.conf.get(row[0]) if _REDACTED in row[1] else row[1]
        for row in session.sql("SET").collect()
    }
    return State(views, settings)


def restore(session: Any, state: State) -> None:
    """Remove the views added since ``state``, and put changed settings back."""
    from pyspark.errors import AnalysisException

    now = snapshot(session)
    for view in now.views - state.views:
        session.catalog.dropTempView(view)
    for key in now.settings.keys() | state.settings.keys():
        value = state.settings.get(key)
        if now.settings.get(key) == value:
            continue
        # Spark refuses for names such as spark.app.name, which do nothing once it has started.
        with suppress(AnalysisException):
            if value is None:
                session.conf.unset(key)
            else:
                session.conf.set(key, value)


def silence_loggers() -> Callable[[], None]:
    """Stop PySpark's own logging of errors. Returns what turns it on again."""
    try:
        from pyspark.logger import PySparkLogger
    except ImportError:  # 3.5 has none
        return lambda: None
    loggers: list[logging.Logger] = [PySparkLogger.getLogger(name) for name in _LOGGERS]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.CRITICAL + 1)

    def unsilence() -> None:
        for logger, level in zip(loggers, levels, strict=True):
            logger.setLevel(level)

    return unsilence
