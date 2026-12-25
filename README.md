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

Create a starter config, `pipefault.yaml`, beside your `pipelines` folder. This never overwrites a file:

```bash
pipefault init
```

Describe the faults and the contract in it:

```yaml
version: 1

pipeline:
  callable: pipelines.orders:transform
  input: data/orders.parquet        # Parquet or CSV test data

run:
  seed: 42

scenarios:
  - type: duplicate_rows
    fraction: 0.05

  - type: cast_column
    column: amount
    to: String
    expect: rejection               # stopping with an error is the right response

  - type: truncated_batch
    keep_fraction: 0.5

assertions:
  - type: unique
    columns: [customer_id]

  - type: numeric_range
    column: revenue
    min: 0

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
| 1 | A blocking check failed, or the pipeline crashed, under a fault. Or a blocking drift check found drift in the clean input |
| 2 | The configuration is wrong |
| 3 | The pipeline fails its contract on clean input, so no faults were tried |
| 4 | pipefault itself or its environment failed |

## In CI and in pytest

In GitHub Actions, `pipefault run` fails the job on a blocking failure and puts the report on the run's summary page, without a token. Start from the [example workflow](examples/github-actions/pipefault.yml) and its [guide](docs/github-actions.md).

In pytest, the same suite is one test:

```python
from pipefault.testing import check_suite


def test_orders_pipeline():
    check_suite("pipefault.yaml")
```

It fails when `pipefault run` would. If the suite checked nothing, the test is skipped rather than passed.

## What works today

| | |
|---|---|
| **[Faults](docs/scenarios.md)** | |
| Repeated or missing data | `duplicate_rows`, `null_spike`, `empty_batch`, `truncated_batch` |
| Schema changes | `drop_column`, `add_column`, `rename_column`, `cast_column` |
| Late or unordered data | `late_events`, `shuffle_rows` |
| Changed values | `numeric_shift`, `category_shift`, `outliers` |
| **[Checks](docs/configuration.md#how-checks-work)** | `not_null`, `unique`, `matches_baseline`, `row_count`, `column_exists`, `allowed_values`, `numeric_range`, `schema_matches` |
| **[Drift checks](docs/detectors.md)** on the input | `ks`, `psi`, `jensen_shannon`, `robust_zscore` |
| **Dataframes** | Polars |

Spark is planned. The [design](docs/superpowers/specs/2026-12-24-foundation-design.md) has the details.

## Has the input changed?

A `drift` section compares the input with data from a period you trust:

```yaml
drift:
  reference: data/reference.parquet
  checks:
    - type: psi
      columns: [amount, status]
```

pipefault also runs each check on the faulted inputs, and reports which faults it noticed. Drift is a warning unless you set `blocking: true`. The [guide](docs/detectors.md) helps you choose a detector and a threshold.

A drift check needs a large enough difference *and* enough data to rule out chance. The usual rule for PSI, "above 0.2 is drift", looks only at the first. Here nothing changed, so every alarm is false:

<!-- benchmark: psi rule -->
| Rows a side | Above threshold, 0.5 added | Above threshold, floored | Chi-square estimate | pipefault alarms | pipefault not enough data |
| --- | --- | --- | --- | --- | --- |
| 50 | 74.3% (72.9 to 75.6) | 85.3% (84.2 to 86.4) | 83.431% | 0.4% (0.3 to 0.7) | 73.8% |
| 100 | 29.5% (28.1 to 30.9) | 38.4% (36.9 to 39.9) | 35.048% | 0.9% (0.6 to 1.2) | 28.6% |
| 200 | 1.6% (1.2 to 2.0) | 2.1% (1.7 to 2.6) | 1.791% | 0.8% (0.6 to 1.2) | 0.8% |
| 500 | 0.0% (0.0 to 0.1) | 0.0% (0.0 to 0.1) | under 0.001% | 0.0% (0.0 to 0.1) | 0.0% |
<!-- end benchmark: psi rule -->

Ranges in brackets are 95% intervals from 4,000 trials per size. "0.5 added" and "floored" are two common ways to treat empty bins: add 0.5 to every bin, or set an empty bin's share to 0.0001. "Chi-square estimate" is how often pipefault expects chance to pass the threshold. The last two columns are what pipefault does with the same data. "Not enough data" is reported as skipped, never as a pass.

This is synthetic data: 10 bins, normally distributed numbers, seed 0, NumPy and other versions as in the [report](benchmarks/results/report.md). To run it again from a clone:

```bash
python -m benchmarks.run --seed 0 --trials 1000
```

## Limits and safety

- **It runs your code.** The configured function runs with your permissions, so use pipefault only with code you trust. It does not stop that function from writing to a database or a remote path.
- **Code that kills the process gets no report.** pipefault catches crashes and `sys.exit()`, but not `os._exit()` or a crash in native code. In CI, a missing report means nothing was checked, whatever the exit code.
- **Test data must fit in memory.**
- **Scenarios share one Python process.** State your code keeps in global variables carries over from one scenario to the next.
- **Reports leave out data values.** They contain counts, column names, your settings and the location of errors. If your pipeline turns values into column names, as a pivot does, those names appear. The text of exceptions is included only with `--include-error-messages`, because it can quote your data.
- **Your input file is never modified by pipefault.** If it changes while a run is in progress, the run is reported as an error.

## Licence

[Apache-2.0](LICENSE)
