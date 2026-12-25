# Spark example: revenue per customer

A small Spark pipeline, tested on your own computer with made-up orders. It needs no Databricks workspace.

| File | What it is |
|---|---|
| [`pipelines/revenue.py`](pipelines/revenue.py) | The logic: two versions of one function that takes and returns a Spark dataframe |
| [`notebook.py`](notebook.py) | What the Databricks notebook would hold: read, call the function, write. pipefault never runs it |
| [`pipefault.yaml`](pipefault.yaml) | The faults to inject and the checks on the result |
| [`make_data.py`](make_data.py) | Makes the test data |

## Run it

You need Python 3.11 or newer and Java 17 or 21. Until pipefault 0.2.0 is released, install it from GitHub:

```bash
pip install "pipefault[spark] @ git+https://github.com/sadowee/pipefault"
```

Then, in this folder:

```bash
python make_data.py
pipefault run
```

Spark prints a few warnings as it starts. Then both faults pass:

```text
pipefault: passed
Of 2 scenarios: 2 passed.
```

## See it fail

In `pipefault.yaml`, change `hardened_revenue` to `naive_revenue` and run `pipefault run` again:

```text
pipefault: failed
Of 2 scenarios: 2 failed.
  failed  duplicate_rows: Appended copies of 25 rows. 3 checks: 1 failed, 2 passed
      failed: matches_baseline(customer_id): values differ in orders (18 rows), revenue (18 rows)
  failed  null_spike: Set 75 values to null in column 'customer_id', changing 75 rows. 2 checks: 1 failed, 1 passed
      failed: not_null(customer_id): null values: customer_id (1)
```

When 25 orders arrive twice, every customer is still unique and none is missing, so the ordinary checks pass. But 18 customers now have the wrong revenue. Only the comparison with the clean result notices.

The [Databricks guide](../../docs/databricks-guide.md) shows how to do this with your own notebook.
