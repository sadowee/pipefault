"""The finished SQL of a dbt model, from the manifest that ``dbt compile`` writes.

This never starts dbt, so the login and the version of dbt stay the user's business.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pipefault.errors import ConfigError

_COMPILE = "run dbt compile, and then this again"


@dataclass(frozen=True)
class Model:
    sql: str
    dialect: str


def is_template(sql: str) -> bool:
    return "{{" in sql or "{%" in sql


def find_model(path: Path) -> Model | None:
    """The model in this file, or None if it is a plain ``.sql`` file."""
    path = path.parent.resolve() / path.name
    project = next((p for p in path.parents if (p / "dbt_project.yml").is_file()), None)
    if project is None or not path.is_file():
        return None
    try:
        written = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return None  # whoever reads the query says what is wrong
    target = project / os.environ.get("DBT_TARGET_PATH", "target")
    dialect, project_name, nodes = _manifest(target / "manifest.json")
    here = path.relative_to(project).as_posix()
    node = next(
        (n for n in nodes if n.get("package_name") == project_name and _file(n) == here), None
    )
    if node is None:
        if is_template(written):
            raise _problem(f"dbt has no finished SQL for {path.name}; {_COMPILE}")
        return None
    if node.get("resource_type") not in ("model", "analysis"):
        raise _problem(f"{path.name} is a {node.get('resource_type')}, and only models can be run")
    if dialect not in ("duckdb", "snowflake"):
        raise _problem(
            f"the dbt project is for {dialect}, and pipefault can only run models for Snowflake "
            "and DuckDB"
        )
    if _text(node.get("raw_code")) != _text(written):
        raise _problem(f"{path.name} has changed since dbt compile; {_COMPILE}")
    if not node.get("compiled_code"):
        raise _problem(f"dbt has no finished SQL for {path.name}; {_COMPILE}")
    return Model(str(node["compiled_code"]), dialect)


def _problem(message: str) -> ConfigError:
    return ConfigError(message, "pipeline.callable")


def _file(node: dict[str, Any]) -> str:
    return str(node.get("original_file_path")).replace("\\", "/")


def _text(sql: object) -> str:
    return "\n".join(str(sql).split("\r\n")).strip()


def _manifest(file: Path) -> tuple[str, str, list[dict[str, Any]]]:
    """The project's database, its name and everything in it. Empty if this is not a manifest."""
    try:
        manifest = json.loads(file.read_text(encoding="utf-8"))
        nodes = [node for node in manifest["nodes"].values() if isinstance(node, dict)]
        about = manifest["metadata"]
        return str(about["adapter_type"]), str(about["project_name"]), nodes
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", "", []
