# pipefault

A data pipeline can finish successfully and still produce wrong numbers. pipefault injects realistic, reproducible faults into a pipeline's input, runs your transformation, and tells you whether the output still honours the contract you declared.

It runs on your machine or in CI. It needs no cloud account, service or credentials.

**Status:** early development. It is not on PyPI yet, and the configuration format may change.

## Try it

You need Python 3.11 or newer.

```bash
git clone https://github.com/sadowee/faultline.git
cd faultline
python3 -m venv .venv
source .venv/bin/activate
pip install .
pipefault demo
```

On Windows, activate with `.venv\Scripts\activate` instead.

The demo runs two versions of a revenue-per-customer pipeline on made-up orders. The first one is correct on clean data:

```python
def naive_revenue(orders):
    return orders.group_by("customer_id").agg(
        pl.len().alias("orders"), pl.col("amount").sum().round(2).alias("revenue")
    )
```

Then 5% of the orders arrive twice:

```text
  failed  duplicate_rows: Appended copies of 25 rows. 3 checks: 1 failed, 2 passed
      failed: matches_baseline(customer_id): values differ in orders (18 rows), revenue (18 rows)
```

The two checks that passed are the usual ones: no missing customers and no duplicate customers. Revenue was still wrong for 18 customers. The second version counts each order once, and passes.

## Use it on your own pipeline

Write a function that takes a Polars dataframe and returns one, without writing anywhere:

```python
# pipelines/orders.py
import polars as pl


def transform(df: pl.DataFrame) -> pl.DataFrame: ...
```

Describe the faults and the contract in `pipefault.yaml`:

```yaml
version: 1

pipeline:
  callable: pipelines.orders:transform
  input: data/orders.parquet        # Parquet or CSV

run:
  seed: 42

scenarios:
  - type: duplicate_rows
    fraction: 0.05

  - type: null_spike
    id: missing-customers
    columns: [customer_id]
    fraction: 0.15
    expect: rejection               # stopping with an error is the right response

assertions:
  - type: unique
    columns: [customer_id]

  - type: matches_baseline          # duplicates must not change the result
    keys: [customer_id]
```

Then run it:

```bash
pipefault run
```

Paths and imports start from the config file's directory. Each run writes `report.json` and `report.md` to `.pipefault/runs/`.

| Exit code | Meaning |
|---|---|
| 0 | No blocking failure. Warnings and skipped checks are still shown |
| 1 | A blocking check failed, or the pipeline crashed, under a fault |
| 2 | The configuration is wrong |
| 3 | The pipeline fails its contract on clean input, so no faults were tried |
| 4 | pipefault itself or its environment failed |

## What works today

- **Faults:** `duplicate_rows`, `null_spike`
- **Checks:** `not_null`, `unique`, `matches_baseline`
- **Dataframes:** Polars

Schema changes, late events, distribution shifts, GitHub Actions summaries, drift detectors and Spark are planned. The [design](docs/superpowers/specs/2026-12-24-foundation-design.md) has the details.

## Limits and safety

- **It runs your code.** The configured function runs with your permissions, so use pipefault only with code you trust. It does not stop that function from writing to a database or a remote path.
- **Code that kills the process gets no report.** pipefault catches crashes and `sys.exit()`, but not `os._exit()` or a crash in native code. In CI, a missing report means nothing was checked, whatever the exit code.
- **Test data must fit in memory.**
- **Scenarios share one Python process.** State your code keeps in global variables carries over from one scenario to the next.
- **Reports leave out data values.** They contain counts, column names, your settings and the location of errors. If your pipeline turns values into column names, as a pivot does, those names appear. The text of exceptions is included only with `--include-error-messages`, because it can quote your data.
- **Your input file is never modified by pipefault.** If it changes while a run is in progress, the run is reported as an error.

## Licence

[Apache-2.0](LICENSE)
