"""From a dbt model to its finished SQL. The manifests are as dbt 1.12 and 2.0 write them."""

import json
from pathlib import Path
from typing import Any

import pytest

from pipefault.dbt import Model, find_model
from pipefault.errors import ConfigError

MODEL = "select id from {{ ref('orders') }}\n"
FINISHED = "select id from DEV.PUBLIC.orders"


@pytest.fixture
def model(tmp_path: Path) -> Path:
    path = tmp_path / "shop" / "models" / "staging" / "revenue.sql"
    path.parent.mkdir(parents=True)
    path.write_text(MODEL, encoding="utf-8")
    (tmp_path / "shop" / "dbt_project.yml").write_text("name: shop\n")
    return path


def manifest(
    model: Path, *, adapter: str = "snowflake", target: str = "target", **changes: Any
) -> None:
    node = {
        "package_name": "shop",
        "resource_type": "model",
        "original_file_path": "models/staging/revenue.sql",
        "raw_code": MODEL.strip(),
        "compiled_code": FINISHED,
    }
    package = node | {"package_name": "utils", "compiled_code": "select 'not yours'"}
    nodes = {
        "test.shop.other": {"resource_type": "test"},
        "model.utils.revenue": package,
        "model.shop.revenue": node | changes,
    }
    metadata = {"adapter_type": adapter, "project_name": "shop"}
    file = model.parents[2] / target / "manifest.json"
    file.parent.mkdir()
    file.write_text(json.dumps({"metadata": metadata, "nodes": nodes}))


@pytest.mark.parametrize("adapter", ["snowflake", "duckdb"])
def test_finds_the_finished_sql(model: Path, adapter: str) -> None:
    manifest(model, adapter=adapter)
    assert find_model(model) == Model(FINISHED, adapter)


def test_windows_line_endings_and_slashes(model: Path) -> None:
    model.write_bytes(b"\xef\xbb\xbf" + MODEL.replace("\n", "\r\n").encode())
    manifest(model, original_file_path="models\\staging\\revenue.sql")
    assert find_model(model) == Model(FINISHED, "snowflake")


def test_another_target_folder(model: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBT_TARGET_PATH", "built")
    manifest(model, target="built")
    assert find_model(model) is not None


def test_a_plain_file_is_not_a_model(model: Path, tmp_path: Path) -> None:
    alone = tmp_path / "alone.sql"
    alone.write_text("select 1")
    assert find_model(alone) is None

    model.write_text("select 1")
    assert find_model(model) is None  # nothing is compiled, and it needs no dbt

    finished = model.parents[2] / "target" / "compiled" / "revenue.sql"
    manifest(model, raw_code="select 1")
    finished.parent.mkdir()
    finished.write_text(FINISHED)
    assert find_model(finished) is None


def test_a_template_outside_a_project_is_left_to_the_parser(tmp_path: Path) -> None:
    alone = tmp_path / "alone.sql"
    alone.write_text(MODEL)
    assert find_model(alone) is None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"compiled_code": None}, "run dbt compile, and then this again"),
        ({"raw_code": "select 2"}, "revenue.sql has changed since dbt compile"),
        ({"original_file_path": "models/other.sql"}, "run dbt compile"),
        ({"adapter": "bigquery"}, "the dbt project is for bigquery"),
        ({"resource_type": "snapshot"}, "only models"),
    ],
)
def test_says_what_to_do(model: Path, changes: dict[str, Any], message: str) -> None:
    manifest(model, **changes)
    with pytest.raises(ConfigError) as caught:
        find_model(model)
    assert message in caught.value.message
    assert caught.value.path == "pipeline.callable"


def test_a_template_that_was_never_compiled(model: Path) -> None:
    with pytest.raises(ConfigError, match="run dbt compile"):
        find_model(model)


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"nodes": []}', '{"nodes": {"a": 1}}', '{"nodes": {}}']
)
def test_a_broken_manifest_is_no_surprise(model: Path, text: str) -> None:
    manifest(model)
    (model.parents[2] / "target" / "manifest.json").write_text(text)
    with pytest.raises(ConfigError, match="dbt compile"):
        find_model(model)
