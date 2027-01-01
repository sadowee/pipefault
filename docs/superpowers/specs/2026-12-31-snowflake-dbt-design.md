# Snowflake and dbt design

Status: approved by the maintainer on 2027-01-01.

## Why

Many data teams keep their data in Snowflake and their SQL in dbt. Their code is in Git, so pipefault can test it with a small sample and no connection. Today it cannot: `nvl`, `iff` and `dateadd` are unknown to DuckDB, and a dbt model is a template.

## Goals

- `pipefault run models/revenue.sql data/orders.csv` works in a dbt project for Snowflake.
- A plain `.sql` file in Snowflake's SQL works too.
- pipefault never needs a password and never connects to anything.
- A difference between Snowflake and DuckDB that we know of is corrected or refused.

**Not goals:** running dbt, connecting to Snowflake, other databases' SQL, Snowpark, snapshots and Python models, making sample data, faults in several tables at once, and using a project's dbt tests as checks. The last one would be a good next step.

**It would be a failure if** a wrong translation passed without a word, if an old version of a model were tested, or if a report read as though Snowflake had run the query.

## What the user does

In a dbt project:

```bash
pip install "pipefault[snowflake]"
dbt compile
pipefault run models/revenue.sql data/orders.csv
```

With a plain file, the first run has to say which SQL it is:

```bash
pipefault run revenue.sql data/orders.csv --dialect snowflake
```

Both write this, and after it `pipefault run` is enough:

```yaml
pipeline:
  callable: models/revenue.sql
  engine: duckdb
  dialect: snowflake
  input: data/orders.csv
```

`dialect` is `duckdb` or `snowflake`, and `duckdb` if it is left out, so existing configs do not change. It needs a `.sql` file. `init` takes `--dialect` too.

If the query fails on clean input because of an unknown function, and `dialect` is `duckdb`, the hint mentions `--dialect snowflake`.

## Finding dbt's SQL

dbt writes `target/manifest.json`, which holds each model as it was written and as finished SQL. pipefault reads only that file.

1. The project is the nearest folder above the `.sql` file with a `dbt_project.yml`. The manifest is in `DBT_TARGET_PATH`, or else in `target`.
2. If the manifest has a model of this project with this file's path, its finished SQL is the query. An installed package can have a file with the same path.
3. If not, the file is a plain `.sql` file, as now. This includes the files in `target/compiled`.

| What is found | What happens |
|---|---|
| No manifest and the file is a template, or a model without finished SQL, as after `dbt parse` | Configuration error: run `dbt compile` |
| The model's text in the manifest is not the text of the file | Configuration error: the model has changed, run `dbt compile` again |
| The project is for Snowflake | The first run writes `dialect: snowflake` |
| The project is for DuckDB | No translation |
| The project is for another database | Configuration error that says which two work |
| The config's `dialect` is not the project's | Configuration error |

The comparison ignores line endings and space around the text, and paths match with either slash, for Windows.

pipefault cannot see that a macro has changed since `dbt compile`. The docs say so.

**Without a login,** `dbt compile --no-introspect` worked for ordinary models with dbt 2.0.20. With dbt 1.12.8 it also needed `--no-populate-cache`. Models with `is_incremental()` failed in both, so they need the login that the user's dbt has. If such a model reads its own table, that table needs a file, or the user compiles with `--full-refresh`.

Models and sources are matched to files as for any query: `DEV.PUBLIC.stg_orders` is `stg_orders.csv`.

## Translating

[SQLGlot](https://sqlglot.com/) translates the query once, when it is loaded. It is MIT, has no dependencies and is 9 MB installed. We tried 237 expressions and compared them with what we know of Snowflake:

| | Right | Refused | Wrong |
|---|---|---|---|
| SQLGlot alone | 203 | 18 | 16 |
| With the corrections below, as a prototype | 226 | 10 | 1 |

The last wrong one, `object_keys`, will be refused. Columns in place of fixed values, and a review of the code, later showed more differences, which are in the table below.

| Snowflake | SQLGlot's result in DuckDB | Correction |
|---|---|---|
| `v:name::string` is `bob` | `"bob"`, with the quotes | Read the text out of the JSON |
| `1/0`, `ln(0)` and `sqrt(-1)` are errors | Infinity, or not a number | DuckDB's setting that makes them errors |
| Adding days to a date gives a date | A date with a time | Convert it back |
| `'abc'::varchar(2)` is an error | `abc` | Check the length |
| `listagg` of nothing is empty text | Null | Empty text |
| A time as text has milliseconds, and `2.0` is `2` | `10:00:00` and `2.0` | Write it as Snowflake does |
| `j[0]` is the first item of a JSON list | A letter, if the JSON is a text column | Read the JSON |
| A float of 2.5 as a whole number is 3 | 2 | Round first |
| `flatten` of something that is not a list or an object gives no rows | One row | Give no rows |
| `array_agg` of nothing is an empty list | Null | An empty list |
| `object_construct` leaves out empty values | Keeps them | Refused, as is `object_keys` |
| `interval '3' days` added to a date gives a time | The same as `interval '3 days'` | Refused, because `interval '3 days'` gives a date |
| `flatten` | Does not run | Rewrite it for DuckDB, with `input` and `outer`. Its other options are refused |

**JSON arrives as text.** A `VARIANT` column is a text column in the CSV or Parquet file, with the JSON in it.

**It has to be converted where it is used.** `upper(v:name)` would keep the quotes, so it is a configuration error that asks for `v:name::string`. The same goes for the `value` of a `flatten`. Without `::`, a JSON value may only be a result column, go into `flatten`, be read further, as in `v:a.b`, or be compared with `is null`.

**What we have not checked is named.** The tests hold a table of expressions and results. A query may use a function that is not in it. It then runs, and the terminal and the reports say that pipefault has not tested the translation of that function, with its name.

A function that SQLGlot or DuckDB does not have is an error that names it, as now.

## What users will see

- Every run and report says `translated from Snowflake`.
- Column names stay as the query writes them. Snowflake would make them upper case.
- Types can differ, such as a whole number that is `NUMBER(38, 0)` in Snowflake. `schema_matches` compares DuckDB's types.
- Snowflake has no `error('...')`. With `expect: rejection`, a query rejects bad input when it fails by itself, as with a cast that is not possible.
- The docs say that this is a close imitation, and that a pass is not a promise about Snowflake.

## Approaches

| Approach | Trade-off |
|---|---|
| **Translate, and read dbt's output** (chosen by the maintainer) | Works with what dbt users already do. The translation needs care |
| Snowflake `.sql` files only | Smaller, but dbt users must find the compiled file themselves |
| An existing imitation of Snowflake, such as SnowDuck | May cover more functions, but its accuracy is not ours to fix. Not tried |

For dbt we also considered starting `dbt compile` ourselves. It needs the user's login and their version of dbt, so they run it.

## How it fits in

- `config.py` gains `dialect`, and `cli.py` gains `--dialect`.
- `src/pipefault/dbt.py` is new: from a `.sql` file to its finished SQL and database.
- `src/pipefault/engines/snowflake.py` is new: from Snowflake's SQL to DuckDB's, with the names of what is not checked. It does not run anything.
- `engines/duckdb.py` uses both where it reads the file, so finding tables, faults, checks and reports work as before. Its database gets the setting and the helper functions only for `snowflake`.
- The `snowflake` extra is DuckDB, PyArrow and SQLGlot. DuckDB has to be 2.0 or newer, because 1.4 and 1.5 gave 4 more wrong results. SQLGlot has to be from 30.41 up to but not including 31, because results change between its versions: 29.0 had 5 more wrong. The `sql` extra stays as it is. If something is missing or too old, the error gives the `pip install` command.

## Tests

- The table of expressions, on the oldest and the newest allowed versions. The results come from Snowflake's documentation, or from what we know of Snowflake where that says nothing, as about `ln(0)`.
- Every row of the tables above.
- Small manifests as dbt 1.12 and dbt 2.0 write them, with made-up names. The tests do not need dbt.
- A dbt model with a join, `qualify`, JSON and `flatten` runs from the first command to the report, and a fault in it is caught.
- Errors hold no values from the data.
- GitHub's usual checks install the extra, Windows included. No new jobs.

**Against the real Snowflake:** the table can be written out as one query that a person pastes into a Snowflake trial account, with no data and no login in this repository. Until someone has done that, the docs say that we have not compared the results with Snowflake itself.

## Left to the builder

- The wording of messages and hints, and where the docs put them.
- An example dbt project under `examples`, if it stays small.
- Released as 0.10.0. Existing configs are not affected.
