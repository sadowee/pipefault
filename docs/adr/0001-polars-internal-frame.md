# ADR 0001: One internal dataframe, converted at the engine boundary

- Status: Accepted. [ADR 0002](0002-spark-conversion.md) replaces the use of Parquet files for Spark
- Date: 2026-12-24

## Context

Users' transformations take Polars or Spark dataframes, and pandas is an obvious later request. The specification has each scenario declare which engines it supports, which implies implementing faults, assertions and detectors once per engine.

## Decision

Faults, assertions and detectors work only on Polars frames held in memory. An engine adapter does two things: convert a Polars frame into what the user's callable expects, and convert its result back.

For Spark the conversion goes through Parquet files in the run's temporary directory. This avoids depending on in-memory conversion APIs that differ between Spark 3.5 and 4.x.

## Consequences

- Each fault is written and tested once, and the same seed gives the same faulted rows on every engine.
- Adding an engine means writing one small adapter.
- Test data must fit in memory. That suits CI-sized datasets, and the documentation must say so.
- Types can change in the round trip (for example nanosecond timestamps and unsigned integers in Spark). The adapter must reject or document each case, and tests must cover them.
- Spark is lazy, so the user's errors may appear while the result is being written. The adapter must report those as pipeline failures, not harness errors.

## Alternatives considered

- **Native implementation per engine.** Handles data larger than memory, but doubles the code and tests, and Spark's row ordering makes identical seeded faults hard to guarantee.
- **A dataframe abstraction layer such as Narwhals.** One codebase over many engines, but it adds a core dependency, and seeded row selection would still differ on Spark.
