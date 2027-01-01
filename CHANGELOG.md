# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0, a minor version may change the configuration format or the report format.

## Unreleased

- The [dbt guide](docs/snowflake-and-dbt.md#when-a-model-reads-other-models) says how to get test data for a model that reads other models, with dbt's Jaffle Shop as an example.

## 0.10.0 (2027-01-01)

- pipefault tests Snowflake's SQL without a Snowflake account. It translates the query and runs it in DuckDB. Install it with `pipefault[snowflake]`, and add `--dialect snowflake` the first time. It is a close imitation, not Snowflake itself: what we know to differ is corrected or refused, and the report names what we have not tested.
- In a dbt project for Snowflake or DuckDB, `pipefault run models/revenue.sql data/orders.csv` tests the SQL that `dbt compile` made of the model. pipefault never starts dbt or connects to a database. A model of a dbt project for another database is now refused, and so is one that has changed since `dbt compile`. Until now, a model without a template in it ran as a plain file.

## 0.9.0 (2026-12-29)

- pipefault tests SQL: `pipefault run models/revenue.sql data/orders.csv`. DuckDB runs the query, so you need no server. Install it with `pipefault[sql]`.
- A query can join other tables. pipefault finds their files next to your data file and lists them in the config, under the new setting `tables`. They get no faults, and the report lists them.

## 0.8.0 (2026-12-27)

- One command is enough to start: `pipefault run pipelines/orders.py data/orders.csv` writes the config and runs it. After that, `pipefault run` is enough. If the config is for another function or data, nothing runs.
- A file with one function that needs exactly one input, not counting `main`, needs no function name, in `pipefault run` and `pipefault init`. With several, the error lists what to type.
- `pipefault run` without a config says how to make one.
- `pipefault run | head` no longer reports that pipefault failed. The exit code is that of the run.

## 0.7.0 (2026-12-27)

- `pipefault run -i` shows which rows changed when a scenario passes but its output differs from the clean run. Until now it only counted them.
- A function can be named by its file, as in `pipelines/orders.py:transform`. `pipelines.orders:transform` still works.
- `pipefault init` finds out by itself that a function uses pandas or PySpark. It goes by what your file imports and by the errors it gets. If no kind of dataframe works, it shows the error of each. `pipefault run` names the engine to try.
- Errors say what to do when a function takes no input or needs more than one, when the file has no such function, when the code is in a `src` folder, and when a function fails on clean data. A function that cannot be called with one dataframe is now refused before it runs (exit code 2).
- An error inside pandas's compiled code points at the line of your function that led to it.

## 0.6.0 (2026-12-26)

- `engine: pandas` tests functions that take and return a pandas dataframe. Install it with `pipefault[pandas]`. An index with a name, as after `groupby`, counts as columns of the result. Tested on pandas 2.2 and 3.
- A result that pipefault cannot use, such as a `LazyFrame`, now comes with its reason in every report. It holds no data, and used to need `--include-error-messages`.

## 0.5.0 (2026-12-26)

- `pipefault init` can suggest a config. Give it your function and a data file, as in `pipefault init pipelines.orders:transform data/orders.parquet`. It runs the function twice, finds the columns that identify a row of the result, and picks faults and checks that fit. Without them, it writes the same example as before.

## 0.4.0 (2026-12-26)

- `pipefault run -i` opens the results in the terminal. Move with the arrow keys and press Enter to open one: a failed check shows up to 10 of the wrong rows, next to the right values for `matches_baseline`. Those rows stay on the screen, and no report holds them.

## 0.3.0 (2026-12-26)

- `pipefault run`, `demo` and `init` are easier to read: the verdict comes first, each problem is under the fault that caused it, and a terminal shows results in colour. `NO_COLOR` turns colour off, and piped output stays plain text.
- The wording of that output changed. A script that searches it should read `report.json` instead, which did not change.

## 0.2.2 (2026-12-25)

- Security fixes, from a review of the whole project:
  - `pipefault demo` refuses to write through a link. In a cloned project, one could point at any of your files.
  - The text of an `ImportError` or `SyntaxError` that your module raises itself is shown only with `--include-error-messages`, because it can quote data.
  - A column name in an error message can no longer start a new line in the log or send codes to the terminal.
  - A name in the GitHub summary can no longer show up as a link, an emoji or maths.
- A config with an impossible date, or nested too deeply, is a configuration error (exit code 2) and not a failure of pipefault itself (4).

## 0.2.1 (2026-12-25)

- Tested on Spark 3.5, 4.0, 4.1, 4.2 and 4.3. 4.2 is new, and so is 4.3 on Windows.
- Fixed on Windows, with `engine: spark`:
  - Input with a timestamp that has a time zone was an error. The `spark` extra now installs time zone data.
  - A result with a timestamp before 1970 or after the year 3000 was an error.
  - Without Java, the run waited forever. It now says to install Java, unless your module starts the Spark session itself.
- The Spark example has a notebook that checks its functions in Databricks. It passed on serverless compute with Spark 4.2.0.

## 0.2.0 (2026-12-25)

- `engine: spark` tests functions that take and return a Spark dataframe, on your own computer. Install it with `pipefault[spark]`. Tested on Spark 3.5, 4.0, 4.1 and 4.3. It needs Java, and is untested on Windows.
- A Spark example, and a guide for Databricks notebooks.

## 0.1.0 (2026-12-25)

The first release.

- Thirteen faults: repeated, missing, late and unordered data, schema changes, and changed values. The same input, config, seed and versions inject the same faults.
- Eight checks on the output, including a comparison with the result from clean input.
- Four drift detectors for the input, which report "not enough data" when a large difference could be chance.
- `pipefault run`, `pipefault init` and `pipefault demo`, with an exit code for each kind of result.
- Console, JSON and Markdown reports that leave out data values, and a summary in GitHub Actions.
- `pipefault.testing.check_suite` for pytest.
- A reproducible benchmark of the drift detectors, in the repository.

Works with Polars dataframes on Python 3.11 and newer.
