# Test Databricks notebooks

pipefault can test the logic of a Databricks notebook on your own computer or in a pull request, once that logic is in a function. It never connects to a workspace, and needs no Databricks account.

**What we have run in Databricks:** the example's [check notebook](../examples/spark_orders/databricks_check.py), once, on 2026-12-25, on the serverless compute of the Free Edition with Spark 4.2.0. The notebook found the module beside it, and both functions gave the right results. You can [run it yourself](../examples/spark_orders/README.md#check-it-in-databricks).

We have not tried a regular cluster, or tables that already existed. What we test on every change is ordinary Spark, in the versions below. The rest of what this guide says about Databricks comes from its documentation, read on 2026-12-25.

The code here is the [Spark example](../examples/spark_orders), which you can run as it is.

## 1. Move the logic out of the notebook

A notebook that reads, calculates and writes in one cell can only be tested by running it on real tables:

```python
from pyspark.sql import functions as sf

orders = spark.read.table("main.sales.orders")
revenue = orders.groupBy("customer_id").agg(
    sf.count("*").alias("orders"), sf.round(sf.sum("amount"), 2).alias("revenue")
)
revenue.write.mode("overwrite").saveAsTable("main.sales.customer_revenue")
```

Put the calculation in a Python file in a folder beside the notebook. It takes a dataframe and returns one, and does not read or write:

```python
# pipelines/revenue.py
from pyspark.sql import DataFrame
from pyspark.sql import functions as sf


def naive_revenue(orders: DataFrame) -> DataFrame:
    return orders.groupBy("customer_id").agg(
        sf.count("*").alias("orders"), sf.round(sf.sum("amount"), 2).alias("revenue")
    )
```

The notebook keeps the reading and writing:

```python
from pipelines.revenue import naive_revenue

orders = spark.read.table("main.sales.orders")
naive_revenue(orders).write.mode("overwrite").saveAsTable("main.sales.customer_revenue")
```

This is also [what Databricks recommends](https://docs.databricks.com/aws/en/notebooks/testing) for testing Python notebooks. If a function needs `spark`, take it from the dataframe with `orders.sparkSession`.

### When the logic needs several tables

pipefault passes your function one dataframe, the one it breaks. Add a second function for the test, which makes the other tables and calls the real one:

```python
# pipelines/regions.py
from pyspark.sql import DataFrame
from pyspark.sql import functions as sf


def revenue_by_region(orders: DataFrame, customers: DataFrame) -> DataFrame:
    joined = orders.join(customers, "customer_id", "left")
    return joined.groupBy("region").agg(sf.sum("amount").alias("revenue"))


def revenue_by_region_test(orders: DataFrame) -> DataFrame:
    """For pipefault, which breaks `orders`. The customers are made up here."""
    customers = orders.sparkSession.createDataFrame(
        [(f"customer-{i}", "north" if i < 20 else "south") for i in range(40)],
        "customer_id string, region string",
    )
    return revenue_by_region(orders, customers)
```

The notebook calls `revenue_by_region`, and `pipefault.yaml` names `revenue_by_region_test`.

## 2. Test it on your computer

Use the Spark version of [your Databricks Runtime](https://docs.databricks.com/aws/en/release-notes/runtime/), because results can differ between versions:

| Databricks Runtime | Spark | Java | Install |
|---|---|---|---|
| 16.4 LTS | 3.5 | 17 | `pyspark==3.5.*` |
| 17.3 LTS | 4.0 | 17 | `pyspark==4.0.*` |
| 18 LTS | 4.1 | 21 | `pyspark==4.1.*` |
| Serverless, when we ran it | 4.2 | 17 | `pyspark==4.2.*` |
| 19 | 4.3 | 21 | `pyspark==4.3.*` |

For serverless compute, run `print(spark.version)` in a notebook to see what yours has. All of these have Python 3.12. We test each of these Spark and Java versions together, Spark 3.5 on Python 3.11 and the newest on Python 3.14.

Make a new environment. If you use Databricks Connect, this matters: it [conflicts with PySpark](https://docs.databricks.com/aws/en/dev-tools/databricks-connect/python/install), so the two cannot share one. For 17.3 LTS:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install "pipefault[spark]" "pyspark==4.0.*"
```

Spark uses the Java in `JAVA_HOME`.

Next, make test data with the columns of your table. Use made-up values, never a copy of real data. Save this beside `pipelines`:

```python
# make_data.py
from datetime import UTC, datetime, timedelta

import polars as pl

start = datetime(2026, 1, 1, tzinfo=UTC)
pl.DataFrame(
    {
        "order_id": [f"order-{i}" for i in range(500)],
        "customer_id": [f"customer-{i % 40}" for i in range(500)],
        "ordered_at": [start + timedelta(hours=i) for i in range(500)],
        "amount": [float(10 + i % 90) for i in range(500)],
    }
).write_parquet("orders.parquet")
```

Give timestamps a time zone, as here, for a Databricks `TIMESTAMP` column. Without one, your function gets `TIMESTAMP_NTZ`. The [type table](configuration.md#column-types) has the rest.

Then describe the faults and the checks in `pipefault.yaml`, in the same folder:

```yaml
version: 1

pipeline:
  callable: pipelines.revenue:naive_revenue
  input: orders.parquet
  engine: spark

scenarios:
  - type: duplicate_rows
    fraction: 0.05

assertions:
  - type: unique
    columns: [customer_id]

  - type: matches_baseline
    keys: [customer_id]
```

Run both in that folder:

```bash
python make_data.py
pipefault run
```

The run fails: repeated orders change the revenue of 17 customers. The example's [`hardened_revenue`](../examples/spark_orders/pipelines/revenue.py) counts each order once, and passes.

`matches_baseline` compares the output after repeated or shuffled rows only, because most other faults are meant to change it. After those, a scenario can pass with a different result. The report says so, as `the output differs from the clean run`. To make it fail, [name the scenario](configuration.md#how-checks-work) in the check.

See [scenarios](scenarios.md) for every fault, and [configuration](configuration.md#spark) for column types and the Spark session.

## 3. Test it in a pull request

Start from the [GitHub Actions guide](github-actions.md), and change two steps in the workflow. Set the Python version to `"3.12"`, and replace the step that installs pipefault with these:

```yaml
- run: python -m pip install "pipefault[spark]" "pyspark==4.0.*"
- run: echo "JAVA_HOME=$JAVA_HOME_17_X64" >> "$GITHUB_ENV"
```

GitHub's Ubuntu machines have several Javas, and the second line picks 17. For Java 21, use `JAVA_HOME_21_X64`. The job needs no Databricks token, so do not give it one.

If the test data is not in the repository, add a step that makes it before `pipefault run`.

## 4. Use the module in Databricks

Keep the notebook and the `pipelines` folder together, for example in one Git folder. [Databricks puts the notebook's own folder on Python's import path](https://docs.databricks.com/aws/en/files/workspace-modules), so `from pipelines.revenue import ...` works there as it does locally. From another folder, add the path with `sys.path.append` first. On serverless compute, use an absolute path for that.

After you edit the module, a running notebook keeps the old code. Restart it, or turn on `autoreload` as that page describes.

## 5. What a local test cannot prove

A pass means that the checks held after those faults, on a small sample. A fault may also miss the rows that matter: if your logic keeps only the latest row for each device, most broken rows never reach the output. Raise `fraction` when that happens.

A local test does not cover:

| Not covered | Why |
|---|---|
| Delta tables, Unity Catalog, permissions and `dbutils` | They are not there locally. Keep them in the notebook |
| Databricks' own engine | Your computer runs open-source Spark. Databricks adds its own parts, such as [Photon](https://docs.databricks.com/aws/en/compute/photon) |
| Serverless compute | It [supports only Spark Connect](https://docs.databricks.com/aws/en/compute/serverless/limitations). Code that uses RDDs, such as `df.rdd`, passes locally and fails there |
| Large or uneven data, memory and speed | The test uses a small sample on one computer |
| Your cluster's settings | pipefault starts a small Spark with settings of its own and the UTC time zone, unless your module starts a session |
| Another Spark version | One example: turning the text `abc` into a number is an error from [Databricks Runtime 17.0 and Spark 4.0](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-ansi-compliance), and gives null before that. The same code can pass on one version and fail on the other |

So keep a test run in a development workspace before you release. pipefault finds wrong logic earlier and more cheaply. It does not replace that run.
