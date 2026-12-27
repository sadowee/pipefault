from pathlib import Path

import pytest
from pydantic import ValidationError

from pipefault.config import PipelineConfig, load_config
from pipefault.errors import ConfigError

VALID = """
version: 1
pipeline:
  callable: pipelines.orders:transform
  engine: polars
  input: data/orders.parquet
run:
  seed: 7
  output_dir: out
scenarios:
  - type: duplicate_rows
    fraction: 0.05
  - type: null_spike
    id: missing-customers
    columns: [customer_id]
    fraction: 0.15
  - type: null_spike
    id: no-amounts
    columns: [amount]
    fraction: 1.0
    expect: rejection
    error: ValueError
assertions:
  - type: not_null
    columns: [customer_id]
  - type: unique
    columns: [customer_id]
    blocking: false
    exclude_scenarios: [missing-customers]
  - type: matches_baseline
    keys: [customer_id]
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "pipefault.yaml"
    path.write_text(text)
    return path


def test_loads_a_full_config(tmp_path: Path) -> None:
    loaded = load_config(write(tmp_path, VALID))

    config = loaded.config
    assert loaded.base_dir == tmp_path
    assert config.pipeline.callable == "pipelines.orders:transform"
    assert config.run.seed == 7
    assert [s.id for s in config.scenarios] == ["duplicate_rows", "missing-customers", "no-amounts"]
    assert [a.type for a in config.assertions] == ["not_null", "unique", "matches_baseline"]
    assert config.assertions[1].blocking is False


def test_defaults(tmp_path: Path) -> None:
    text = VALID.replace("run:\n  seed: 7\n  output_dir: out\n", "").replace(
        "  engine: polars\n", ""
    )

    config = load_config(write(tmp_path, text)).config

    assert config.pipeline.engine == "polars"
    assert config.run.seed == 42
    assert config.run.output_dir == Path(".pipefault/runs")


def test_accepts_the_spark_engine(tmp_path: Path) -> None:
    text = VALID.replace("engine: polars", "engine: spark")

    assert load_config(write(tmp_path, text)).config.pipeline.engine == "spark"


@pytest.mark.parametrize(
    ("old", "new", "where", "why"),
    [
        ("version: 1", "version: 2", "version", "1"),
        ("  seed: 7", "  sead: 7", "run.sead", "not permitted"),
        ("  seed: 7", "  seed: -1", "run.seed", "greater than or equal to 0"),
        ("fraction: 0.15", "fraction: 1.5", "scenarios[1].fraction", "less than or equal to 1"),
        ("fraction: 0.15", "fraction: true", "scenarios[1].fraction", "valid number"),
        ("  seed: 7", "  seed: true", "run.seed", "valid integer"),
        (
            "    keys: [customer_id]",
            "    keys: [customer_id]\n    relative_tolerance: true",
            "assertions[2].relative_tolerance",
            "valid number",
        ),
        (
            "    keys: [customer_id]",
            "    keys: [customer_id]\n    relative_tolerance: 1",
            "assertions[2].relative_tolerance",
            "less than 1",
        ),
        (
            "    keys: [customer_id]",
            "    keys: [customer_id]\n    scenarios: [no-amounts]",
            "assertions[2]",
            "does not apply to any scenario",
        ),
        ("type: duplicate_rows", "type: duplicate", "scenarios[0]", "duplicate_rows"),
        ("id: missing-customers", "id: a b", "scenarios[1].id", "pattern"),
        ("id: missing-customers", "id: duplicate_rows", "scenarios[1].id", "already used"),
        ("    expect: rejection\n", "", "scenarios[2]", "expect: rejection"),
        ("[missing-customers]", "[missing]", "assertions[1].exclude_scenarios", "'missing'"),
        ("    blocking: false", "    scenarios: [no-amounts]", "assertions[1]", "not both"),
        ("pipelines.orders:transform", "pipelines.orders", "pipeline.callable", "file:function"),
        ("    keys: [customer_id]", "    keys: []", "assertions[2].keys", "at least 1"),
    ],
)
def test_errors_name_the_exact_path(
    tmp_path: Path, old: str, new: str, where: str, why: str
) -> None:
    assert VALID.count(old) == 1

    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, VALID.replace(old, new)))

    assert caught.value.path == where
    assert why in caught.value.message


def test_reports_every_mistake_at_once(tmp_path: Path) -> None:
    text = VALID.replace("fraction: 0.05", "fraction: 5").replace("fraction: 0.15", "fraction: 15")

    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, text))

    assert "scenarios[0].fraction" in str(caught.value)
    assert "scenarios[1].fraction" in str(caught.value)


@pytest.mark.parametrize("fault", ["{type: duplicate_row}", "{type: duplicate_rows, fraction: 5}"])
def test_one_mistake_gives_one_error(tmp_path: Path, fault: str) -> None:
    text = f"""
version: 1
pipeline: {{callable: "a:b", input: a.csv}}
scenarios: [{fault}]
"""
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, text))

    assert (caught.value.path or "").startswith("scenarios[0]")
    assert "\n" not in str(caught.value)


def test_at_least_one_scenario_is_needed(tmp_path: Path) -> None:
    text = 'version: 1\npipeline: {callable: "a:b", input: a.csv}\nscenarios: []\n'

    with pytest.raises(ConfigError, match="at least one scenario") as caught:
        load_config(write(tmp_path, text))

    assert caught.value.path == "scenarios"


def test_a_scenario_that_nothing_checks_is_an_error(tmp_path: Path) -> None:
    text = VALID.replace(
        "  - type: not_null\n    columns: [customer_id]\n",
        "  - type: not_null\n    columns: [customer_id]\n    scenarios: [duplicate_rows]\n",
    )

    with pytest.raises(ConfigError, match="no assertion applies") as caught:
        load_config(write(tmp_path, text))

    assert caught.value.path == "scenarios[1]"


def test_a_scenario_that_expects_rejection_needs_no_assertion(tmp_path: Path) -> None:
    only_rejection = VALID[: VALID.index("scenarios:")] + (
        "scenarios:\n  - {type: null_spike, columns: [a], fraction: 1, expect: rejection}\n"
    )

    assert load_config(write(tmp_path, only_rejection)).config.assertions == ()


def test_an_assertion_that_applies_to_nothing_is_an_error(tmp_path: Path) -> None:
    text = VALID.replace("  - type: duplicate_rows\n    fraction: 0.05\n", "")

    with pytest.raises(ConfigError, match="does not apply to any scenario") as caught:
        load_config(write(tmp_path, text))

    assert caught.value.path == "assertions[2]"


def test_a_repeated_yaml_key_is_an_error(tmp_path: Path) -> None:
    """YAML parsers keep the last one, which would silently drop the earlier checks."""
    text = VALID + "assertions:\n  - {type: unique, columns: [customer_id]}\n"

    with pytest.raises(ConfigError, match="'assertions' appears twice"):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "- a\n- b\n",
        "just text",
        "a: [1, 2",
        "a: !!python/object:x",
        "a: 2024-13-45",
        pytest.param("[" * 3000, id="deep"),
    ],
)
def test_unreadable_files_are_config_errors(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, text))


def test_a_syntax_error_names_the_line_without_quoting_it(tmp_path: Path) -> None:
    """The line can hold a full path, which could reveal a username."""
    text = VALID.replace("input: ", "input: /home/alice/x.csv: ", 1)
    line = next(i for i, row in enumerate(text.splitlines(), 1) if "alice" in row)

    with pytest.raises(
        ConfigError, match=f"mapping values are not allowed.*\\n.*line {line},"
    ) as caught:
        load_config(write(tmp_path, text))

    assert "alice" not in str(caught.value)


def test_a_missing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_config(tmp_path / "nope.yaml")


@pytest.mark.parametrize("invalid", ["null", '"null"', "~"])
def test_yaml_null_counts_as_a_setting(tmp_path: Path, invalid: str) -> None:
    text = VALID[: VALID.index("scenarios:")] + (
        "scenarios:\n"
        f"  - {{type: cast_column, column: a, to: Int64, invalid: {invalid}, expect: rejection}}\n"
    )

    (scenario,) = load_config(write(tmp_path, text)).config.scenarios

    assert scenario.model_dump()["invalid"] == "null"


@pytest.mark.parametrize(
    ("check", "where", "why"),
    [
        ("{type: schema_matches, columns: {id: Int46}}", "assertions[0].columns.id", "unknown"),
        ("{type: allowed_values, column: a, values: [2026-01-01]}", "assertions[0].values[0]", "q"),
        ("{type: allowed_values, column: a, values: [1, a]}", "assertions[0].values", "one kind"),
        ("{type: numeric_range, column: a, max: .inf}", "assertions[0].max", "finite"),
        ("{type: numeric_range, column: a}", "assertions[0]", "'min', 'max' or both"),
        ("{type: row_count, min: 0}", "assertions[0].min", "greater than or equal to 1"),
    ],
)
def test_check_settings_are_validated(tmp_path: Path, check: str, where: str, why: str) -> None:
    text = f"{VALID[: VALID.index('assertions:')]}assertions:\n  - {check}\n"

    with pytest.raises(ConfigError, match=why) as caught:
        load_config(write(tmp_path, text))

    assert caught.value.path == where


@pytest.mark.parametrize("number", ["1e-9", "1E-9", "1.0e-9", "1.e-9", ".1e-8", "+1e-9"])
def test_numbers_can_be_written_with_an_exponent(tmp_path: Path, number: str) -> None:
    """YAML 1.1, which PyYAML follows, reads 1e-9 as text."""
    keys = "    keys: [customer_id]"
    text = VALID.replace(keys, f"{keys}\n    relative_tolerance: {number}")

    check = load_config(write(tmp_path, text)).config.assertions[2]

    assert check.model_dump()["relative_tolerance"] == 1e-9


@pytest.mark.parametrize(
    ("written", "value"),
    [("1.5e9", 1.5e9), ("-2e3", -2000.0), ("-.5E+3", -500.0), ('"1e5"', "1e5"), ("1e", "1e")],
)
def test_exponents_in_a_list_of_values(tmp_path: Path, written: str, value: object) -> None:
    check = f"  - {{type: allowed_values, column: a, values: [{written}]}}\n"

    config = load_config(
        write(tmp_path, f"{VALID[: VALID.index('assertions:')]}assertions:\n{check}")
    ).config

    assert config.assertions[0].model_dump()["values"] == (value,)


DRIFT = """
drift:
  reference: data/reference.parquet
  checks:
    - type: psi
      columns: [amount, status]
      threshold: 0.25
      bins: 5
      blocking: true
    - {type: ks, columns: [amount]}
    - {type: jensen_shannon, columns: [status], alpha: 0.001}
    - {type: robust_zscore, columns: [amount], cutoff: 5.0}
"""


def test_loads_drift_checks(tmp_path: Path) -> None:
    drift = load_config(write(tmp_path, VALID + DRIFT)).config.drift

    assert drift is not None
    assert drift.reference == Path("data/reference.parquet")
    assert [(c.type, c.threshold, c.alpha, c.blocking) for c in drift.checks] == [
        ("psi", 0.25, 0.01, True),
        ("ks", 0.1, 0.01, False),
        ("jensen_shannon", 0.04, 0.001, False),
        ("robust_zscore", 0.01, 0.01, False),
    ]


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("threshold: 0.25", "threshold: 0", "drift.checks[0].threshold"),
        ("type: ks", "type: nope", "drift.checks[1]"),
        ("cutoff: 5.0", "cut: 5.0", "drift.checks[3].cut"),
        ("  reference: data/reference.parquet\n", "", "drift.reference"),
        (DRIFT[DRIFT.index("  checks:") :], "  checks: []\n", "drift.checks"),
        (
            "type: robust_zscore, columns: [amount], cutoff: 5.0",
            "type: ks, columns: [amount]",
            "drift.checks",
        ),
    ],
)
def test_drift_errors_name_the_exact_path(tmp_path: Path, old: str, new: str, where: str) -> None:
    assert old in DRIFT

    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, VALID + DRIFT.replace(old, new)))

    assert caught.value.path == where


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        ("pipelines/orders.py:transform", "pipelines.orders:transform"),
        ("./src/app/clean.py:transform", "src.app.clean:transform"),
        ("src\\app\\clean.py:transform", "src.app.clean:transform"),
        ("orders.py:transform", "orders:transform"),
    ],
)
def test_a_function_can_be_named_by_its_file(written: str, meant: str) -> None:
    pipeline = PipelineConfig.model_validate({"callable": written, "input": "a.csv"})

    assert pipeline.callable == meant


@pytest.mark.parametrize(
    "written", ["my-job.py:f", "/home/me/orders.py:f", "../orders.py:f", "a:b:c"]
)
def test_a_file_that_cannot_be_imported_is_refused(written: str) -> None:
    with pytest.raises(ValidationError, match="letters, digits and _"):
        PipelineConfig.model_validate({"callable": written, "input": "a.csv"})
