# Configuration and checks

pipefault reads one YAML file, `pipefault.yaml` by default. [Your first run](#let-pipefault-suggest-a-config) writes one for you. See also [scenarios](scenarios.md), [drift checks](detectors.md) and [GitHub Actions](github-actions.md).

## Let pipefault suggest a config

```bash
pipefault run pipelines/orders.py data/orders.parquet
```

This runs your function twice on the data, writes `pipefault.yaml` and runs it. If more than one function of the file needs exactly one input, not counting `main`, add the name of the one to test, as in `pipelines/orders.py:transform`. The next time, `pipefault run` is enough. The longer command still works too, and uses the file as you have edited it.

pipefault finds out whether your function takes a Polars, pandas or Spark dataframe from what its file imports, and from trying. For a query, name a [`.sql` file](#sql) instead. Name another file to write with `-c other.yaml`. It never overwrites one. Both paths start from the current folder. The function's file must be in the folder of the config or below it, because imports start there.

| It suggests | When |
|---|---|
| `duplicate_rows`, `shuffle_rows`, `truncated_batch` | They fit the data |
| `null_spike` on the key | The input has a column with that name |
| `not_null` and `unique` on the key | It finds a key |
| `matches_baseline` on the key | It finds a key, and both runs gave the same result |
| `row_count` with `min: 1` | It finds no key |

The key is the fewest columns, at most three, that have no nulls and no repeats in the result. Columns that hold values of your input come first, so a total is not mistaken for one. **It is a guess from one dataset:** a column can be unique by accident, above all in a small one, and a row number that your function adds also looks like a key. Each guess is marked `GUESS` in the file. A result with one row has no key, so those checks do not notice a wrong total.

The file holds names of columns and no values. If the function fails or returns no rows, nothing is written and the exit code is 3. It is 2 for a mistake in the command or a file that is for another function or data, and 4 for an error in pipefault or its environment.

To write the file without running it, use `pipefault init` in place of `pipefault run`. It also lets you name the kind of dataframe, as in `--engine pandas`. `pipefault init` alone writes an example to edit, and runs nothing.

## A full example

The transformation:

```python
# pipelines/orders.py
import polars as pl


def transform(df: pl.DataFrame) -> pl.DataFrame:
    return df.unique(subset="order_id", keep="first", maintain_order=True)
```

The config, for input with the columns `order_id`, `customer_id`, `amount` and `status`:

```yaml
version: 1

pipeline:
  callable: pipelines.orders:transform
  input: data/orders.parquet

run:
  seed: 42
  output_dir: .pipefault/runs

scenarios:
  - type: duplicate_rows
    fraction: 0.05

  - type: null_spike
    id: missing-customers
    columns: [customer_id]
    fraction: 0.15

  - type: drop_column
    column: order_id
    expect: rejection
    error: ColumnNotFoundError

  - type: empty_batch

assertions:
  - type: not_null
    columns: [order_id]

  - type: unique
    columns: [order_id]

  - type: matches_baseline
    keys: [order_id]

  - type: row_count
    min: 1
    exclude_scenarios: [empty_batch]

  - type: not_null
    columns: [customer_id]
    blocking: false
```

Run it with `pipefault run`, or `pipefault run -c path/to/file.yaml`.

## Top level

| Setting | Default | Meaning |
|---|---|---|
| `version` | required | Must be `1` |
| `pipeline` | required | Your function and its input |
| `run` | see below | Seed and report folder |
| `scenarios` | required, at least one | The [faults](scenarios.md) |
| `assertions` | none | The checks |
| `drift` | none | [Drift checks](detectors.md): has the input changed since a period you trust? |

Unknown settings, repeated keys and unknown ids are errors. Errors name the exact place, such as `scenarios[1].fraction`.

## Pipeline settings

| Setting | Default | Meaning |
|---|---|---|
| `callable` | required | Your function, as `pipelines/orders.py:transform` or `pipelines.orders:transform`. It takes one dataframe and returns one. Or a [`.sql` file](#sql) |
| `input` | required | A `.parquet` or `.csv` file of test data |
| `engine` | `polars` | The kind of dataframe your function takes and returns: `polars`, [`pandas`](#pandas) or [`spark`](#spark). For a `.sql` file, `duckdb` |
| `tables` | none | Only for a [`.sql` file](#sql): the files of the other tables that the query reads |
| `dialect` | `duckdb` | Only for a [`.sql` file](#sql): whose SQL it is, `duckdb` or [`snowflake`](snowflake-and-dbt.md) |

CSV types are inferred from every row, and dates are parsed where possible. The input is never modified. If it changes during a run, the run is an error.

The function runs in the pipefault process with your permissions, so only use code you trust.

## SQL

pipefault can test a query in a `.sql` file. It runs the query with [DuckDB](https://duckdb.org), a small SQL database that works inside pipefault, so you need no server. You need the `sql` extra, which is new in pipefault 0.9.0. It is a download of 46 to 84 MB, because DuckDB needs PyArrow too.

```bash
pip install "pipefault[sql]"
pipefault run models/revenue.sql data/orders.csv
```

`orders.csv` becomes the table `orders`, and the faults go into it. If the query also reads `customers`, pipefault looks for `customers.csv` or `customers.parquet` next to your data file. It writes what it found into the config:

```yaml
pipeline:
  callable: models/revenue.sql
  engine: duckdb
  input: data/orders.csv
  tables:
    customers: data/customers.csv
```

- **Tables under `tables` get no faults.** The input is the one table that is not listed there. To put faults into `customers` instead, run `pipefault run models/revenue.sql data/customers.csv -c customers.yaml`.
- **Longer names work,** such as `dev.main.orders`. Only the last part has to match the file. If the query reads one table, no name has to match.
- **The file needs exactly one `SELECT`,** which can start with `WITH`. For a dbt model, run `dbt compile` first: see [Snowflake and dbt](snowflake-and-dbt.md).
- **It must be SQL that DuckDB knows.** Most common SQL is. A function that only BigQuery or SQL Server has is an error that names it. Snowflake's SQL [can be translated](snowflake-and-dbt.md).
- **The query sees only these tables.** It cannot read files or use the network.
- **The same data gives the same result.** The time zone is always UTC, whatever your computer uses, and DuckDB uses one thread, because with more the last digits of a total can change from run to run. `now()` and `random()` still change.
- **To reject bad input,** call `error('...')` in the query and use [`expect: rejection`](scenarios.md).

Some habits of DuckDB show up in the results:

- **A total of whole numbers is a decimal** without decimal places, which `schema_matches` shows as `Decimal(38, 0)`.
- **A column without a name,** such as `count(*)`, is called `count_star()`. Name it with `as`.
- **Categories arrive as text.**
- **Upper and lower case are the same.** Data with columns `Amount` and `amount` is refused, because a query could not tell them apart.
- **Lengths of time cannot be read,** and neither can 128-bit whole numbers in the input. The error names the column. For a length of time in the result, use `date_diff()` or `epoch()`.

## pandas

With `engine: pandas`, your function takes and returns a `pandas.DataFrame`. You need the `pandas` extra, which is new in pipefault 0.6.0. It installs PyArrow too, and together they take over 200 MB.

```bash
pip install "pipefault[pandas]"
```

Your function gets a copy with the types that `pd.read_parquet` gives, and may change it. This is what happens to its result:

| The result has | What pipefault does |
|---|---|
| An index with names, as after `groupby` | Makes them columns, so they can be keys |
| Row numbers as the index | Leaves them out |
| Any other index without a name, as after `describe()` | Refuses it. Name the index, or call `.reset_index(drop=True)` |
| Column names in several levels, as after `.agg(["sum", "max"])` | Refuses it. Give each column one name |
| Column names that are not text, as after `pivot` | Turns them into text |
| A column with a mix of types, such as dates and times, or of periods, intervals or other objects | Refuses it. Convert the column, for example with `.astype(str)` |
| A Series | Refuses it. Call `.to_frame()` |

A refused result fails the scenario, and the report says why. Some habits of pandas show up in the results:

- **Blanks turn whole numbers into decimals.** After a `null_spike` on a column of whole numbers, `schema_matches` reports a changed type.
- **NaN counts as null.** `not_null` finds it, and `numeric_range` ignores it.
- **`groupby` leaves out rows with a blank key,** unless you pass `dropna=False`. The totals are then too low, but no blank reaches the result, so `not_null` passes. With `matches_baseline` in the config, the report says that the output changed, and [`pipefault run -i`](#see-the-wrong-rows) shows where.
- **Some columns without any value count as text,** because pandas does not keep their type: dates, decimals, lists, and true/false that had blanks. After `empty_batch`, `schema_matches` can report that.
- **Dates in a CSV file arrive as dates.** `pd.read_csv` leaves them as text unless you ask.
- **An index that pandas saved in a Parquet file** arrives as a column.

## Spark

With `engine: spark`, your function takes and returns a `pyspark.sql.DataFrame`. pipefault still injects the faults and checks the results itself, so scenarios and checks work the same. There is an [example](../examples/spark_orders) and a [guide for Databricks](databricks-guide.md).

You need the `spark` extra and Java 17, or Java 21 with Spark 4. Spark support is new in pipefault 0.2.0.

```bash
pip install "pipefault[spark]"
```

Tested on Spark 3.5, 4.0, 4.1, 4.2 and 4.3 on Linux, and on 4.3 on Windows. On Windows, Spark cannot save tables or files without [extra Hadoop programs](https://cwiki.apache.org/confluence/display/HADOOP2/WindowsProblems). pipefault does not need them, and neither does a function that only takes and returns a dataframe.

### The Spark session

If your module starts a Spark session when it is imported, pipefault uses that one, with your settings. Otherwise it starts a small one that only your computer can reach, keeps no log and uses the UTC time zone. Your function can get it with `SparkSession.getActiveSession()` or `df.sparkSession`.

- **Do not stop the session** in your function. That ends the run with an error (exit 4), because the other scenarios need it.
- **Before each run,** pipefault undoes the temporary views and SQL settings that the last one left. It does not undo anything else, such as global temporary views, cached data, tables or files.
- **A session you start keeps its own log.** Spark's log can quote data values. To silence it, call `spark.sparkContext.setLogLevel("OFF")`.
- **In one pytest process,** a session that one suite's module started stays for the next suite, with its settings and whatever the last run changed.
- **`PYSPARK_PYTHON`,** if you set it, must be the same Python version that runs pipefault.

### Column types

| Input column | What your function gets | What the checks see |
|---|---|---|
| `Boolean` | `BooleanType` | `Boolean` |
| `Int8`, `Int16`, `Int32`, `Int64` | `ByteType`, `ShortType`, `IntegerType`, `LongType` | `Int8`, `Int16`, `Int32`, `Int64` |
| `UInt8`, `UInt16`, `UInt32` | `ShortType`, `IntegerType`, `LongType` | `Int16`, `Int32`, `Int64` |
| `UInt64` | `DecimalType` | `Decimal` |
| `Float32`, `Float64` | `FloatType`, `DoubleType` | `Float32`, `Float64` |
| `Decimal` | `DecimalType` | `Decimal` |
| `String`, `Categorical`, `Enum` | `StringType` | `String` |
| `Binary` | `BinaryType` | `Binary` |
| `Date` | `DateType` | `Date` |
| `Datetime` without a time zone | `TimestampNTZType` | `Datetime` |
| `Datetime` with a time zone | `TimestampType` | `Datetime`, in UTC |
| `List`, `Array` | `ArrayType` | `List` |
| `Struct` | `StructType` | `Struct` |
| `Null` | `NullType` | `Null` |

An input with a `Time` or `Duration` column, or with times finer than a microsecond, is a configuration error, because Spark cannot hold them.

Except for `Null`, these are the types Spark picks when it reads the same Parquet file. Spark cannot read nanosecond timestamps from Parquet at all, though pipefault accepts them as test data. A CSV file has no types, and Spark and pipefault guess them differently, for example for whole numbers and timestamps. Use Parquet test data if types matter.

### Errors

Spark is lazy, so many errors appear only when pipefault collects the result. The report then points at your function, not at the line inside it.

For `expect: rejection`, `error` is the type that Spark raises, such as `AnalysisException`. An exception inside a Python UDF arrives as `PythonException`. Some names differ between Spark 3.5 and 4. With `--include-error-messages`, Spark's text can hold full file paths as well as data.

## Run settings

| Setting | Default | Meaning |
|---|---|---|
| `seed` | 42 | Whole number, 0 or more |
| `output_dir` | `.pipefault/runs` | Each run writes `report.json` and `report.md` into a new folder here |

## Paths and imports

Relative paths (`input`, `output_dir`, `drift.reference`) start from the config file's folder, not from where you run the command. That folder is also put first on the Python import path, so `pipelines.orders` means `pipelines/orders.py` beside the config. Your own dependencies must be installed in the same environment. A module named like one in Python's standard library may not be used, so give it another name.

## Exit codes

| Exit code | Meaning |
|---|---|
| 0 | No blocking failure. Warnings and skipped checks are still shown |
| 1 | A blocking check failed, or the pipeline crashed, under a fault. Or a blocking drift check found drift in the clean input |
| 2 | The configuration is wrong |
| 3 | The pipeline fails its contract on clean input, so no faults were tried |
| 4 | pipefault itself or its environment failed |

## Troubleshooting

The [README](../README.md#it-didnt-work) has the most common problems.

| What you see | What to do |
|---|---|
| `gives different results on identical input` | `matches_baseline` needs repeatable output. Remove random values and current times from it |
| `no assertion applies to this scenario` | Add a check that covers it. By default, `matches_baseline` covers only repeated and shuffled rows. A `scenarios` list replaces that default, so name every scenario you want compared, including those |
| `skipped`, `nothing was checked` | The output had no values to check. To forbid empty output, add `row_count` with `min: 1` |
| An error without its details | Run `pipefault run` with `--include-error-messages`. The text can quote your data. Before there is a config, call your function on the data in Python instead |
| PowerShell refuses to activate the virtual environment | Use Command Prompt |
| Colours you do not want | Set `NO_COLOR=1` |

## Limits

- **Your input file is never modified by pipefault.** If it changes while a run is in progress, the run is reported as an error.
- **pipefault runs your function with your permissions.** It does not stop it from writing to a database or a remote path.
- **Code that kills the process gets no report.** pipefault catches crashes and `sys.exit()`, but not `os._exit()` or a crash in native code. In CI, a missing report means nothing was checked, whatever the exit code.
- **Test data must fit in memory,** and scenarios share one Python process. State your code keeps in global variables carries over from one scenario to the next.
- **Reports leave out data values.** They hold counts, column names, your settings and the location of errors. If your pipeline turns values into column names, as a pivot does, those names appear. The text of exceptions is included only with `--include-error-messages`, because it can quote your data. `pipefault run -i` shows values on your screen, and saves none.

## Quoting text

Quote dates and words such as `yes`, `no`, `on` and `off` when you mean text. YAML reads them as dates or true/false.

## How checks work

Checks run on your function's output. Every check also runs on the output from clean input, whatever `scenarios` it is limited to. That run is the baseline. If a blocking check fails there, the baseline is invalid and no faults run.

| Setting | Default | Meaning |
|---|---|---|
| `blocking` | `true` | `false` turns a failure into a warning, which does not fail the run |
| `scenarios` | none | Only check after these scenario ids |
| `exclude_scenarios` | none | Check after all scenarios except these ids |

Use `scenarios` or `exclude_scenarios`, not both. By default a check applies to every scenario, except `matches_baseline`, which applies to scenarios of type `duplicate_rows` and `shuffle_rows`: the faults a correct pipeline should absorb completely. Name other scenarios in `scenarios` to compare them too.

These are configuration errors: an unknown id, a scenario with `expect: contract` that no check applies to, and a check that applies to no scenario with output to check. The second one matters for a suite without `duplicate_rows` or `shuffle_rows`: `matches_baseline` then needs `scenarios`.

A missing column makes a check fail, not error. A crash in your function under a fault fails the scenario, whatever `blocking` says.

### Passing with changed output

A scenario can pass every check while its output is different, for example when a gap in the data is filled with a wrong value. If the suite has a `matches_baseline` check that does not cover the scenario, the report compares the output anyway and adds what it found to the reason: `7 checks: 7 passed; the output differs from the clean run: values differ in cost (157 rows)`. This is information only and never changes a result or the exit code. With several, the one with the lowest tolerance is used. Without one there is no such comparison. [`pipefault run -i`](#see-the-wrong-rows) shows the rows that changed.

Many faults are meant to change the output. To limit how much, add a second `matches_baseline` with a tolerance. This one fails if any amount moves by more than 10%. A tolerance only applies to `Float32` and `Float64` values: nulls, other types and the set of rows must still match exactly.

```yaml
- type: matches_baseline
  keys: [order_id]
  scenarios: [null_spike]
  relative_tolerance: 0.1
```

### Skipped checks

A check on values that finds nothing to check is `skipped`, never `passed`. Reports show it. A scenario where every check was skipped is itself skipped. Skips do not fail the run, so to forbid empty output, add `row_count` with `min: 1`.

## Type names

`schema_matches` accepts the Polars names `Boolean`, `Int8`, `Int16`, `Int32`, `Int64`, `UInt8`, `UInt16`, `UInt32`, `UInt64`, `Float32`, `Float64`, `Decimal`, `String`, `Categorical`, `Enum`, `Binary`, `Date`, `Datetime`, `Time`, `Duration`, `List`, `Array` and `Struct`. Only the outer type counts: `Datetime` matches any unit or time zone, and `List` any item type. [`cast_column`](scenarios.md#cast_column) accepts a shorter list.

`matches_baseline` compares full types, including units and time zones.

## `not_null`

| Setting | Default | Meaning |
|---|---|---|
| `columns` | required | One or more column names, each once |

Fails if a listed column is missing or holds a null. NaN is not a null. Skipped if the output has no rows.

```yaml
- type: not_null
  columns: [order_id, customer_id]
```

## `unique`

| Setting | Default | Meaning |
|---|---|---|
| `columns` | required | The columns that together must be unique |

Fails if a column is missing or two rows share their values. Rows with a null in any listed column are ignored, so use `not_null` for those. Skipped if there are no rows, or every row has such a null.

```yaml
- type: unique
  columns: [order_id]
```

## `matches_baseline`

| Setting | Default | Limits |
|---|---|---|
| `keys` | required | Columns that identify one output row |
| `relative_tolerance` | 1e-9 | 0 or more, below 1 |
| `absolute_tolerance` | 1e-9 | 0 or more, finite |

Compares the output with the output from clean input. Rows are matched on `keys` (null matches null). Row and column order are ignored. It fails on missing, extra or repeated keys, on added or removed columns, on a changed type, or on different values. `Float32` and `Float64` values may differ within either tolerance. Everything else must be equal, including `Decimal`. Null equals null and NaN equals NaN, but null does not equal NaN. Skipped if both outputs have no rows.

With this check, the clean input runs twice. The baseline is invalid if the two results differ, or the clean output has repeated keys, or your function fails the second time. A baseline failure of this check blocks even if `blocking` is `false`.

```yaml
- type: matches_baseline
  keys: [order_id]
```

## `row_count`

| Setting | Default | Limits |
|---|---|---|
| `min` | none | Whole number, at least 1 |
| `max` | none | Whole number, at least 0 |

Set at least one, with `min` not above `max`. Both limits are included. It fails outside them and never skips: zero rows fails `min: 1`. Batch faults often need it in `exclude_scenarios`.

```yaml
- type: row_count
  min: 1
  max: 100000
```

## `column_exists`

| Setting | Default | Meaning |
|---|---|---|
| `columns` | required | Columns the output must have |

Fails if any is missing, and names all of them. Works with zero rows and never skips.

```yaml
- type: column_exists
  columns: [order_id, amount]
```

## `allowed_values`

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A column name |
| `values` | required | At least one. All text, all numbers or all `true`/`false`, with no repeats |

Fails if a value is not listed (NaN included), if the column is missing, or if its type cannot hold that kind of value: text fits `String`, `Categorical` and `Enum` columns, numbers fit number columns, and `true`/`false` fits `Boolean`. Date and time columns cannot be checked. Nulls are ignored. Skipped if there are no rows or only nulls, but a column of the wrong type fails even when it is all null.

```yaml
- type: allowed_values
  column: status
  values: [paid, open]
```

## `numeric_range`

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A column name |
| `min` | none | A finite number |
| `max` | none | A finite number |

Set at least one, with `min` not above `max`. Both are included. Fails on values outside them, on any NaN, on a missing column, or on a column that is not numbers. Infinity fails the limit it passes: positive infinity fails when `max` is set. Nulls are ignored. Skipped if there are no rows or only nulls, but a text column fails.

```yaml
- type: numeric_range
  column: amount
  min: 0
```

## `schema_matches`

| Setting | Default | Meaning |
|---|---|---|
| `columns` | required | A map of column name to [type name](#type-names), at least one |
| `allow_extra` | `false` | Whether other columns are allowed |

Fails on a missing column, a wrong type, or an extra column, and reports them together. Column order is ignored. It works with zero rows and never skips.

```yaml
- type: schema_matches
  columns:
    order_id: Int64
    amount: Float64
  allow_extra: true
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | No blocking failure. Warnings, skips, and a run where nothing was checked also give 0 |
| 1 | A blocking check failed, or your function raised or returned a non-dataframe, under a fault. Or a blocking drift check found drift in the clean input |
| 2 | The configuration or the command is wrong, including a function that cannot be imported and a fault that cannot be injected. Found before your function runs |
| 3 | The pipeline fails on clean input, so no faults ran |
| 4 | pipefault or its environment failed, so the run proves nothing |

Read the report as well as the code. Reports hold no data values unless you pass `--include-error-messages`, because error messages can quote your data. They do hold your settings and column names, including names your function makes from data, as a pivot does.

## See the wrong rows

`pipefault run -i` (or `--interactive`) prints the report, then opens the results on a screen of their own.

| Key | What it does |
|---|---|
| ↑ and ↓, or `k` and `j` | Move. In an opened result that is taller than the window, scroll |
| Enter or Space | Open or close a result |
| `q`, Escape or Ctrl+C | Leave |

An opened result lists its checks. A check that failed or gave a warning shows up to 10 rows, fewer in a small window:

| Check | Rows |
|---|---|
| `matches_baseline` | The keys, the column, the clean value and the value with the fault. A missing, extra or repeated key gets one line with the number of rows on each side |
| `unique` | Each repeated key and how often it occurs |
| `not_null`, `allowed_values`, `numeric_range` | The rows that break the check, with as many columns as fit |

A result that passed [with changed output](#passing-with-changed-output) shows the rows that changed too, as for `matches_baseline`.

Other failures have no rows to show, for example a missing column: the message says what is wrong.

The rows hold values from your data. They appear only on that screen, and no report, log or GitHub summary holds them. The exit code is the same as without `-i`. Without a terminal, as in CI, `-i` runs nothing and exits with 2.

## Run a suite from pytest

```python
from pipefault.testing import check_suite


def test_orders_contract():
    check_suite()
```

`check_suite(config="pipefault.yaml", *, include_error_messages=False)` uses the same runner as `pipefault run`. A relative `config` path starts from the folder pytest runs in, not the test file's folder. Paths inside the config still start from the config's folder.

| Result of the suite | What the test does |
|---|---|
| Passed | Passes, and `check_suite` returns the report |
| Blocking failure, invalid baseline, configuration error or harness error (exit 1 to 4) | Fails, with the console report or error as the message |
| Every scenario was skipped, so nothing was checked | Is skipped, also if there were warnings |
| A warning, a skipped check, or a drift check that could not run on a faulted input, in an otherwise passing suite | Passes with a `PipefaultWarning` |

It writes no report files and no GitHub summary. pytest must be installed. If your pytest settings turn warnings into errors, a `PipefaultWarning` fails the test. To allow it, add `ignore::pipefault.testing.PipefaultWarning` to `filterwarnings`.

Each suite imports the project's code afresh, as `pipefault run` would, so two projects may use the same module names. Modules of the project that your test file has already imported are used as they are, so patches on them take effect. If Python would use another project's file instead of yours, that is a configuration error.
