"""The reference pages and the example workflow agree with the code."""

import re
from pathlib import Path
from typing import Any, get_args

import polars as pl
import pytest
import yaml

from pipefault.config import AnyAssertion, AnyDriftCheck, AnyScenario, load_config
from pipefault.engines import spark

ROOT = Path(__file__).parents[2]
SCENARIOS = ROOT / "docs" / "scenarios.md"
README = ROOT / "README.md"
CONFIGURATION = ROOT / "docs" / "configuration.md"
DETECTORS = ROOT / "docs" / "detectors.md"
DATABRICKS = ROOT / "docs" / "databricks-guide.md"
BENCHMARK = ROOT / "benchmarks" / "results" / "report.md"
EXAMPLE = ROOT / "examples" / "github-actions" / "pipefault.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _types(union: Any) -> set[str]:
    classes = get_args(get_args(union)[0])
    return {get_args(cls.model_fields["type"].annotation)[0] for cls in classes}


def _yaml_blocks(page: Path) -> list[str]:
    return re.findall(r"^```yaml\n(.*?)^```$", page.read_text(encoding="utf-8"), re.M | re.S)


def _load(text: str, tmp_path: Path) -> None:
    path = tmp_path / "pipefault.yaml"
    path.write_text(text, encoding="utf-8")
    load_config(path)


def test_full_configs_load(tmp_path: Path) -> None:
    blocks = [b for p in (README, SCENARIOS, CONFIGURATION, DATABRICKS) for b in _yaml_blocks(p)]
    full = [b for b in blocks if b.startswith("version:")]
    assert full
    for block in full:
        _load(block, tmp_path)


@pytest.mark.parametrize(
    ("page", "union"),
    [(SCENARIOS, AnyScenario), (CONFIGURATION, AnyAssertion), (DETECTORS, AnyDriftCheck)],
)
def test_every_type_has_a_heading_and_no_other_does(page: Path, union: Any) -> None:
    headings = re.findall(r"^## `(\w+)`$", page.read_text(encoding="utf-8"), re.M)
    assert sorted(headings) == sorted(_types(union))


def test_the_readme_names_every_type() -> None:
    text = README.read_text(encoding="utf-8")
    start = text.index("\n## What it can break and check\n")
    table = text[start : text.index("\n\nDrift detectors", start)]
    assert set(re.findall(r"`(\w+)`", table)) == (
        _types(AnyScenario) | _types(AnyAssertion) | _types(AnyDriftCheck)
    )


def _wrap(section: str, entries: list[dict[str, Any]]) -> str:
    """A full config around ``entries``, which belong in ``section``."""
    placeholder = {"type": "duplicate_rows", "id": "placeholder", "fraction": 0.1}
    checks: list[dict[str, Any]] = [{"type": "row_count", "min": 1}]
    config: dict[str, Any] = {
        "version": 1,
        "pipeline": {"callable": "pipelines.orders:transform", "input": "data/orders.parquet"},
    }
    if section == "scenarios":
        config |= {"scenarios": entries, "assertions": checks}
    elif section == "drift":
        drift = {"reference": "data/reference.parquet", "checks": entries}
        config |= {"scenarios": [placeholder], "assertions": checks, "drift": drift}
    else:
        # An entry may name scenarios by id, so give each name a scenario.
        named = {
            n for e in entries for k in ("scenarios", "exclude_scenarios") for n in e.get(k, [])
        }
        others = [{**placeholder, "id": n} for n in sorted(named - {"placeholder"})]
        config |= {"scenarios": [placeholder, *others], "assertions": [*entries, *checks]}
    return yaml.safe_dump(config)


@pytest.mark.parametrize(
    ("page", "section", "union"),
    [
        (SCENARIOS, "scenarios", AnyScenario),
        (CONFIGURATION, "assertions", AnyAssertion),
        (DETECTORS, "drift", AnyDriftCheck),
    ],
)
def test_every_type_has_a_valid_example(
    page: Path, section: str, union: Any, tmp_path: Path
) -> None:
    found = set()
    for block in _yaml_blocks(page):
        entries = yaml.safe_load(block)
        if block.startswith("version:") or not isinstance(entries, list):
            continue
        if not all(isinstance(e, dict) and "type" in e for e in entries):
            continue
        _load(_wrap(section, entries), tmp_path)
        found |= {e["type"] for e in entries}
    assert found == _types(union)


def _benchmark_blocks(page: Path) -> dict[str, str]:
    found = re.findall(
        r"^<!-- benchmark: (.+?) -->\n(.*?)^<!-- end benchmark: \1 -->$",
        page.read_text(encoding="utf-8"),
        re.M | re.S,
    )
    return dict(found)


def test_benchmark_tables_are_copies_of_the_generated_report() -> None:
    blocks, generated = _benchmark_blocks(DETECTORS), _benchmark_blocks(BENCHMARK)

    assert len(blocks) == 3
    for name, table in blocks.items():
        assert table == generated[name]


@pytest.mark.parametrize("page", [README, DETECTORS])
def test_measured_rates_appear_only_in_benchmark_tables(page: Path) -> None:
    """Prose may give a setting or simple arithmetic, never a result."""
    text = re.sub(
        r"^<!-- benchmark: (.+?) -->.*?^<!-- end benchmark: \1 -->$",
        "",
        page.read_text(encoding="utf-8"),
        flags=re.M | re.S,
    ).replace("95% intervals", "")
    assert set(re.findall(r"\d+(?:\.\d+)?%", text)) <= {"1%", "5%", "40%"}


def test_drift_sections_load(tmp_path: Path) -> None:
    sections = [b for b in _yaml_blocks(DETECTORS) if b.startswith("drift:")]
    assert sections
    for section in sections:
        _load(_wrap("scenarios", [{"type": "empty_batch"}]) + section, tmp_path)


def test_the_guide_gives_the_real_defaults() -> None:
    text = DETECTORS.read_text(encoding="utf-8")
    for cls in get_args(get_args(AnyDriftCheck)[0]):
        name = get_args(cls.model_fields["type"].annotation)[0]
        part = text.split(f"\n## `{name}`\n")[1].split("\n## ")[0]
        shown = dict(re.findall(r"^\| `(\w+)` \| (\S+) \|", part, re.M))
        own = set(cls.model_fields) - {"type", "columns", "alpha", "blocking"}
        assert shown == {field: f"{cls.model_fields[field].default:g}" for field in own}


def _actions(workflow: dict[Any, Any]) -> list[str]:
    return [s["uses"] for job in workflow["jobs"].values() for s in job["steps"] if "uses" in s]


def test_example_workflow_is_pinned_and_read_only() -> None:
    example = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    ci = yaml.safe_load(CI.read_text(encoding="utf-8"))
    assert example["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in example["jobs"].values())
    # YAML 1.1 reads the key "on" as true.
    assert set(example[True]) == {"pull_request", "push"}
    used = _actions(example)
    assert used
    for action in used:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action)
        assert action in _actions(ci)


def _spark_table() -> list[tuple[str, str, str]]:
    """Input type, Spark type and result type, with one row for each input type."""
    text = CONFIGURATION.read_text(encoding="utf-8")
    table = text.split("\n### Column types\n")[1].split("\n### ")[0]
    found = []
    for row in re.findall(r"^\| `.*$", table, re.M):
        ours, sparks, back = (re.findall(r"`(\w+)`", cell) for cell in row.strip("| ").split("|"))
        zone = " with a time zone" if "with a time zone" in row else ""
        for i, name in enumerate(ours):
            found.append((name + zone, sparks[i % len(sparks)], back[i % len(back)]))
    return found


@pytest.mark.spark
def test_the_spark_type_table_is_what_the_engine_does() -> None:
    pytest.importorskip("pyspark")
    with_parameters = {
        "UInt64": pl.UInt64(),  # sent as a decimal
        "Decimal": pl.Decimal(10, 2),
        "Enum": pl.Enum(["a"]),
        "Datetime": pl.Datetime("us"),
        "Datetime with a time zone": pl.Datetime("us", "Europe/Warsaw"),
        "List": pl.List(pl.Int64),
        "Array": pl.Array(pl.Int64, 2),
        "Struct": pl.Struct({"a": pl.Int64}),
    }
    table = _spark_table()

    for name, spark_name, back in table:
        dtype = with_parameters.get(name) or getattr(pl, name)()
        sent = spark._spark_type(spark._sendable(dtype), "x")
        assert (type(sent).__name__, str(spark._from_spark(sent, "x").base_type())) == (
            spark_name,
            back,
        ), name
    assert {name for name, _, _ in table} == {t.__name__ for t in spark._TYPES} | set(
        with_parameters
    )


def test_the_spark_versions_in_the_docs_are_the_ones_ci_tests() -> None:
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    tested = [
        (row["pyspark"].removesuffix(".*"), row["java"])
        for row in jobs["spark"]["strategy"]["matrix"]["include"]
        if "os" not in row  # the others repeat a version on another system
    ]
    guide = DATABRICKS.read_text(encoding="utf-8")
    rows = re.findall(r"^\| [^|]+ \| (\S+) \| (\d+) \| `pyspark==(\S+)\.\*` \|$", guide, re.M)

    assert [(version, java) for version, java, _ in rows] == tested
    assert all(version == installed for version, _, installed in rows)
    versions = [version for version, _ in tested]
    sentence = f"ested on Spark {', '.join(versions[:-1])} and {versions[-1]}"
    for page in (README, CONFIGURATION, ROOT / "CHANGELOG.md"):
        assert sentence in page.read_text(encoding="utf-8"), page.name


def test_every_link_inside_the_docs_leads_somewhere() -> None:
    for page in (README, *(ROOT / "docs").glob("*.md")):
        text = page.read_text(encoding="utf-8")
        links = re.findall(r"\]\((?!https?:)([^)\s]+)\)|(?:src|href)=\"(?!https?:)([^\"]+)\"", text)
        for file, _, heading in ("".join(link).partition("#") for link in links):
            target = page.parent / file if file else page
            assert target.exists(), f"{page.name}: {file}"
            if heading:
                prose = re.sub(r"^```.*?^```$", "", target.read_text("utf-8"), flags=re.M | re.S)
                titles = re.findall(r"^#+ (.+)$", prose, re.M)
                slugs = {re.sub(r"[^\w\- ]", "", t.lower()).replace(" ", "-") for t in titles}
                assert heading in slugs, f"{page.name}: {file}#{heading}"
