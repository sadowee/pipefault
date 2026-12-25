"""The reference pages and the example workflow agree with the code."""

import re
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from pipefault.config import AnyAssertion, AnyDriftCheck, AnyScenario, load_config

ROOT = Path(__file__).parents[2]
SCENARIOS = ROOT / "docs" / "scenarios.md"
README = ROOT / "README.md"
CONFIGURATION = ROOT / "docs" / "configuration.md"
DETECTORS = ROOT / "docs" / "detectors.md"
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
    blocks = [b for p in (README, SCENARIOS, CONFIGURATION) for b in _yaml_blocks(p)]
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
    start = text.index("<summary><strong>Every fault, check and drift detector</strong>")
    table = text[start : text.index("</details>", start)]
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


@pytest.mark.parametrize(("page", "names"), [(README, 1), (DETECTORS, 3)])
def test_benchmark_tables_are_copies_of_the_generated_report(page: Path, names: int) -> None:
    blocks, generated = _benchmark_blocks(page), _benchmark_blocks(BENCHMARK)

    assert len(blocks) == names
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


@pytest.mark.parametrize("page", [README, DETECTORS])
def test_drift_sections_load(page: Path, tmp_path: Path) -> None:
    sections = [b for b in _yaml_blocks(page) if b.startswith("drift:")]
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
