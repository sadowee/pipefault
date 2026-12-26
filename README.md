<p align="center">
  <img src="assets/banner.svg" alt="pipefault: break the data, check the contract" width="1280">
</p>

<h1 align="center">pipefault</h1>

<p align="center">
  <strong>Inject reproducible data faults into a pipeline and check that its data contracts still hold.</strong>
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#usage">Usage</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="docs/scenarios.md">Faults</a> ·
  <a href="docs/configuration.md">Checks</a> ·
  <a href="docs/detectors.md">Drift</a> ·
  <a href="docs/github-actions.md">GitHub Actions</a> ·
  <a href="docs/databricks-guide.md">Databricks</a>
</p>

<p align="center">
  <a href="https://github.com/sadowee/pipefault/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/sadowee/pipefault/ci.yml?branch=main&label=CI" alt="CI status"></a>
  <a href="https://pypi.org/project/pipefault/"><img src="https://img.shields.io/pypi/v/pipefault?label=PyPI" alt="Version on PyPI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11+-3776ab?logo=python&logoColor=white" alt="Python 3.11 or newer"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache 2.0 licence"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/mypy-strict-2a6db2" alt="Type-checked with mypy in strict mode"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/lint-ruff-d7ff64" alt="Linted with Ruff"></a>
  <a href="#project-status"><img src="https://img.shields.io/badge/status-pre--alpha-orange" alt="Status: pre-alpha"></a>
</p>

A data pipeline can finish successfully and still produce wrong numbers. pipefault breaks a copy of your input on purpose, runs your transformation on it, and tells you whether the output still keeps its promises.

It runs on your machine or in CI, and needs no cloud account, service or credentials.

## Features

| Feature | What you get |
|---|---|
| **[Realistic faults](docs/scenarios.md)** | Repeated rows, missing values, changed schemas, late events, half-delivered files, wrong units, outliers |
| **[Contract checks](docs/configuration.md#how-checks-work)** | Rules for the output, plus a row-by-row comparison with the result from clean data |
| **[Drift checks](docs/detectors.md)** | Four detectors that say "not enough data" when a large difference could be chance |
| **Reproducible** | The same input, config, seed and versions inject the same faults |
| **Honest results** | A skipped check is never shown as a pass. With `matches_baseline`, a pass also says when the output changed |
| **Private by default** | Reports hold counts, column names, your settings and error locations, not your data values |
| **Polars, [pandas](#pandas) and [Spark](#spark-and-databricks)** | Your function takes and returns any of these dataframes |
| **[Built for CI](docs/github-actions.md)** | Clear exit codes, a report on the GitHub Actions summary page, and a pytest helper |

<details>
<summary><strong>Every fault, check and drift detector</strong></summary>

<br>

| | |
|---|---|
| **[Faults](docs/scenarios.md)** | |
| Repeated or missing data | `duplicate_rows`, `null_spike`, `empty_batch`, `truncated_batch` |
| Schema changes | `drop_column`, `add_column`, `rename_column`, `cast_column` |
| Late or unordered data | `late_events`, `shuffle_rows` |
| Changed values | `numeric_shift`, `category_shift`, `outliers` |
| **[Checks](docs/configuration.md#how-checks-work)** | `not_null`, `unique`, `matches_baseline`, `row_count`, `column_exists`, `allowed_values`, `numeric_range`, `schema_matches` |
| **[Drift detectors](docs/detectors.md)** | `ks`, `psi`, `jensen_shannon`, `robust_zscore` |

</details>

## Quickstart

You need Python 3.11 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pipefault
pipefault demo
```

On Windows, use `python` instead of `python3`, and activate with `.venv\Scripts\activate`. If PowerShell refuses to run it, use Command Prompt.

The demo breaks two versions of a small pipeline on made-up orders. When some orders arrive twice, the first passes the usual checks and still gets revenue wrong. The second gets it right.

## Usage

**1. Point it at a function** that takes a Polars dataframe and returns one. It can also be [pandas](#pandas) or [Spark](#spark-and-databricks):

```python
# pipelines/orders.py
import polars as pl


def transform(orders: pl.DataFrame) -> pl.DataFrame:
    return orders.group_by("customer_id").agg(revenue=pl.col("amount").sum())
```

**2. Give it some test data.** This makes 100 orders from 10 customers. Run it from the folder that holds `pipelines`:

```python
# make_data.py
from pathlib import Path

import polars as pl

Path("data").mkdir(exist_ok=True)
pl.DataFrame(
    {
        "order_id": range(100),
        "customer_id": [f"c{i % 10}" for i in range(100)],
        "amount": [float(i) for i in range(100)],
    }
).write_parquet("data/orders.parquet")
```

**3. Describe the faults and the contract** in `pipefault.yaml`. pipefault can suggest one:

```bash
pipefault init pipelines.orders:transform data/orders.parquet
```

This runs your function twice, looks for the columns that identify a row of its result, and picks faults and checks that fit. Its guesses are marked `GUESS`, so read them. It never overwrites a file. You can also write the config yourself:

```yaml
version: 1

pipeline:
  callable: pipelines.orders:transform
  input: data/orders.parquet      # Parquet or CSV test data

scenarios:
  - type: duplicate_rows          # a retry sends some orders twice
    fraction: 0.05

  - type: cast_column             # amounts arrive as text
    column: amount
    to: String
    expect: rejection             # stopping with an error is the right response

assertions:
  - type: unique
    columns: [customer_id]

  - type: matches_baseline        # repeated orders must not change the result
    keys: [customer_id]
```

**4. Run it** with `pipefault run`. The config above gives:

```text
 FAILED  1 of 2 scenarios failed
 pipelines.orders:transform on data/orders.parquet

 ✓ passed   clean input     100 rows in, 10 rows out

 ✗ failed   duplicate_rows  Appended copies of 5 rows
              ✗ failed   matches_baseline(customer_id): values differ in revenue (4 rows)
              ✓ passed   1 other check

 ✓ passed   cast_column     Converted column 'amount' from Float64 to String
              rejected the faulted input with InvalidOperationError, as expected
              InvalidOperationError at pipelines/orders.py:6

 1 failed, 1 passed
```

In a terminal, results are in colour. Set `NO_COLOR=1` to turn that off.

To see which rows are wrong, add `-i`. Move with the arrow keys and press Enter to open a result. This is the first pipeline of `pipefault demo`:

```text
 FAILED  2 of 2 scenarios failed
╭──────────────────────────────────────────────────────────────────────────╮
│   ✓ passed   clean input     500 rows in, 40 rows out                    │
│ > ✗ failed   duplicate_rows  Appended copies of 25 rows                  │
│                                                                          │
│     ✗ failed   matches_baseline(customer_id): values differ in orders    │
│                (18 rows), revenue (18 rows)                              │
│                                                                          │
│     customer_id   column   clean   with fault                            │
│     customer-001  orders   12      14                                    │
│     customer-001  revenue  562.75  694.16                                │
│     customer-003  orders   12      13                                    │
│     customer-003  revenue  756.47  815.16                                │
│     and 16 more rows                                                     │
│                                                                          │
│     ✓ passed   not_null(customer_id): no nulls                           │
│     ✓ passed   unique(customer_id): no duplicates                        │
│                                                                          │
╰─────────────────────────────── more below ───────────────────────────────╯
 ↑↓ move   enter open or close   q quit
```

These rows hold values from your data. They appear only on this screen, never in a report.

Every customer is still unique, so an ordinary check passes. But four customers now have the wrong revenue. Counting each order once fixes it:

```python
return orders.unique("order_id").group_by("customer_id").agg(revenue=pl.col("amount").sum())
```

**In pytest**, the same suite is one test:

```python
from pipefault.testing import check_suite


def test_orders_pipeline():
    check_suite("pipefault.yaml")
```

It fails when `pipefault run` would. If the suite checked nothing, the test is skipped rather than passed.

**In GitHub Actions**, a blocking failure fails the job. Start from the [example workflow](examples/github-actions/pipefault.yml) and its [guide](docs/github-actions.md).

### pandas

Install the extra, and name the engine:

```bash
pip install "pipefault[pandas]"
pipefault init pipelines.orders:transform data/orders.parquet --engine pandas
```

That writes `engine: pandas` into the config. An index with a name, as after `groupby`, counts as columns of the result. The [guide](docs/configuration.md#pandas) says what else to expect.

### Spark and Databricks

With `engine: spark`, your function takes and returns a Spark dataframe instead:

```yaml
pipeline:
  callable: pipelines.revenue:hardened_revenue
  input: orders.parquet
  engine: spark
```

It runs on a small Spark on your own computer, which needs Java 17 or 21. Install it with:

```bash
pip install "pipefault[spark]"
```

Try the [Spark example](examples/spark_orders). The [Databricks guide](docs/databricks-guide.md) shows how to move logic out of a notebook to test it, and what a local test cannot prove. pipefault never connects to a workspace. The example's functions also gave the right results in one, on serverless compute.

## How it works

```mermaid
flowchart TD
    config["pipefault.yaml"] --> valid{"Is the config valid, and<br/>can every fault be injected?"}
    input[("Input data")] --> valid
    valid -- no --> exit2(["Exit 2: config error"])
    valid -- yes --> clean["<b>Clean run</b><br/>your function, then every check"]
    clean -- "contract broken:<br/>exit 3, no faults tried" --> report
    clean -- contract holds --> scenario

    subgraph scenario ["Each scenario, from clean input"]
        inject["Inject one fault<br/>into a copy"] --> transform["Run your function"]
        transform --> check["Check the output and<br/>compare it with the clean run"]
    end

    reference[("Reference data<br/>(optional)")] -.-> drift["Drift checks"]
    input -. clean input .-> drift
    scenario -. faulted input .-> drift
    scenario --> report["<b>Verdict</b><br/>console, JSON, Markdown,<br/>GitHub Actions summary"]
    drift -.-> report
```

The clean run comes first, so a pipeline that was already broken is never blamed on a fault. If your function raises an error under a fault, that is a finding about your pipeline. If pipefault itself fails, the run says it proves nothing.

## More detail

<details>
<summary><strong>Exit codes</strong></summary>

<br>

| Exit code | Meaning |
|---|---|
| 0 | No blocking failure. Warnings and skipped checks are still shown |
| 1 | A blocking check failed, or the pipeline crashed, under a fault. Or a blocking drift check found drift in the clean input |
| 2 | The configuration is wrong |
| 3 | The pipeline fails its contract on clean input, so no faults were tried |
| 4 | pipefault itself or its environment failed |

</details>

<details>
<summary><strong>Checking whether the input has changed</strong></summary>

<br>

A `drift` section in `pipefault.yaml` compares the input with data from a period you trust:

```yaml
drift:
  reference: data/reference.parquet
  checks:
    - type: psi
      columns: [amount, status]
```

pipefault also runs each check on the faulted inputs, and reports which faults it noticed. Drift is a warning unless you set `blocking: true`. The [guide](docs/detectors.md) helps you choose a detector and a threshold.

</details>

<details>
<summary><strong>Benchmark: how often does a common drift rule raise a false alarm?</strong></summary>

<br>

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

The price is that real drift in small samples is often reported as "not enough data" too. The [guide](docs/detectors.md) shows how much each detector catches.

This is synthetic data: 10 bins, normally distributed numbers, seed 0, NumPy and other versions as in the [report](benchmarks/results/report.md). To run it again, set up a [development copy](CONTRIBUTING.md#set-up), then:

```bash
python -m benchmarks.run --seed 0 --trials 1000
```

</details>

<details>
<summary><strong>Troubleshooting</strong></summary>

<br>

| What you see | What to do |
|---|---|
| `BASELINE INVALID` | Your function or a check fails on clean input. The lines under `clean input` say which. Checks look at your function's *output*, so they need output column names |
| `column '...' is not in the input` | Faults change the *input*, so they need input column names |
| `gives different results on identical input` | `matches_baseline` needs repeatable output. Remove random values and current times from it |
| `no assertion applies to this scenario` | Add a check that covers it. By default, `matches_baseline` covers only repeated and shuffled rows. A `scenarios` list replaces that default, so name every scenario you want compared, including those |
| `skipped`, `nothing was checked` | The output had no values to check. To forbid empty output, add `row_count` with `min: 1` |
| An error without its details | Run again with `--include-error-messages`. The text can quote your data |

Paths and imports start from the config file's folder. Each run writes `report.json` and `report.md` to `.pipefault/runs/` there.

</details>

## Limits and safety

> [!WARNING]
> pipefault runs the function you name, with your permissions. Use it only with code you trust and with test data. It does not stop that function from writing to a database or a remote path.

- **Your input file is never modified by pipefault.** If it changes while a run is in progress, the run is reported as an error.
- **Code that kills the process gets no report.** pipefault catches crashes and `sys.exit()`, but not `os._exit()` or a crash in native code. In CI, a missing report means nothing was checked, whatever the exit code.
- **Test data must fit in memory,** and scenarios share one Python process. State your code keeps in global variables carries over from one scenario to the next.
- **Reports leave out data values.** They hold counts, column names, your settings and the location of errors. If your pipeline turns values into column names, as a pivot does, those names appear. The text of exceptions is included only with `--include-error-messages`, because it can quote your data. `pipefault run -i` shows values on your screen, and saves none.

## Project status

Early development: the configuration format may still change. pipefault works with Polars, pandas and Spark dataframes. It is tested on Spark 3.5, 4.0, 4.1, 4.2 and 4.3, and on pandas 2.2 and 3. The [design document](docs/superpowers/specs/2026-12-24-foundation-design.md) explains the decisions and what comes next.

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers the setup and the checks to run. Report security problems as [SECURITY.md](SECURITY.md) describes. The [changelog](CHANGELOG.md) lists what each version changed.

## Licence

[Apache-2.0](LICENSE)
