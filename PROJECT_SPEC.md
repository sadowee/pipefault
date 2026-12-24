# Faultline — Project Specification for Claude Code

**Document type:** Product + technical specification  
**Working name:** Faultline (verify package, CLI and GitHub name availability before publishing)  
**Primary language:** Python  
**Primary users:** Data engineers, analytics engineers and ML/data scientists  
**Primary goal:** Build a useful open-source tool that tests data-pipeline resilience against realistic data failures and provides statistically grounded evaluation of data-drift detectors.

---

# 0. Instructions to the Claude Code orchestrator

You are the **Opus lead engineer and orchestrator** for this project. You are responsible for architecture, sequencing, technical decisions, agent delegation, reviewing agent output, integration and final quality. Delegate bounded implementation and research tasks to Sonnet subagents defined under `.claude/agents/`.

## Required working method

1. Start by reading this complete specification and the installed project instructions/skills.
2. Use the installed Superpowers workflow. Start with its brainstorming/design skill, then produce an architecture and implementation plan. Use its writing-plans, subagent-driven-development, TDD, systematic-debugging and code-review workflows when relevant.
3. Before changing code, inspect the repository, installed toolchain and environment. Do not assume the repo is empty or that dependencies are installed.
4. Present a short design/plan checkpoint to the human before substantial implementation. Do not silently make broad architectural choices that contradict this specification.
5. Implement in small vertical slices. For every behaviour, write a failing test first, run it to prove it fails, implement the smallest complete change, and rerun the relevant tests.
6. Use Sonnet agents only for clearly bounded, independent tasks. You own shared interfaces, architecture, integration and final review.
7. Avoid multiple agents editing the same files. Give each implementation agent explicit file ownership and ask it to report changed files, tests run, assumptions and unresolved issues.
8. Never claim a test, benchmark, package build or integration ran unless you actually ran it and observed the result.
9. Prefer a small working product over an elaborate framework. Do not add services, databases, dashboards or abstractions without a demonstrated need.
10. Do not access or use any real employer/customer data, credentials, Azure workspace, private repository or company infrastructure. All demonstrations must use generated synthetic data.

## Initial actions

- Inspect `python --version`, `git --version`, `claude --version`, installed Java (only if Spark is to be tested), and the current repository state.
- Check whether `faultline` is already used by an unrelated package/repository. If it is, retain the working project name in this spec but choose a distinct import/package/CLI name before publication and document the choice.
- Create a concise architecture decision record for the initial engine/API choices.
- Create the project skeleton and the custom Sonnet agent definitions described in Section 10.
- Do not enable experimental agent teams by default. Use ordinary Claude Code subagents for this project initially.

---

# 1. Product summary

## 1.1 One-line description

**Faultline is a developer-first data-pipeline resilience testing tool that injects reproducible data failures, runs a developer's transformations against the altered data, and reports whether the pipeline's declared data contracts still hold.**

It also includes a controlled statistical benchmark suite for evaluating how well common data-drift and anomaly-detection methods detect known changes.

## 1.2 Problem

A data pipeline can complete successfully while producing incorrect or misleading output. Traditional CI often establishes that code imports, notebook artifacts are valid, and jobs can execute. It does not necessarily establish that transformations behave safely when upstream data changes.

Realistic examples:

- A source begins emitting duplicate event or transaction IDs.
- A previously populated identifier becomes null for a material share of rows.
- A column changes type, is renamed, disappears or gains an unexpected value.
- Events arrive late or out of order.
- A batch is empty, incomplete or unexpectedly smaller than normal.
- A numeric or categorical feature distribution shifts materially.
- An extreme value or new category reaches a downstream transformation.

Faultline should make these situations reproducible and testable in local development and CI.

## 1.3 Target user and workflows

### Data engineer

A developer has a transformation function or pipeline component. They define how to load it, which synthetic faults to test, and which invariants must hold after processing. They run Faultline locally or from CI. A failing test exits non-zero and explains which scenario broke which invariant.

### Analytics / ML engineer

A developer wants to understand whether drift detectors are useful for a particular kind of data change. They run seeded experiments against known synthetic shifts and compare precision, recall, F1, false-positive rate and detection latency.

### Team using Synapse / Databricks / Spark

A team extracts reusable transformation logic from a notebook into importable Python modules. Faultline runs those transformations locally against synthetic data using local PySpark. This gives rapid, low-cost PR feedback without requiring every test to launch a managed cloud Spark cluster. A later optional integration can run tests in a dedicated isolated workspace.

## 1.4 Product principles

- **Local-first:** a first run must not require Azure, a cloud account, Kubernetes, Airflow or a hosted service.
- **Deterministic:** all stochastic scenarios accept a seed; same input, scenario and seed should produce the same result.
- **Safe by default:** never connect to or mutate production resources; never require credentials for the demo or normal test flow.
- **Framework-friendly:** integrate with pytest and ordinary GitHub Actions rather than replacing them.
- **Explainable:** reports identify the injected fault, observed effects, failed invariants and relevant evidence.
- **Statistically honest:** report sample sizes, assumptions, thresholds and effect sizes; do not treat a p-value as proof of practical importance.
- **Small surface area:** support a few data formats and engines well before adding integrations.

---

# 2. Scope and release boundaries

## 2.1 MVP (first public release)

The first release must deliver the following end-to-end workflow:

1. Install the package in a local Python environment.
2. Run a synthetic demonstration without external data or services.
3. Load a local CSV or Parquet dataset.
4. Call an importable user transformation function through a documented adapter contract.
5. Generate reproducible fault variants from the input dataset.
6. Run the transform against the baseline and each fault variant in isolation.
7. Evaluate configured postconditions/data invariants on each output.
8. Optionally compare data distributions and run statistical drift detectors.
9. Produce JSON and readable Markdown reports.
10. Exit with a predictable code that a CI pipeline can use as a quality gate.
11. Provide a GitHub Actions example that writes the report to `$GITHUB_STEP_SUMMARY` and fails the check when a configured blocking invariant fails.
12. Include a realistic synthetic PySpark example and document how to adapt the pattern for Synapse notebooks.

## 2.2 Explicitly out of scope for MVP

Do not build these in the first release:

- A hosted SaaS product, accounts, billing or a cloud control plane.
- A large React dashboard or mandatory Streamlit UI.
- A general-purpose replacement for Great Expectations, Pandera, Soda, dbt tests or pytest.
- A replacement for Spark, Synapse, Databricks, Airflow or orchestration products.
- Automatic deployment into a user's Azure/Synapse workspace.
- Production data access, production fault injection or automatic mutation of remote tables.
- A general-purpose LLM or AI chatbot.
- Kafka, Kubernetes, Terraform or cloud resource provisioning.
- Automatic parsing/execution of arbitrary notebook files as the only supported way to invoke a pipeline.
- A promise that a statistical detector can discover every possible data defect.

## 2.3 Post-MVP candidates

Only consider these after the local-first MVP is useful and tested:

- PySpark adapter and examples if not already stable in MVP.
- Optional isolated Synapse/Databricks validation-workspace integration.
- Additional engines (DuckDB, Pandas, Polars) based on user requests.
- More detectors and time-series/seasonality-aware drift methods.
- MLflow experiment tracking for benchmark runs.
- A composite GitHub Action or dedicated GitHub App if a CLI step is insufficient.
- Baseline history storage and scheduled monitoring.
- Data lineage context and impact analysis.

---

# 3. User experience and public interface

## 3.1 Intended first-run experience

The README should take a new user from clone/install to a completed demo in less than five minutes on a supported environment.

Proposed commands (finalise names after CLI design):

```bash
# Run a bundled synthetic demo; no Azure or real dataset required
faultline demo

# Create a starter configuration in a user's project
faultline init

# Run a configured resilience suite
faultline run --config faultline.yaml

# Inspect or render the latest report
faultline report --latest
```

Keep the command surface small. Do not implement commands that duplicate one another.

## 3.2 Configuration example

Design a versioned YAML configuration. The following is illustrative; refine it with a typed schema and validation errors that identify the exact config path.

```yaml
version: 1

project:
  name: orders-example

pipeline:
  engine: polars                 # pyspark is an optional engine extra
  callable: examples.orders:transform
  input: examples/data/orders.parquet

run:
  seed: 42
  output_dir: .faultline/runs
  scenarios:
    - name: duplicate_records
      enabled: true
      params:
        fraction: 0.05

    - name: null_spike
      enabled: true
      params:
        column: customer_id
        fraction: 0.15

    - name: late_arrivals
      enabled: true
      params:
        timestamp_column: event_timestamp
        delay_days: 3
        fraction: 0.20

    - name: numeric_distribution_shift
      enabled: true
      params:
        column: transaction_amount
        shift: 2.0

assertions:
  - type: unique
    column: transaction_id
    stage: output
    blocking: true

  - type: not_null
    column: transaction_id
    stage: output
    blocking: true

drift:
  enabled: true
  reference: examples/data/orders-reference.parquet
  tests:
    - method: psi
      columns: [transaction_amount]
      threshold: 0.20
      blocking: false

report:
  formats: [markdown, json]
  include_row_samples: false
  redact_values: true
```

Important: avoid making this sample config authoritative until its semantics are explicitly defined. In particular, distinguish between (a) data invariants that must hold after a pipeline transformation and (b) source-distribution changes that should trigger a drift alert. These are related but not identical checks.

## 3.3 Python adapter contract

The primary integration should be a normal Python callable. A user should be able to write a thin adapter around an existing transformation:

```python
# examples/orders.py

def transform(df):
    """Return the transformed dataframe; do not write to a remote sink."""
    ...
```

Faultline must:

- Import the configured callable in a controlled and documented manner.
- Pass a supported dataframe object according to the selected engine.
- Require the callable to return an output dataframe or a clearly documented result object.
- Use temporary isolated inputs/outputs per run/scenario.
- Never infer that a notebook is safe to execute just because it is present in the repository.
- Explain that configured Python callables execute user code and should only be loaded from trusted project code.

Keep pipeline invocation independent from the scenario engine and reporting layer.

---

# 4. Fault injection engine

## 4.1 Scenario model

Define a common scenario interface/protocol with:

- Stable scenario name and description.
- Typed/validated parameters.
- Declared supported dataframe engines.
- Seeded random generator passed in by the runner (no hidden global random state).
- A `transform_input` operation that returns a new dataset or a new isolated view; it must not mutate the caller's original input.
- Scenario metadata: seed, parameters, rows before/after, columns affected and an execution summary.
- A clear error for unsupported engine/parameter combinations.

Each scenario must be independently reproducible and tested.

## 4.2 MVP scenarios

Implement the smallest useful set that demonstrates different failure classes:

1. **Duplicate records:** duplicate a configured fraction of rows; support a key-aware variant that duplicates selected IDs.
2. **Null spike:** set a configured proportion of values in one or more columns to null.
3. **Schema mutation:** remove a column, add an unexpected column, rename a column or change a compatible/incompatible type. Treat these as distinct explicit mutations rather than one opaque random action.
4. **Late/out-of-order events:** change event ordering and/or event timestamps while preserving a record of the intended mutation.
5. **Distribution shift:** create a controlled numeric or categorical distribution change with a known ground-truth label.
6. **Outlier injection:** insert extreme values using a documented strategy.
7. **Empty/partial batch:** simulate an empty input or a truncated batch.

Do not implement every conceivable fault in the first pass. Prefer five polished scenarios over fifteen weak ones.

## 4.3 Fault safety and determinism

- Never overwrite the source file.
- Never write to a configured production/remote sink.
- Use temporary directories or unique run directories.
- Persist seed and parameters in every report.
- Test same-seed reproducibility.
- Preserve the original input and compare its content/metadata before and after a run.
- Fail closed on ambiguous or unsupported configuration rather than silently skipping a scenario.

---

# 5. Resilience assertions and run semantics

Fault injection alone is not useful. Faultline must define what counts as a successful response to each fault.

## 5.1 Assertions

Implement a small, well-documented initial assertion set:

- `not_null(column)`
- `unique(column or columns)`
- `row_count_min` / `row_count_max`
- `column_exists(column)`
- `allowed_values(column, values)`
- `numeric_range(column, min, max)`
- `no_duplicate_keys(columns)`
- `schema_matches` or a compact schema contract if required by the adapter

Use clear, machine-readable result objects. Do not silently drop bad rows inside Faultline to make assertions pass; it is the user's transformation under test.

## 5.2 Separate three outcomes

The report must not conflate these:

1. **Pipeline resilience:** did the user's transformed output satisfy the configured postconditions under this injected fault?
2. **Drift/anomaly detection:** did a detector identify the known or observed shift under its stated threshold?
3. **Execution validity:** did the test harness itself run correctly, or did an unsupported engine/configuration/crash prevent a valid result?

Use explicit result statuses such as `passed`, `failed`, `warning`, `skipped` and `error`. A skipped test must never be shown as passed.

## 5.3 Baseline run

Always run and report the unmodified baseline before the faulted cases. If the baseline itself fails required invariants, mark the suite as baseline-invalid and clearly distinguish this from a fault-induced regression.

---

# 6. Data science / statistical engine

The statistical component must be a real, testable scientific feature—not a decorative chart or a model trained without a research question.

## 6.1 MVP detector methods

Implement a small set with clear use cases and limitations:

- **Kolmogorov–Smirnov two-sample test:** numeric univariate distribution comparison.
- **Population Stability Index (PSI):** numeric/categorical binned distribution comparison, with explicit binning and zero-frequency handling.
- **Jensen–Shannon divergence:** categorical or discretised distribution comparison.
- **Robust Z-score / MAD:** robust univariate outlier screening.

Use NumPy/SciPy where appropriate. Avoid pulling in a large ML stack unless the selected method requires it.

Do not add Isolation Forest, neural networks or deep learning to the MVP. They can be evaluated later if a benchmark establishes a meaningful need.

## 6.2 Statistical correctness requirements

- State the null/alternative hypothesis where relevant.
- Report sample size, statistic, p-value (where applicable), effect-size/divergence and threshold separately.
- Do not use p-value alone as the product's decision rule; a statistically significant but negligible shift should be explainable.
- Handle missing values explicitly and document whether they are excluded, binned or treated as their own category.
- Validate small sample sizes and degenerate/constant distributions.
- Define binning rules for PSI and Jensen–Shannon, including how empty bins are handled.
- Make thresholds user-configurable; do not present popular PSI threshold heuristics as universal laws.
- Add multiple-testing guidance if users compare many columns.
- Record detector method and parameters in the report so results can be reproduced.

## 6.3 Benchmark harness

Provide a reproducible benchmark command or script that:

1. Generates datasets from known distributions.
2. Creates labelled cases: no shift, mean shift, variance shift, new-category shift, class/category imbalance, outlier contamination and missingness increase.
3. Runs each detector across multiple seeds and sample sizes.
4. Records true positives, false positives, true negatives and false negatives.
5. Calculates precision, recall, F1, false-positive rate and detection latency; use confidence intervals where feasible.
6. Separates detector performance from pipeline-resilience assertion outcomes.
7. Produces a CSV/JSON result table and a concise report suitable for the README.

Never publish benchmark numbers unless they were generated by the committed benchmark code and can be reproduced. Document data-generation assumptions and detector thresholds.

## 6.4 Optional MLflow

Keep MLflow optional. Add it only after the benchmark harness is stable and there is a concrete need to compare experiment runs, parameters and metrics across revisions. The base install and quick demo must not require an MLflow server.

---

# 7. Data engineering architecture

## 7.1 Core design

Use a modular architecture with narrow interfaces:

- Configuration parsing/validation.
- Dataset loading and dataframe engine adapters.
- Scenario registry and fault injection.
- Pipeline callable execution.
- Assertion evaluation.
- Statistical detectors.
- Run orchestration and result models.
- Reporting (Markdown/JSON/GitHub Actions summary).
- CLI and pytest integration.

Avoid a heavyweight plugin framework in the first release. A small registry and Python protocols/interfaces are enough.

## 7.2 Proposed stack

| Area | Preferred technology | Notes |
|---|---|---|
| Language | Python 3.11+ | Confirm dependency/runtime compatibility before pinning versions. |
| Packaging | `pyproject.toml` | Modern editable install and optional extras. |
| CLI | Typer or Click | Choose one; do not build a custom CLI parser. |
| Config | Pydantic + YAML parser | Validate config with actionable messages. |
| Local dataframe engine | Polars + PyArrow | Fast local columnar execution and Parquet support. |
| Spark integration | PySpark optional extra | Local Spark testing; document Java/runtime requirements. |
| Statistics | NumPy + SciPy | Core statistical functions. |
| Testing | pytest + Hypothesis | Unit, integration and property-based tests. |
| Quality | Ruff + type checking | Pick one type checker and configure it consistently. |
| Reporting | Markdown + JSON | GitHub summary should not require a separate service. |
| Experiments | MLflow optional later | Do not make it a mandatory dependency. |

Use optional dependency groups so a user who only wants the local engine does not have to install PySpark and its environment requirements.

## 7.3 PySpark / Synapse interoperability

PySpark support is important to the project's positioning, but the normal quick demo should remain lightweight.

- Implement a PySpark adapter as an optional extra or a clearly isolated module.
- Support local Spark execution for tests, subject to supported Java/Python/Spark versions.
- Include an example transformation that uses `pyspark.sql.DataFrame` and returns a dataframe without writing to a cloud path.
- Document the pattern for Synapse: keep reusable transformations in importable Python modules, call them from Synapse notebooks, and test those modules locally with synthetic data before PR merge.
- Do not claim that local Spark is identical to a managed Synapse Spark runtime. Managed runtime/version differences require a separate integration test.
- An optional future workspace integration must use an isolated non-production workspace, synthetic data and explicit opt-in credentials.

## 7.4 GitHub Actions integration

The first integration should be a normal CLI invocation in a GitHub Actions workflow, not a bespoke GitHub App.

Required behaviour:

- Run on pull requests and pushes when the repository has opted in.
- Install only the dependencies required by the selected engine.
- Execute `faultline run --config ...`.
- Write a readable Markdown report to `$GITHUB_STEP_SUMMARY` when that environment variable exists.
- Return a non-zero process exit code when a blocking assertion fails or a configured blocking drift check fails.
- Return a distinct error exit code for invalid config/runtime failure if practical.
- Do not require a GitHub token for summary output.
- Use least-privilege workflow permissions (`contents: read` unless a specific feature truly needs more).
- Never expose secrets to untrusted pull-request code. No secrets are required for the synthetic demo.
- Keep the integration usable outside GitHub Actions; ordinary shell output and exit codes must work.

Provide a sample `.github/workflows/faultline.yml` in the examples folder or docs. Pin actions to maintained versions when implemented; verify their current versions rather than guessing.

## 7.5 pytest integration

Provide a small helper or plugin so users can invoke a configured suite inside pytest. Do not create a complicated fixture DSL before testing the CLI flow. The CLI should remain the canonical implementation; pytest integration should call the same runner, not fork the logic.

---

# 8. Proposed repository layout

Adjust only when the architecture calls for it. Keep modules cohesive and avoid empty placeholder packages.

```text
faultline/
├── pyproject.toml
├── README.md
├── LICENSE
├── CONTRIBUTING.md
├── CHANGELOG.md
├── CLAUDE.md
├── faultline.yaml.example
├── src/
│   └── faultline/
│       ├── __init__.py
│       ├── cli.py
│       ├── config.py
│       ├── models.py
│       ├── runner.py
│       ├── adapters/
│       │   ├── protocol.py
│       │   ├── polars.py
│       │   └── pyspark.py
│       ├── scenarios/
│       │   ├── base.py
│       │   ├── duplicates.py
│       │   ├── null_spike.py
│       │   ├── schema.py
│       │   ├── late_arrivals.py
│       │   ├── distribution_shift.py
│       │   └── batch_faults.py
│       ├── assertions/
│       │   ├── base.py
│       │   └── builtins.py
│       ├── detectors/
│       │   ├── ks.py
│       │   ├── psi.py
│       │   ├── jensen_shannon.py
│       │   └── robust_zscore.py
│       ├── reporting/
│       │   ├── markdown.py
│       │   ├── json.py
│       │   └── github.py
│       └── integrations/
│           └── pytest_plugin.py
├── examples/
│   ├── data/
│   ├── polars_orders/
│   └── pyspark_orders/
├── benchmarks/
│   ├── generate.py
│   ├── run.py
│   └── README.md
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── property/
│   └── fixtures/
├── docs/
│   ├── architecture.md
│   ├── configuration.md
│   ├── scenarios.md
│   ├── detectors.md
│   ├── github-actions.md
│   └── synapse-guide.md
└── .claude/
    └── agents/
        ├── data-engineering.md
        ├── fault-injection.md
        ├── statistics.md
        └── quality-reviewer.md
```

This is a target shape, not a requirement to create every file immediately. Start with the minimum modules needed for the first vertical slice.

---

# 9. Test strategy and definition of done

## 9.1 Testing layers

- **Unit tests:** config validation, scenario parameters, deterministic RNG, assertion logic, detector math and report rendering.
- **Property-based tests:** scenario invariants such as input immutability, deterministic output for a fixed seed, row-count bounds and preservation of unaffected columns.
- **Integration tests:** run an example transformation against baseline and faulted local datasets end-to-end.
- **PySpark tests:** mark them separately and skip with a clear message when the optional dependency or Java runtime is unavailable; never let a skipped Spark test look like a pass.
- **CLI tests:** verify exit codes, config errors, report output paths and no accidental overwrite of source data.
- **GitHub summary tests:** test rendering in a temporary environment with a fake `GITHUB_STEP_SUMMARY` path.
- **Benchmark checks:** test metric calculations against known confusion matrices and seeded reference cases.

## 9.2 Acceptance criteria for MVP

The MVP is not complete until all of these are true:

- `pip install -e .` (or the documented equivalent) works in a clean supported environment.
- `faultline demo` completes without Azure, network credentials or external services.
- The README demo creates a visible report.
- A user can configure and run at least the initial fault scenarios against a local dataset and a transformation callable.
- Same seed + same data + same version produces reproducible scenario output.
- Input files are never modified by a run.
- Baseline-invalid, fault-induced assertion failure, detector warning and execution error are distinguishable.
- JSON and Markdown reports are produced.
- GitHub Actions summary is written when the environment variable exists.
- Blocking failures return a non-zero exit code; non-blocking warnings do not.
- PySpark example and Synapse guide explain the local-test boundary honestly.
- Statistical detectors have unit tests for normal, shifted, constant, small and missing-heavy data.
- Benchmark outputs include labelled test cases and reproducible seeds.
- Lint, type checks and the supported test suite pass in CI.
- No real company or customer data is included in examples, screenshots, logs or tests.

## 9.3 Documentation quality

README must include:

- What Faultline does and does not do.
- A short animated GIF or screenshot only after the CLI/report workflow is stable.
- A 5-minute quickstart.
- A concrete before/after example of a transformation surviving or failing an injected data fault.
- Installation extras for the local engine and PySpark.
- GitHub Actions example.
- Link to detector methodology and benchmark methodology.
- Limitations and security notes.
- Contribution guide and roadmap.

---

# 10. Claude Code model and subagent setup

## 10.1 Desired execution model

- Start the primary Claude Code session using Opus.
- Define custom project-level agents in `.claude/agents/` with `model: sonnet`.
- Opus owns architecture, task breakdown, shared interfaces, integration, review and final decisions.
- Sonnet agents do bounded work in their assigned module areas and return concise summaries.
- Do not set `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`; it would force the same model across agents and defeat per-agent model assignments.
- Use `/tasks` to inspect active agent tasks and verify model assignments.
- Use ordinary subagents first. Agent Teams are an experimental, higher-token coordination mode and are not necessary for the initial build.

### Example subagent frontmatter

The actual agent files should include a focused system prompt after the frontmatter. `model: sonnet` is the key model assignment.

```yaml
---
name: fault-injection
description: Implements deterministic fault scenarios and their tests; owns the scenarios package.
model: sonnet
---
```

Define these roles:

### `data-engineering`

- Owns adapter protocols, dataframe adapters, runner integration and PySpark example.
- Focuses on reproducibility, input/output isolation, performance and data contracts.
- Must not change statistical detector algorithms or CLI/reporting interfaces without coordination with Opus.

### `fault-injection`

- Owns scenario implementations and scenario unit/property tests.
- Implements seeded, non-mutating and well-validated transformations.
- Must not redesign the overall runner or config schema without approval.

### `statistics`

- Owns detector implementations, statistical correctness tests and benchmark calculations.
- Must document assumptions, sample-size limitations, thresholds and known failure modes.
- Must not claim benchmark performance without running the committed benchmark code.

### `quality-reviewer`

- Starts read-only by default.
- Reviews diffs against specification, tests, security, reproducibility, API quality and maintainability.
- Reports severity, file/line, consequence and specific remediation.
- Does not rewrite large parts of the implementation; Opus assigns any fixes.

## 10.2 Delegation rules

- Parallelise research or implementation only when tasks are genuinely independent.
- Give agents exact file/module ownership and acceptance tests.
- Do not have two agents edit `models.py`, `config.py`, `runner.py` or the same public interface concurrently.
- Have Opus agree on public protocols/config models before dispatching implementation tasks that depend on them.
- Ask agents for concise findings rather than copying entire logs into Opus context.
- Have the reviewer inspect the integrated diff after each major milestone.

## 10.3 Suggested first delegation

Once the architecture is agreed, Opus may ask:

- Sonnet `data-engineering`: propose the smallest stable adapter/runner interface and a Polars + PySpark compatibility plan; initially research/design only.
- Sonnet `fault-injection`: propose typed scenario contracts and deterministic scenario edge cases; initially research/design only.
- Sonnet `statistics`: propose the correct formulas and test cases for KS, PSI, Jensen–Shannon and robust Z-score; initially research/design only.
- Opus reconciles these proposals and owns the final interface before parallel implementation begins.

---

# 11. Skills and tools policy

Use the following tools as distinct things; do not describe all of them as interchangeable “skills”.

## Required / recommended

### Superpowers — install and use

Use Superpowers for disciplined development: brainstorming, writing plans, subagent-driven development, TDD, debugging and code review. It is a Claude Code plugin that supplies skills, not a model.

Recommended Claude Code install command:

```text
/plugin install superpowers@claude-plugins-official
```

Use the available brainstorming, writing-plans, subagent-driven-development, test-driven-development, systematic-debugging and code-review skills when appropriate. Check the installed skill picker for the exact command names after installation.

### RTK (Rust Token Killer) — install as a CLI tool + Claude Code hook

RTK is not a normal `SKILL.md` skill. It is a local CLI that filters/compresses shell command output and registers a Claude Code hook to rewrite supported commands.

On Windows, the documented install path is:

```powershell
winget install rtk-ai.rtk
rtk --version
rtk gain
rtk init -g --agent claude
rtk init --show
```

Restart Claude Code after hook setup. Verify the hook is active. There are two unrelated packages named `rtk`; use the Rust Token Killer package above and verify `rtk gain` works. Do not use a generic `cargo install rtk` command because that can install the unrelated Rust Type Kit package.

RTK reduces command-output volume; it does not change model intelligence or guarantee a particular subscription-cost saving. Review its settings changes and telemetry choice.

### Ponytail — choose the correct project; there are multiple unrelated plugins with this name

For the token/context-saving features you appear to be after, the closest match is `junkit1688/ponytail`. It adds lean working rules, discourages repeated whole-file reads, shows context fill/re-read/session-cost information and warns when context usage is high. It requires Claude Code 2.1.299 or newer for its `prompt.compose` hook.

Install it from Claude Code using two separate commands:

```text
/plugin marketplace add junkit1688/ponytail
/plugin install ponytail@ponytail --scope user
```

There is a different project, `DietrichGebert/ponytail`, which is a “lazy senior developer”/YAGNI skill focused on implementing the smallest complete change. It is also useful for limiting over-engineering, but it is not the same token/status plugin. Do not install two plugins with the same name/command without checking for conflicts. For this build, prefer the `junkit1688` plugin first; consider the DietrichGebert skill later only if you specifically want its minimal-change coding rules.

Regardless of Ponytail variant, keep validation, tests, security, data-loss handling and correctness non-negotiable. Do not let “write less code” become “skip safeguards”.

## Optional / situational

### Graphify — useful once the repository has meaningful structure

Graphify builds and queries a local knowledge graph of the repository. It can help Opus and Sonnet agents understand relationships across modules after the codebase grows. It is not needed before the initial skeleton exists.

The current guide recommends Python 3.11.5+ and:

```bash
uv tool install graphifyy
graphify install
```

The installer copies a skill into `~/.claude/skills/graphify/` and registers it in the user-level `~/.claude/CLAUDE.md`; inspect those global changes before accepting them. Then from the repository root in Claude Code:

```text
/graphify .
```

Do not commit generated graph output unless it is intentionally part of the project's documentation. Rebuild/update it after significant structural changes.

### Headroom — do not install blindly

There are similarly named Headroom projects:

- `headroomlabs-ai/headroom` provides a `headroom-skill` that teaches an agent how to add the `headroom-ai` context-compression library to a Python/TypeScript application that itself sends large prompts/tool outputs to an LLM. Faultline is not an LLM application, so this skill is not useful for the MVP and should not introduce `headroom-ai` as a dependency.
- `Apertur3/headroom` is a different Claude Code plugin that provides quota/status-line functionality and registers hooks/MCP. Its documented hook setup is POSIX-shell-oriented and says Windows plugin hooks are not supported. Do not install it on native Windows unless you have checked a currently supported setup (for example, WSL) and actually want quota visibility.

If the project later adds an LLM-powered incident explanation feature, reassess the Headroom Labs skill then. Do not build an LLM feature merely to justify installing it.

### Additional skills

Do not install a large collection of unrelated skills. Superpowers + RTK + Ponytail are enough to begin; Graphify is useful later. Add a new skill only when a repeatable workflow appears and the skill has a clear job.

---

# 12. Delivery milestones

## Milestone 0 — design and project bootstrap

- Inspect environment and repository.
- Confirm project/package/CLI naming.
- Agree public adapter and config model.
- Create `pyproject.toml`, source layout, test/lint config, `CLAUDE.md` and Sonnet agent definitions.
- Create architecture decision record.
- Confirm the one-command synthetic demo design.

**Exit condition:** a reviewed plan, clean project skeleton and test command.

## Milestone 1 — first vertical slice

- Create a synthetic orders/events dataset.
- Implement the local Polars adapter.
- Implement one transformation callable example.
- Implement duplicate and null-spike scenarios.
- Implement baseline run, one assertion and simple Markdown/JSON report.
- Make `faultline demo` work end-to-end.

**Exit condition:** a new user can run the demo and see a faulted pipeline fail for a meaningful reason.

## Milestone 2 — fault engine and CI contract

- Add the remaining MVP scenarios.
- Add full assertion model and scenario metadata.
- Add deterministic/property-based tests.
- Add CLI config validation, output directories and exit-code semantics.
- Add GitHub Actions summary output and sample workflow.

**Exit condition:** local and CI runs are reproducible, non-destructive and useful.

## Milestone 3 — statistics and benchmark

- Implement KS, PSI, Jensen–Shannon and robust Z-score with tests.
- Add labelled synthetic benchmark generation.
- Calculate metrics and publish reproducible benchmark results.
- Write detector-methodology documentation.

**Exit condition:** benchmark is repeatable and exposes method trade-offs honestly.

## Milestone 4 — PySpark and Synapse example

- Add the optional PySpark extra and adapter.
- Add local Spark example using synthetic data.
- Validate local Spark compatibility and document Java setup.
- Write a practical Synapse guide that shows notebook code calling importable transformation modules and explains where local tests differ from managed runtime tests.

**Exit condition:** an engineer can understand how to apply the pattern to a Synapse-style repository without access to a real workspace.

## Milestone 5 — release hardening

- Security review, packaging checks, docs review, CI from clean environment.
- Validate installation on Windows and at least one Linux/macOS environment if available.
- Confirm license, dependency licenses, versioning and changelog.
- Create high-quality README demo and contribution guide.
- Do not claim adoption, compatibility or performance without evidence.

**Exit condition:** a useful public repository that another engineer can install, understand and contribute to.

---

# 13. Definition of product success

The project is successful when a data engineer can:

1. Install it without provisioning cloud infrastructure.
2. Point it at a trusted local transformation and synthetic or approved test dataset.
3. Define meaningful invariants and realistic input failures.
4. Run those tests during a pull request.
5. See a clear failure report that explains what happened and why the pipeline did not meet its contract.

The Data Science component is successful when a reader can reproduce the benchmark, inspect its assumptions and see how detector behaviour changes across anomaly types, sample sizes and thresholds.

GitHub stars are not the product's definition of success. Prioritise a clean quickstart, a compelling demo, reliable behaviour, clear documentation and feedback from real data engineers.

---

# 14. Reference documentation

Use official documentation and verify the current versions when implementation begins:

- Claude Code custom subagents: https://code.claude.com/docs/en/sub-agents
- Claude Code agent teams (experimental): https://code.claude.com/docs/en/agent-teams
- Claude Code skills: https://code.claude.com/docs/en/skills
- Claude Code plugins: https://code.claude.com/docs/en/plugins/install
- Superpowers: https://github.com/obra/superpowers
- RTK installation: https://www.rtk-ai.app/docs/getting-started/installation/
- RTK supported agents: https://www.rtk-ai.app/docs/guide/getting-started/supported-agents/
- Ponytail token/context plugin: https://github.com/junkit1688/ponytail
- Ponytail minimal-change coding skill: https://github.com/DietrichGebert/ponytail
- Graphify skill guide: https://graphify.com/blog/graphify-skill
- Headroom Labs skill: https://github.com/headroomlabs-ai/headroom
- PySpark: https://spark.apache.org/docs/latest/api/python/index.html
- Polars: https://docs.pola.rs/
- PyArrow: https://arrow.apache.org/docs/python/
- SciPy statistics: https://docs.scipy.org/doc/scipy/reference/stats.html
- pytest: https://docs.pytest.org/
- GitHub Actions: https://docs.github.com/actions

---

# 15. First prompt to send after placing this file in the repo

```text
Read PROJECT_SPEC.md completely (the supplied specification file). You are the Opus orchestrator. First inspect the repository and environment, then use the installed Superpowers brainstorming and planning workflows. Do not start broad implementation yet.

I want you to:
1. Summarise the product and identify any contradictions, technical risks or scope traps in the spec.
2. Inspect installed Claude Code plugins, skills, RTK status and available Python/Java tooling without changing global machine settings.
3. Propose the smallest stable architecture and public adapter/config contracts for Milestone 1.
4. Create or refine the project-level CLAUDE.md and `.claude/agents/` definitions so the main session is Opus and the named project subagents use Sonnet.
5. Give me a milestone-by-milestone plan with exact files, tests and acceptance criteria.
6. Identify which independent design tasks can be delegated to Sonnet agents and which decisions must remain with you.

Do not install plugins or global tools, change my global Claude settings, access external company systems, or begin major implementation without asking me first. After presenting the plan, wait for my approval to proceed with Milestone 1.
```
