# Spark example: revenue per customer

A small Spark pipeline, tested on your own computer with made-up orders. It needs no Databricks workspace.

| File | What it is |
|---|---|
| [`pipelines/revenue.py`](pipelines/revenue.py) | The logic: two versions of one function that takes and returns a Spark dataframe |
| [`notebook.py`](notebook.py) | What the Databricks notebook would hold: read, call the function, write. pipefault never runs it |
| [`pipefault.yaml`](pipefault.yaml) | The faults to inject and the checks on the result |
| [`make_data.py`](make_data.py) | Makes the test data |
| [`databricks_check.py`](databricks_check.py) | A notebook that checks the functions in Databricks. It needs nothing else |

## Run it

You need Python 3.11 or newer and Java 17 or 21. Install pipefault with Spark:

```bash
pip install "pipefault[spark]"
```

Then, in this folder:

```bash
python make_data.py
pipefault run
```

Spark prints a few warnings as it starts. Then both faults pass:

```text
 PASSED  2 of 2 scenarios passed
```

## See it fail

In `pipefault.yaml`, change `hardened_revenue` to `naive_revenue` and run `pipefault run` again:

```text
 FAILED  2 of 2 scenarios failed
 pipelines.revenue:naive_revenue on orders.parquet

 ✓ passed   clean input     500 rows in, 40 rows out

 ✗ failed   duplicate_rows  Appended copies of 25 rows
              ✗ failed   matches_baseline(customer_id): values differ in orders (18 rows), revenue (18 rows)
              ✓ passed   2 other checks

 ✗ failed   null_spike      Set 75 values to null in column 'customer_id', changing 75 rows
              ✗ failed   not_null(customer_id): null values: customer_id (1)
              ✓ passed   1 other check

 2 failed
```

When 25 orders arrive twice, every customer is still unique and none is missing, so the ordinary checks pass. But 18 customers now have the wrong revenue. Only the comparison with the clean result notices.

## Check it in Databricks

pipefault runs on your computer, not in Databricks. This notebook checks that the two functions give the right results there too:

1. In your workspace, choose **Create > Git folder** and enter `https://github.com/sadowee/pipefault`.
2. Open `examples/spark_orders/databricks_check` and choose **Run all**.

It makes its own data, and prints `pass` or `FAIL` for each check. It writes one small table named `pipefault_check` in your default schema, replacing any table of that name, and deletes it at the end. Use a workspace for testing.

The [Databricks guide](../../docs/databricks-guide.md) shows how to do this with your own notebook.
