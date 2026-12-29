# SQL design

Status: approved by the maintainer on 2026-12-29.

## Why

Many data engineers write their transformations in SQL. Today pipefault only runs Python functions, so they would have to write a wrapper around each query, and the obvious wrapper gives results that change from run to run.

## Goals

- A `.sql` file works where a Python function does, with the same faults, checks, reports and one-command start.
- A query that joins other tables works without extra typing.
- The same query on the same data always gives the same result.

**Not goals:** translating other databases' SQL, running dbt or its templates, connecting to a database, files with more than one statement, putting faults in the joined tables, and Python functions that take several tables.

**It would be a failure if** a query ran on a table that pipefault did not name in the config, an unstable total were blamed on a fault, or an error quoted a value from the data.

## What the user does

```bash
pip install "pipefault[sql]"
pipefault run models/revenue.sql data/orders.csv
```

The first run writes this. After it, `pipefault run` is enough.

```yaml
pipeline:
  callable: models/revenue.sql
  engine: duckdb
  input: data/orders.csv
  tables:
    customers: data/customers.csv
```

Faults go into `input` only. The files under `tables` are loaded as they are. A Python function cannot have `tables`, and a `.sql` file needs `engine: duckdb`.

## Which file is which table

DuckDB's parser lists the tables that the query reads, without running it.

1. The table with the name of the data file is the input: `orders.csv` is `orders`, and also `dev.main.orders`. Upper and lower case do not matter.
2. If no name matches and the query reads one table, that table is the input.
3. Every other table is looked for next to the data file, as Parquet or CSV, and written to `tables` under the name that the query uses. The first run says which files it took.
4. Anything else is a configuration error, before the query runs. It names the tables without a file, and the file names that would work. If a table has both a Parquet and a CSV file, the error asks for a choice in `tables`.

When a config is run, the input is the one table that is not under `tables`. So the config says everything, and a new file in the folder changes nothing.

## Running the query

Each run gets a new DuckDB database in memory:

| Setting | Why |
|---|---|
| One thread | With DuckDB's default, 8 runs over the same 2 million rows gave 8 slightly different totals. With one thread they were the same, in 0.04 instead of 0.03 seconds |
| Time zone UTC and the Gregorian calendar | Otherwise a date can depend on the computer it runs on |
| No access to files, the network or Python variables, and no way to turn it on again | The query sees only the tables in the config |

## Mistakes

| The file has | What happens |
|---|---|
| `{{` or `{%` that does not parse | Configuration error that says to use the SQL that dbt generates, in `target/compiled` |
| A syntax error | Configuration error with DuckDB's reason. It is found by reading the query, before any data |
| No statement, more than one, or one that is not a `SELECT` | Configuration error that says so |
| `PIVOT` without `SELECT`, which DuckDB cannot list the tables of | Configuration error with DuckDB's reason |
| A function or column that DuckDB does not have, such as one of Snowflake's | A failure on clean input, with DuckDB's reason. DuckDB looks up names before it reads any data, so the reason quotes only the query. The first run adds that the query must be in DuckDB's SQL |
| Two result columns with one name | The query is at fault, as for a pandas function |

The text of other errors stays hidden by default, as now, because it can quote a value. With `expect: rejection`, a query can reject bad input with `error('...')`.

## What users will notice

The docs say each of these:

- **Totals of whole numbers are decimals** without decimal places.
- **Categories become text.**
- **128-bit whole numbers and durations** are refused, naming the column.
- **A result column without a name,** such as `count(*)`, is called `count_star()`. Give it a name with `as`.

## Approaches

| Approach | Trade-off |
|---|---|
| **DuckDB** (chosen by the maintainer) | Ran 28 of 30 typical queries as they are, and the other 2, with names like `dev.main.orders`, can run once those tables are created. Needs two optional packages |
| Polars | Nothing to install, but 12 of 30 on the oldest version that pipefault supports. Queries can read any file |
| Spark SQL | The real thing for Databricks, but needs Java. Can follow, as `engine: spark` for a `.sql` file |

DuckDB 1.2 or newer and PyArrow go in an `sql` extra. DuckDB needs PyArrow to exchange data. The two are a download of about 46 MB on Windows, 76 MB on a Mac and 84 MB on Linux.

## How it fits in

- The query becomes a function that takes one dataframe and returns one, so faults, checks, reports, `run -i` and the pytest helper do not change.
- `engines/duckdb.py` is new. It holds the settings, the list of tables and the conversions.
- `config.py` gains the engine and `tables`, `loading.py` loads the query, `cli.py` accepts a `.sql` file, and the config writer adds `tables`.
- The report lists the joined files with their checksums. If one changes during the run, the results are not trusted, as for the input.

## Tests

- Every rule above, on the oldest and the newest DuckDB that the extra allows.
- A joined query and the same steps in Polars give the same results for the same faults.
- The same totals in repeated runs, on enough rows that DuckDB would use several threads.
- `with orders as (select * from orders)`, a common pattern, still finds the table `orders`.
- GitHub's usual checks install the extra, Windows included. No new jobs.

## Left to the builder

- The wording of hints, and where the docs put them.
- Released as 0.9.0. Existing configs are not affected.
