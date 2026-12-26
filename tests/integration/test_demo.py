import json
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from pipefault.cli import app
from pipefault.config import load_config
from pipefault.demo import write_demo
from pipefault.demo.data import make_orders
from pipefault.models import AssertionResult, Status, SuiteStatus
from pipefault.runner import run_suite


def demo(directory: Path, monkeypatch: pytest.MonkeyPatch) -> Result:
    monkeypatch.chdir(directory)
    return CliRunner().invoke(app, ["demo"])


def test_the_demo_data_is_reproducible() -> None:
    assert make_orders().equals(make_orders())
    assert make_orders()["order_id"].is_unique().all()
    assert make_orders().null_count().sum_horizontal().item() == 0


def test_the_naive_pipeline_fails_where_ordinary_checks_are_blind(tmp_path: Path) -> None:
    naive, _ = write_demo(tmp_path)

    report = run_suite(load_config(naive))

    assert report.status == SuiteStatus.FAILED
    duplicates = next(s for s in report.scenarios if s.type == "duplicate_rows")
    results = {check.type: check for check in duplicates.assertions}
    assert results["not_null"].status == Status.PASSED
    assert results["unique"].status == Status.PASSED
    check: AssertionResult = results["matches_baseline"]
    assert check.status == Status.FAILED
    assert check.details["differing_columns"] == ["orders", "revenue"]


def test_the_hardened_pipeline_survives_every_fault(tmp_path: Path) -> None:
    _, hardened = write_demo(tmp_path)

    report = run_suite(load_config(hardened))

    assert report.status == SuiteStatus.PASSED
    assert {s.status for s in report.scenarios} == {Status.PASSED}


def test_the_demo_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = demo(tmp_path, monkeypatch)

    assert result.exit_code == 0
    assert "\n FAILED  2 of 2 scenarios failed\n" in result.stdout
    assert "\n PASSED  2 of 2 scenarios passed\n" in result.stdout
    written = sorted((tmp_path / ".pipefault/demo/runs").glob("*/report.json"))
    assert {json.loads(p.read_text())["status"] for p in written} == {"failed", "passed"}


@pytest.mark.parametrize(
    "link",
    [
        ".pipefault",
        ".pipefault/demo",
        ".pipefault/demo/runs",
        ".pipefault/demo/naive.yaml",
        ".pipefault/demo/orders.parquet",
    ],
)
def test_the_demo_does_not_write_through_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link: str
) -> None:
    """Git stores links, so a cloned project could point one at any file."""
    kept = tmp_path / "kept"
    path = tmp_path / "project" / link
    path.parent.mkdir(parents=True)
    if path.suffix:
        kept.write_text("mine")
    else:
        kept.mkdir()
    path.symlink_to(kept, target_is_directory=kept.is_dir())

    result = demo(tmp_path / "project", monkeypatch)

    assert result.exit_code == 4
    assert "is a link" in result.stderr
    assert not list(kept.iterdir()) if kept.is_dir() else kept.read_text() == "mine"


def test_the_demo_can_be_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert demo(tmp_path, monkeypatch).exit_code == 0
    assert demo(tmp_path, monkeypatch).exit_code == 0


def test_the_demo_configs_work_with_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    demo(tmp_path, monkeypatch)

    result = CliRunner().invoke(app, ["run", "--config", ".pipefault/demo/naive.yaml"])

    assert result.exit_code == 1
