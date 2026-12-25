# ADR 0002: Spark dataframes are built from rows, not Parquet files

- Status: Accepted. Replaces the second paragraph of the decision in [ADR 0001](0001-polars-internal-frame.md); the rest of it stands
- Date: 2026-12-25

## Context

ADR 0001 planned to pass data to and from Spark through temporary Parquet files, because Spark's in-memory conversion differs between 3.5 and 4. That is true of its Arrow and pandas conversion. `createDataFrame(rows, schema)` and `collect()` are the same in both, and need neither package.

A trial on Spark 4.3.0, Java 21 and Python 3.13 on an Apple Silicon Mac, best of three runs:

| Rows, 5 columns | There and back |
|---|---|
| 10,000 | 0.13 s |
| 100,000 | 0.74 s |

Starting Spark took 3.3 s. Every column type we support came back equal, but only with the conversions below.

## Decision

- Send rows with an explicit schema, and let Spark verify them. Without that check Spark turned some wrong values into null.
- Give each column the type Spark would choose when reading the same Parquet file.
- Convert the values that differ: unsigned 64-bit integers to decimals on the way in, and Spark's `Row` objects to dictionaries on the way out.
- Before collecting, have Spark write timestamps as text, in UTC. `collect()` alone returns them in the computer's own time zone, and Python cannot convert the first and last days it supports. On Windows it cannot convert any time before 1970 or after the year 3000.
- On a session we start, turn off Arrow for Python functions. Spark 4.3 turns it on, which needs PyArrow and warns without it.
- Give Spark's helper processes the same Python and the same import path as pipefault, through `PYSPARK_PYTHON` and the context's `environment`. The two other settings we tried let a second suite silently run the first suite's code. The standard library goes first in that path, or a `random.py` in the project breaks Spark. A value unique to each suite makes Spark start new helper processes, because old ones keep the code they imported.
- Before each run, remove the temporary views and undo the SQL settings that the last run left. Otherwise one scenario can change the result of the next.
- Silence the loggers through which PySpark 4 prints errors, as their text holds data.

## Consequences

- No temporary files, no extra packages, and no need for the Hadoop programs that Spark uses to write files on Windows.
- Every value passes through Python, so this is slower than Arrow on large data. Test data must fit in memory anyway.
- If the user's module starts the first Spark session in a process, its settings stay for later suites there. pipefault has no earlier state to go back to.
- If Java dies, Spark cannot start again in that process. Everything after that is an error, not a finding.

## Alternatives considered

- **Parquet files.** Fast, but Spark writes timestamps in an old format by default, needs those Hadoop programs on Windows, and leaves data on disk if the run is killed. Not measured.
- **pandas.** Works in every Spark version, but adds two packages and turns whole numbers with gaps into decimals.
- **Arrow tables.** The best fit, but public only from Spark 4, and Databricks Runtime 16.4 LTS runs 3.5.
