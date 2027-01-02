<p align="center">
  <img src="assets/banner.svg" alt="pipefault: break the data before the data breaks you" width="1200">
</p>

<p align="center">
  <strong>Find out what bad data does to your pipeline, before it happens.</strong>
</p>

<p align="center">
  <a href="https://github.com/sadowee/pipefault/actions/workflows/ci.yml"><img src="https://github.com/sadowee/pipefault/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://pypi.org/project/pipefault/"><img src="https://badge.fury.io/py/pipefault.svg" alt="Version on PyPI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11+-3776ab" alt="Python 3.11 or newer"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache 2.0 licence"></a>
</p>

<p align="center">
  <img src="assets/demo.gif" alt="Terminal recording. pipefault run, given a file with a pandas function and a data file, writes a config and reports that one of four scenarios failed: with repeated rows, values differ in amount for 4 customers. pipefault run -i lists those customers with their clean and wrong amounts." width="1000">
</p>

## What it does

A pipeline can finish without an error and still give you wrong numbers. pipefault breaks a copy of your data on purpose, runs your code on it, and tells you if the result changed when it shouldn't have.

<p align="center">
  <img src="assets/what-it-does.png" alt="On a normal day, three orders give totals of 50 for ann and 50 for bob. When order 2 is sent twice, the same function gives ann 80. There is no error, only a wrong total. pipefault runs both, compares them, and reports that duplicate_rows failed because values differ in amount." width="1000">
</p>

It works with **pandas, Polars, Spark and SQL**, and with **Snowflake queries and dbt models**. It runs on your own computer or in CI, never connects to a database, and never changes your data file.

## Try it in a minute

You need Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pipefault
pipefault demo
```

On Windows, use `python` instead of `python3`, and activate with `.venv\Scripts\activate`.

The demo breaks two versions of a small pipeline on made-up orders. The first one looks fine and gets the revenue wrong. The second one gets it right.

## Use it on your own project

pipefault tests **one function that takes a table and returns a table**. If you have that, you are one command away. If you have a SQL query or a dbt model, [start here](#sql-snowflake-and-dbt).

### 1. Install it where your project runs

Use the same virtual environment as your project, so pipefault can import your code:

```bash
pip install "pipefault[pandas]"
```

For Polars, `pip install pipefault` is enough. For Spark, use `"pipefault[spark]"`, and Java 17 on your computer, or 21 with Spark 4.

### 2. Put your steps in a function

Many pipelines start as a script that reads, changes and saves:

```python
import pandas as pd

orders = pd.read_csv("data/orders.csv")
totals = orders.groupby("customer_id")[["amount"]].sum()
totals.to_csv("totals.csv")
```

Move the middle part into a function. Reading and saving stay outside it:

```python
# pipelines/orders.py
import pandas as pd


def revenue(orders: pd.DataFrame) -> pd.DataFrame:
    return orders.groupby("customer_id")[["amount"]].sum()


if __name__ == "__main__":
    revenue(pd.read_csv("data/orders.csv")).to_csv("totals.csv")
```

Your script still works as before, and now pipefault can call `revenue` with any data it likes.

### 3. Run it

From your project's folder, name the file with your function, and a CSV or Parquet file with some test data. A few hundred rows are enough:

```bash
pipefault run pipelines/orders.py data/orders.csv
```

```text
 ✗ failed   duplicate_rows   Appended copies of 5 rows
              ✗ failed   matches_baseline(customer_id): values differ in amount (4 rows)
              ✓ passed   2 other checks
```

Read it like this: pipefault sent 5 orders twice, and 4 customers got a wrong total. To see which ones, run `pipefault run -i`, move with the arrow keys, and press Enter.

### 4. Fix it, and run it again

Count each order once:

```python
    return orders.drop_duplicates("order_id").groupby("customer_id")[["amount"]].sum()
```

```bash
pipefault run
```

```text
 PASSED  4 of 4 scenarios passed
```

### 5. Make the checks your own

The first run also wrote `pipefault.yaml`, with faults and checks that fit your function. From now on, `pipefault run` alone is enough. Here is the file, shortened:

```yaml
version: 1

pipeline:
  callable: pipelines.orders:revenue
  engine: pandas
  input: data/orders.csv

scenarios:
  # The source sends some rows twice.
  - type: duplicate_rows
    fraction: 0.05
  # ... and three more

assertions:
  # GUESS: repeated or reordered rows must not change the result.
  - type: matches_baseline
    keys: [customer_id]
  # ... and two more
```

Read the lines marked `GUESS`, and check that `engine` is the kind of dataframe you use (no such line means Polars). Not every failure is a bug: if a change in the result is fine for you, change the check or remove the fault.

### Keep it that way

Add it to your tests, and it runs with the rest of them:

```python
from pipefault.testing import check_suite


def test_orders_pipeline():
    check_suite("pipefault.yaml")
```

Or run it on every pull request with the [GitHub Actions guide](docs/github-actions.md).

## SQL, Snowflake and dbt

Here you need no Python function. Name the query, and a file with test data for the table it reads:

| You have | Install | Run |
|---|---|---|
| A DuckDB query | `"pipefault[sql]"` | `pipefault run revenue.sql data/orders.csv` |
| A Snowflake query | `"pipefault[snowflake]"` | `pipefault run revenue.sql data/orders.csv --dialect snowflake` |
| A dbt model on Snowflake or DuckDB | `"pipefault[snowflake]"` | `dbt compile`, then `pipefault run models/revenue.sql data/orders.csv` |

`data/orders.csv` takes the place of the table called `orders`. If the query also reads `customers`, put a `customers.csv` next to it. If your dbt model reads other models, [save those as files first](docs/snowflake-and-dbt.md#when-a-model-reads-other-models). After the first run, [the steps above](#4-fix-it-and-run-it-again) are the same.

**pipefault never logs in to Snowflake.** It translates your query and runs it in DuckDB on your computer. That tests the logic of the query, but it is an imitation: we have not compared the results with a real Snowflake account. The report names the functions that we have not tested.

More about [SQL](docs/configuration.md#sql), and about [Snowflake and dbt](docs/snowflake-and-dbt.md), also without a login in a pull request.

## It didn't work?

| What you see | What to do |
|---|---|
| `command not found: pipefault` | Activate the virtual environment you installed it in |
| `No module named ...` for a package you use | Install pipefault in the same environment as your project |
| `must take a dataframe as its first input` | Your function reads its own file. Move the reading out of it, as in [step 2](#2-put-your-steps-in-a-function) |
| `has more than one function` | Add the name of the one to test after a colon, as in `pipelines/orders.py:revenue` |
| `has no function ...` | Check the name after the colon. If your file has no functions yet, see [step 2](#2-put-your-steps-in-a-function) |
| `needs more than one input` | Name a function that takes only the table you want to break. If the others are fixed, wrap it: `def enrich(orders): return join(orders, pd.read_csv("customers.csv"))` |
| `run dbt compile, and then this again` | pipefault reads the SQL that dbt has finished. Run `dbt compile` in your dbt project first, and again after each change |
| `BASELINE INVALID` | Your function or a check already fails on clean data. The lines under `clean input` say which |
| `column '...' is not in the input` | Faults use the column names of your input. Checks use those of your result |

[More problems and answers](docs/configuration.md#troubleshooting). Still stuck? [Open an issue](https://github.com/sadowee/pipefault/issues) with the command and the message. Leave out any real data.

## What it can break and check

| What | Names in the config |
|---|---|
| **[Faults](docs/scenarios.md):** repeated or missing data | `duplicate_rows`, `null_spike`, `empty_batch`, `truncated_batch` |
| Faults: changed columns | `drop_column`, `add_column`, `rename_column`, `cast_column` |
| Faults: late or unordered data | `late_events`, `shuffle_rows` |
| Faults: changed values | `numeric_shift`, `category_shift`, `outliers` |
| **[Checks](docs/configuration.md#how-checks-work)** | `not_null`, `unique`, `matches_baseline`, `row_count`, `column_exists`, `allowed_values`, `numeric_range`, `schema_matches` |
| **[Drift detectors](docs/detectors.md)** | `ks`, `psi`, `jensen_shannon`, `robust_zscore` |

Drift detectors tell you if today's data looks different from data you trust. They say "not enough data" when the difference could be chance, and a [benchmark](docs/detectors.md#how-well-the-detectors-work) shows what they catch and miss.

## How it works

<p align="center">
  <img src="assets/how-it-works.png" alt="Four steps: run your function on clean test data, break a copy, run the same function on the broken copy, and compare with the clean result and your rules. Then the next fault starts again from breaking a copy." width="1000">
</p>

- **The clean run comes first.** If your pipeline was already broken, pipefault says so and tries no faults.
- **The same seed breaks the same rows,** so you can repeat every failure.
- **A skipped check is never shown as a pass.** With `matches_baseline`, a pass also tells you if the result changed anyway.

## Before you use it

> [!WARNING]
> pipefault runs your function several times, with your permissions. Use it with code you trust and with test data. If your function writes to a database, it will write there each time.

- **Reports leave out your data.** They hold counts, column names, settings and error locations. Values appear only on the `-i` screen, or if you ask for them with `--include-error-messages`.
- **Test data must fit in memory.** A sample is enough.
- **It is early.** The config format may still change. It is tested on Spark 3.5, 4.0, 4.1, 4.2 and 4.3, on pandas 2.2 and 3, and on DuckDB 1.2 and 2.0.

[All the limits](docs/configuration.md#limits)

## Learn more

- [Config and checks](docs/configuration.md), with [SQL](docs/configuration.md#sql), [pandas](docs/configuration.md#pandas), [Spark](docs/configuration.md#spark) and [exit codes](docs/configuration.md#exit-codes)
- [Every fault](docs/scenarios.md)
- [Drift checks](docs/detectors.md)
- [GitHub Actions](docs/github-actions.md)
- [Databricks notebooks](docs/databricks-guide.md)
- [Snowflake and dbt](docs/snowflake-and-dbt.md)
- [Changelog](CHANGELOG.md)

Bug reports and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems as [SECURITY.md](SECURITY.md) describes. Licensed under [Apache-2.0](LICENSE).
