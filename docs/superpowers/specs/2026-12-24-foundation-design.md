# Foundation design

- Status: Approved by the maintainer on 2026-12-24
- Date: 2026-12-24
- Based on: `PROJECT_SPEC.md`. Where this document differs, it says so in section 3.

## 1. What we are building and why

A pipeline can finish successfully and still produce wrong numbers. This tool lets a data engineer inject a realistic fault into a pipeline's input, run their own transformation on it, and see whether the output still honours the contract they declared. It runs locally and in CI, with no cloud account.

A second, separate part measures how well common drift detectors notice known changes.

**Success:** an engineer installs it, points it at one function, and within five minutes sees a specific, believable failure that their existing checks would have missed.

**Failure, even if everything works:** a report that says "passed" when nothing was really checked, or statistics that look rigorous and mislead.

**Not in the first release:** hosted service, dashboard, remote data access, notebook execution, LLM features (spec section 2.2 stands in full).

## 2. Approaches considered

| Approach | For | Against |
|---|---|---|
| **A. One internal Polars frame, engines convert at the edge (chosen)** | Each fault is written once; the same seed gives the same rows on every engine; a new engine is one small adapter | Test data must fit in memory |
| B. Native faults per engine | Handles very large data | Twice the code and tests; Spark row order makes identical seeded faults hard to guarantee |
| C. pytest plugin first, no config file | Smallest build | No standalone CI gate or report, which is the core workflow in the spec |

Reasoning for A over B is in `docs/adr/0001-polars-internal-frame.md`.

## 3. Where this differs from the specification

### 3.1 Behaviour the spec leaves broken or ambiguous

1. **Absolute checks miss the most important failures.** If duplicates inflate a revenue total, `not_null` and `unique` on the aggregated output still pass. We add `matches_baseline`: under this fault, the output must equal the output from clean input, within a tolerance. It moves into Milestone 1 because it is what makes the demo convincing.
2. **Some faults should be rejected.** When a required column disappears, raising a clear error is the right behaviour, yet the spec would count it as a failure or a harness error. Each scenario gets `expect: contract` (default) or `expect: rejection`.
3. **Crashes need an owner.** The user's transform raising on faulted input is a *failed scenario*. The same transform raising on clean input makes the *baseline invalid*. Only our own code or environment failing is an *error*.
4. **Checks can pass on nothing.** Any check on values that finds no values to check is `skipped`, never passed, and a scenario where every check was skipped is itself `skipped`. `row_count` with a minimum is how a user forbids empty output.
5. **Drift checks need a defined comparison.** They compare a reference dataset with the pipeline's *input*, not its output. Only drift on the unmodified input can block a build. On faulted inputs, the report states whether the detector noticed the injected change.
6. **"Late arrivals" is two different faults.** In a single batch, a late record is one whose event time is older than the rest. `late_events` moves event times back; `shuffle_rows` changes order only.
7. **`shift: 2.0` has no unit.** It becomes `shift_std`, in standard deviations of the clean column.
8. **Detection latency has no meaning for a one-off comparison.** The benchmark measures it on a sequence of batches with a known change point, as the number of batches until the first alarm.
9. **Precision and F1 depend on how many shifted cases we choose to generate.** The benchmark leads with true- and false-positive rates and gives precision and F1 alongside the stated mix.
10. **Robust Z-score finds outliers, not drift.** It is scored only on outlier cases, and detectors are not run on column types they do not support.

### 3.2 PSI thresholds need a sample-size warning

The usual rule, PSI above 0.20 means drift, breaks on small samples. This simulation drew both sides from the same normal distribution, so every alarm is false. It used equal sample sizes, 10 bins at the reference deciles and 4,000 trials per size:

| Rows per side | False alarms, adding 0.5 to each bin | False alarms, flooring empty bins at 0.0001 | Chi-square approximation |
|---|---|---|---|
| 50 | 73.8% | 85.2% | 83.4% |
| 100 | 30.4% | 39.5% | 35.1% |
| 200 | 1.4% | 2.2% | 1.8% |
| 500 | 0 of 4,000 | 0 of 4,000 | under 0.01% |

The last column treats `PSI / (1/n + 1/m)` as chi-square with `bins - 1` degrees of freedom. It is a large-sample approximation, and roughest where bins are sparse. The detector reports this estimated false-alarm rate beside every PSI result and warns when it exceeds 1%.

These figures come from an exploratory script (seed 0). The committed [benchmark](../../../benchmarks/results/report.md) has reproduced each of them within two standard errors, and is the only source for published numbers.

**Decided in Milestone 3:** a PSI above the threshold that chance could explain is "not enough data" and shown as skipped. It is neither drift nor a pass.

### 3.3 Things removed or postponed

| Item | Decision | Reason |
|---|---|---|
| `no_duplicate_keys` | Removed | Same as `unique` on several columns |
| `stage` on assertions | Removed | Checking the input would test our fault, not the pipeline |
| `report.formats`, `include_row_samples` | Removed | Both formats are always written; row samples are not planned |
| Per-scenario engine declarations | Removed | Unnecessary with approach A |
| `report --latest` command | Postponed | `run` prints the result and writes Markdown |
| PyArrow as a core dependency | Removed | Polars reads and writes Parquet and CSV itself |
| pytest helper, `init` command | Placed in Milestone 2 | The spec requires them but assigns no milestone |

### 3.4 Name

`faultline` is taken on PyPI by a tool for silent-failure testing of AI agents, close enough to confuse people and to clash on import. The package, import, command and config file are therefore called **`pipefault`**, which had no PyPI package and no GitHub repository with that name on 2026-12-24.

## 4. Public contracts

### 4.1 Transformation

```python
def transform(df: pl.DataFrame) -> pl.DataFrame: ...
```

One dataframe in, one out. The callable is named as `package.module:function`. The config file's directory is added to the import path, and relative paths are resolved from it. The callable runs in our process with the user's permissions, so the documentation says to load only trusted project code.

### 4.2 Configuration

```yaml
version: 1

pipeline:
  callable: pipelines.orders:transform
  engine: polars
  input: data/orders.parquet

run:
  seed: 42
  output_dir: .pipefault/runs

scenarios:
  - type: duplicate_rows
    fraction: 0.05

  - type: null_spike
    id: missing-customers          # optional; defaults to the type, must be unique
    columns: [customer_id]
    fraction: 0.15

  - type: drop_column
    column: amount
    expect: rejection

assertions:
  - type: not_null
    columns: [customer_id]

  - type: unique
    columns: [customer_id]

  - type: matches_baseline
    keys: [customer_id]
    scenarios: [duplicate_rows]    # which faults this check applies to
```

Unknown keys, unknown scenario ids and scenarios with no applicable check are errors. Every error names the exact path, for example `scenarios[1].fraction`. The `drift` section is described in [`docs/detectors.md`](../../detectors.md).

Every assertion also accepts `blocking` (default `true`) and either `scenarios` or `exclude_scenarios`. By default an assertion applies to every scenario. `matches_baseline` is the exception: it defaults to `duplicate_rows` and `shuffle_rows`, the faults a correct pipeline should absorb completely.

A scenario with `expect: rejection` needs no assertions, because the exception is the check.

#### Scenarios

| Type | Settings (defaults in brackets) | Effect |
|---|---|---|
| `duplicate_rows` | `fraction`, `keys` [none] | Appends exact copies of sampled rows. With `keys`, samples distinct key values and copies all their rows |
| `null_spike` | `columns`, `fraction` | Nulls that share of each column's non-null values, sampled separately for each column. A column that is already all null is a configuration error |
| `drop_column` | `column` | Removes it |
| `add_column` | `column`, `value` | Adds a constant column |
| `rename_column` | `column`, `to` | Renames it |
| `cast_column` | `column`, `to` | Converts the type. Values that cannot convert are a configuration error unless `invalid: null` is set |
| `late_events` | `column`, `delay`, `fraction` | Moves sampled event times back by `delay` |
| `shuffle_rows` | none | Changes row order only |
| `numeric_shift` | `column`, `shift_std` [0], `scale` [1], `multiply_by` | Shifts and scales around the clean mean, or multiplies, as a change of unit does |
| `category_shift` | `column`, `to`, `fraction` | Replaces sampled values with `to`, which may be a new category |
| `outliers` | `column`, `fraction`, `magnitude` [10], `direction` [`both`] | Sets sampled values to the median plus or minus `magnitude` robust standard deviations |
| `empty_batch` | none | Keeps the columns, removes every row |
| `truncated_batch` | `keep_fraction` | Keeps the first rows, as an interrupted load would |

#### Assertions

| Type | Settings | Notes |
|---|---|---|
| `not_null` | `columns` | |
| `unique` | `columns` | Rows with a null in these columns are ignored; use `not_null` for those |
| `matches_baseline` | `keys`, `relative_tolerance` [1e-9], `absolute_tolerance` [1e-9] | See 4.5 |
| `row_count` | `min`, `max` (at least one) | Usually needs `exclude_scenarios` for batch faults |
| `column_exists` | `columns` | |
| `allowed_values` | `column`, `values` | Nulls are ignored |
| `numeric_range` | `column`, `min`, `max` (at least one) | Nulls are ignored; NaN fails |
| `schema_matches` | `columns` as a name-to-type map, `allow_extra` [false] | |

### 4.3 Internal interfaces

```python
class Scenario(BaseModel, frozen=True, extra="forbid"):
    type: str
    id: str
    expect: Literal["contract", "rejection"] = "contract"
    def apply(self, frame: pl.DataFrame, rng: np.random.Generator) -> Injection: ...

@dataclass(frozen=True)
class Injection:
    frame: pl.DataFrame
    rows_affected: int
    columns_affected: tuple[str, ...]
    summary: str                   # contains no data values
    # the runner records validated settings and row counts before and after

class Assertion(BaseModel, frozen=True, extra="forbid"):
    type: str
    blocking: bool = True
    scenarios: tuple[str, ...] | None = None
    def evaluate(self, output: pl.DataFrame, baseline: pl.DataFrame) -> AssertionResult: ...

class Engine(Protocol):
    name: str
    versions: dict[str, str]       # for the report
    def check_input(self, frame: pl.DataFrame) -> None: ...  # refuses what it cannot pass on
    def to_native(self, frame: pl.DataFrame) -> Any: ...
    def to_polars(self, result: Any) -> pl.DataFrame: ...
    def problem(self) -> str | None: ...                     # why it can run nothing more
    def is_breakdown(self, error: BaseException) -> bool: ...  # never a deliberate rejection
    def close(self) -> None: ...                             # undoes its changes to the process
```

The validated config entry *is* the scenario or assertion object. A Pydantic discriminated union on `type` replaces a separate registry.

### 4.4 Results and exit codes

| Level | Possible results |
|---|---|
| Assertion | `passed`, `failed`, `warning` (failed but not blocking), `skipped`, `error` |
| Scenario | the same five; the first that applies of `error`, `failed`, `warning`, `passed`, `skipped` |
| Suite | `passed`, `failed`, `warning`, `skipped`, `baseline_invalid`, `error` |

When several exit codes apply, the first match in this order wins:

| Exit code | Meaning |
|---|---|
| 2 | Invalid configuration or command usage, including a callable that cannot be imported or a scenario column missing from the input. Checked before anything runs |
| 3 | Baseline invalid: the pipeline raises, or fails a blocking check, on clean input |
| 4 | Harness or environment error |
| 1 | A blocking check failed, the pipeline crashed, or it returned something other than a dataframe, under a fault. Or a blocking drift check found drift in the clean input |
| 0 | None of the above. Warnings and skips are allowed and always shown |

- The baseline is checked against every assertion, whatever scenarios it is limited to. If the baseline is invalid, the faults do not run and are listed as not run.
- A crash is always blocking. An assertion whose column is missing from the output has `failed`.
- **`expect: rejection`** passes when the transform raises an ordinary exception. Import, memory and recursion errors do not count. If it returns normally, the scenario has `failed`. An optional `error: ColumnNotFoundError` requires that type. Without it, an incidental crash counts, because stopping loudly is safe; the report names the exception type so the reader can judge.

### 4.5 `matches_baseline`

- Rows are matched on `keys`, with null keys matching each other. Row order and column order are ignored.
- Missing keys, extra keys, duplicate keys, a changed set of columns or a changed type all fail.
- Floats match within either tolerance. Everything else must be equal. Null equals null and NaN equals NaN, but null does not equal NaN.
- The clean input runs twice when this assertion is present. If the two outputs differ, or the clean output has duplicate keys, the baseline is invalid. Otherwise a random transform would be blamed on the fault.
- A scenario that passes, warns or is skipped without this check still gets the comparison, added to its reason as information. It never changes a status. Otherwise a pass can hide wrong output.
- The report gives counts and column names, never values.

## 5. Rules that hold everywhere

- **Reproducibility.** Each scenario's random generator is derived from the run seed and a SHA-256 of the scenario id, so adding or reordering scenarios does not change the others. NumPy can change its random streams between versions, so the report records versions of this tool, Python, NumPy and Polars.
- **Exact counts.** `fraction` must be above 0 and at most 1. It selects that share of rows without replacement, rounded to the nearest whole row with halves rounded up, and never fewer than one. A scenario that needs rows and gets an empty input is a configuration error.
- **Input safety.** The input file is hashed before and after a run, and a mismatch is an error. Each scenario receives its own copy.
- **Privacy.** Persisted reports contain no data values. Exceptions are reported by type and location in the user's code. Including the message needs `--include-error-messages`, because messages often quote data. Paths are written relative to the config file, or as the file name only when outside its folder, so they do not reveal usernames. Configuration errors follow the same rule; a path to the config file itself is relative to the working directory.
- **Run directories.** Each run writes `<output_dir>/<UTC time>-<random suffix>/report.json` and `report.md`, and never overwrites. Everything that varies between identical runs (run id, times, durations) sits in one `run` block. The rest of the JSON is identical for the same input, config and versions.
- **Reports.** JSON carries a `schema_version`. The GitHub summary is shortened to fit GitHub's size limit and says when it was.
- **Isolation limit.** Scenarios share one Python process, so module-level state in user code can leak between them. This is documented, not solved, in the first release.

## 6. Tooling

| Area | Choice |
|---|---|
| Python | 3.11 and newer; CI tests the oldest and newest supported versions |
| Runtime dependencies | Polars, NumPy, SciPy (from Milestone 3), Pydantic, PyYAML, Typer |
| Optional extra | `pyspark` |
| Build | Hatchling, `src` layout |
| Development | pytest, Hypothesis, Ruff, mypy in strict mode, in a project-local `.venv` |
| Licence | Apache-2.0 proposed, for its explicit patent grant |

The current NumPy and SciPy releases need Python 3.12, so Python 3.11 users get slightly older versions. Lower bounds must allow that.

The Spark tests need Java 17, 21 or 25. CI runs them on the Spark versions of the current Databricks runtimes: 3.5, 4.0, 4.1, 4.2 and 4.3.

While the repository is private, pull requests run on Linux only. Windows and macOS run before a release, because GitHub bills those minutes at a higher rate.

## 7. Milestones

Each slice is one branch and one pull request: failing test, implementation, whole suite, `quality-reviewer`, orchestrator check, maintainer merge. A step-by-step test-first plan is written for each milestone just before it starts, so later plans use what earlier ones taught us.

### Milestone 0: skeleton

- **Files:** `pyproject.toml`, `src/pipefault/__init__.py`, `src/pipefault/cli.py` (`--version` only), `tests/unit/test_cli.py`, `.github/workflows/ci.yml`, `README.md` (status and purpose only), `LICENSE`
- **Tests:** the installed command prints its version
- **Accepted when:** a clean virtual environment installs the package, and tests, Ruff and mypy pass locally and in CI

### Milestone 1: first vertical slice

- **Files:** `config.py`, `models.py`, `runner.py`, `loading.py`, `engines/{base,polars}.py`, `scenarios/{base,duplicates,null_spike}.py`, `assertions/{base,builtins}.py`, `reporting/{json,markdown}.py`, `demo/`, and matching tests
- **Demo:** customer revenue from synthetic orders. A naive transform passes `not_null` and `unique` but overstates revenue when orders are duplicated, and `matches_baseline` catches it. A hardened transform passes. The demo exits 0 because it did what it set out to show.
- **Tests:** config errors name their path; scenario properties; same seed gives the same report outside the `run` block; crash ownership (3.1, item 3); empty output is skipped, at assertion, scenario and suite level; every `matches_baseline` rule in 4.5; input file unchanged; demo end to end
- **Accepted when:** `pipefault demo` and `pipefault run` work from a clean install, and exit codes 0 to 4 are each covered by a test

### Milestone 2: full fault set and CI contract

- **Files:** `scenarios/{schema,events,distribution,outliers,batch}.py`, remaining assertions, `reporting/github.py`, `init` command, `testing.py` (the pytest helper), `docs/{configuration,scenarios,github-actions}.md`, example workflow
- **Scenarios:** `drop_column`, `add_column`, `rename_column`, `cast_column`, `late_events`, `shuffle_rows`, `numeric_shift`, `category_shift`, `outliers`, `empty_batch`, `truncated_batch`
- **Assertions:** `row_count` (min and max), `column_exists`, `allowed_values`, `numeric_range`, `schema_matches`
- **Tests:** shared property suite over every scenario; summary written to a fake `GITHUB_STEP_SUMMARY`; pytest and CLI agree
- **Accepted when:** the example workflow fails a real pull request on a blocking failure and passes on a warning

### Milestone 3: detectors and benchmark

- **Files:** `detectors/{base,ks,psi,jensen_shannon,robust_zscore}.py`, `drift` support in config, runner and reports, `benchmarks/{generate,run,metrics}.py`, `docs/detectors.md`
- **Tests:** expected values from hand calculation or SciPy; normal, shifted, constant, tiny and null-heavy data; metrics against known confusion matrices; the PSI table in 3.2 reproduced
- **Accepted when:** one command regenerates every published number from a stated seed, with confidence intervals, and `docs/detectors.md` explains how to compare many columns without a flood of false alarms

### Milestone 4: Spark and Databricks

The specification says Synapse. The maintainer chose Databricks on 2026-12-25; both run PySpark, and the engine is the same for either.

- **Files:** `engines/spark.py`, `examples/spark_orders/`, `docs/databricks-guide.md`
- **Tests:** same config and seed give the same verdicts on Polars and Spark; type round trips; lazy user errors attributed to the pipeline; explicit skip without Spark or Java
- **Accepted when:** tests pass on local Spark, on versions checked at that time against what Databricks currently runs, and the guide states what local testing cannot prove

### Milestone 5: release

- **Files:** full `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `SECURITY.md`, release workflow
- **Checks:** clean installs on Linux, macOS and Windows; dependency licences; security review; someone new follows the quickstart
- **Accepted when:** every item in spec section 9.2 has evidence. Making the repository public and publishing to PyPI are the maintainer's actions.

## 8. Delegation

| Stays with the orchestrator (Opus) | Goes to Sonnet agents |
|---|---|
| Config schema, result models, runner, CLI, exit codes | Scenario modules: `fault-injection` |
| Interfaces in 4.3, integration, dependencies | Engines, loading, examples: `data-engineering` |
| Statistical claims made in public documents | Detectors, benchmark code: `statistics` |
| Final review | Diff review: `quality-reviewer` |

In Milestone 1 the orchestrator writes the interfaces and one scenario first. After that, the second scenario, the assertions and the reports can run in parallel because they touch separate files.

## 9. Left to the builder

Internal helper names, message wording, Markdown layout and test file organisation, within the rules above.
