# Snowflake and dbt

pipefault can test Snowflake's SQL and dbt models on your own computer or in a pull request. It needs no Snowflake account and no password, and it never connects to anything. You need a small file of test data for each table that the query reads.

**How it works:** pipefault translates the query with [SQLGlot](https://sqlglot.com/) and runs it in [DuckDB](https://duckdb.org). This is a close imitation of Snowflake. A pass says that the logic of your query holds, and not that Snowflake would do the same in every detail. We have not compared the results with a real Snowflake account.

```bash
pip install "pipefault[snowflake]"
```

This is new and not in version 0.9.0.

## A dbt model

In your dbt project:

```bash
dbt compile
pipefault run models/revenue.sql data/orders.csv
```

`data/orders.csv` takes the place of the model or source called `orders`, and the faults go into it. pipefault looks for the other tables next to it: a model that also reads `customers` needs `data/customers.csv` or `data/customers.parquet`. Only the last part of a table's name counts, so `RAW.SHOP.customers` is `customers`.

The first run writes `pipefault.yaml`. After that:

```bash
dbt compile
pipefault run
```

- **pipefault never starts dbt.** It reads the finished SQL in `target/manifest.json`, or in the folder that `DBT_TARGET_PATH` names.
- **If you change a model, compile it again.** pipefault refuses a model that has changed since. It cannot see that a macro has changed.
- **It works for dbt projects on Snowflake and DuckDB,** and for models in SQL, not for snapshots or Python models. We tried it with dbt 1.12 and 2.0.

### Without a login, as in a pull request

dbt still wants a profile, but its values can be made up:

```bash
dbt compile --no-introspect --no-populate-cache
```

This worked in our test for ordinary models. Models with `is_incremental()` failed, because dbt asks Snowflake about them, and so will macros that run a query. Those need `dbt compile` with the login you normally use.

If an incremental model reads its own table, give that table a file too, or use `dbt compile --full-refresh`.

## A plain .sql file

Say that it is Snowflake's SQL the first time. The config remembers it.

```bash
pipefault run revenue.sql data/orders.csv --dialect snowflake
```

```yaml
pipeline:
  callable: revenue.sql
  engine: duckdb
  dialect: snowflake
  input: data/orders.csv
```

## JSON

Put a `VARIANT` column in the file as text, with the JSON in it.

Convert every JSON value where you use it: `upper(v:name::string)`, not `upper(v:name)`. pipefault refuses the second one, because DuckDB would keep the quotes around the text. `flatten` works with `input` and `outer`.

## What is different from Snowflake

- **The report names what we have not tested.** If it says `translation not tested by pipefault: JAROWINKLER_SIMILARITY`, check the results of that function yourself.
- **A function that cannot be translated is an error** that names it.
- **`object_construct` and `object_keys` are refused,** because DuckDB treats empty values and the order of keys in another way.
- **A long fraction as text,** such as `(1/3)::float::string`, can have other digits.
- **Column names stay as you write them.** Snowflake makes them upper case.
- **Types can have other names and sizes.** `schema_matches` compares DuckDB's types.
- **`interval '3' days` is refused.** Write `interval '3 days'`.
- **Time zones:** the session is always in UTC.
- **To reject bad input,** let the query fail, as with a cast that is not possible, and use [`expect: rejection`](scenarios.md).

Everything else about queries is under [SQL](configuration.md#sql).
