"""The pytest helper must agree with ``pipefault run``."""

import subprocess
import sys
import warnings
from pathlib import Path

import pytest
from tests.conftest import CHECKS, MakeProject, Project
from typer.testing import CliRunner

from pipefault import cli, testing
from pipefault.models import SuiteStatus
from pipefault.testing import PipefaultWarning, check_suite

UNIQUE = "\n  - {type: unique, columns: [order_id]}\n"
WARNING = "\n  - {type: unique, columns: [order_id], blocking: false}\n"


def exit_code(project: Project) -> int:
    return CliRunner().invoke(cli.app, ["run", "--config", str(project.config)]).exit_code


def run_pytest(directory: Path, *options: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *options],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_passing_suite_passes_and_returns_the_report(make_project: MakeProject) -> None:
    project = make_project()

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        report = check_suite(project.config)

    assert (report.status, exit_code(project)) == (SuiteStatus.PASSED, 0)


@pytest.mark.parametrize(
    ("transform", "options", "code", "message"),
    [
        ("return df", {"assertions": UNIQUE}, 1, "duplicated key"),
        ("return df", {"scenarios": "  - {type: nope}"}, 2, "scenarios\\[0\\]"),
        ("raise ValueError('SECRET-7')", {}, 3, "BASELINE INVALID"),
        ("pl.DataFrame().write_parquet(DATA)\nreturn df", {}, 4, "changed during the run"),
    ],
)
def test_every_other_exit_code_fails_the_test(
    make_project: MakeProject, transform: str, options: dict[str, str], code: int, message: str
) -> None:
    path = "__import__('pathlib').Path(__file__).with_name('orders.parquet')"
    project = make_project(transform.replace("DATA", path), **options)

    with pytest.raises(pytest.fail.Exception, match=message) as caught:
        check_suite(project.config)

    assert "SECRET-7" not in str(caught.value)
    assert exit_code(make_project(transform.replace("DATA", path), **options)) == code


class Panic(BaseException):
    """Polars panics are not Exceptions either."""


@pytest.mark.parametrize("error", [RuntimeError, SystemExit, Panic])
def test_a_crash_in_pipefault_fails_the_test_without_its_message(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def crash(*_: object, **__: object) -> None:
        raise error("SECRET-7")

    monkeypatch.setattr(testing, "run_suite", crash)

    with pytest.raises(pytest.fail.Exception, match=error.__name__) as caught:
        check_suite(make_project().config)

    assert "SECRET-7" not in str(caught.value)


def test_error_messages_appear_on_request(make_project: MakeProject) -> None:
    project = make_project("raise ValueError('SECRET-7')")

    with pytest.raises(pytest.fail.Exception, match="SECRET-7"):
        check_suite(project.config, include_error_messages=True)


def test_checking_nothing_skips_the_test(make_project: MakeProject) -> None:
    with pytest.raises(pytest.skip.Exception, match="nothing was checked"):
        check_suite(make_project("return df.head(0)").config)


def test_a_warning_passes_but_is_shown(make_project: MakeProject) -> None:
    with pytest.warns(PipefaultWarning, match="duplicated key"):
        report = check_suite(make_project(assertions=WARNING).config)

    assert report.status == SuiteStatus.WARNING


def test_a_skip_beside_a_pass_is_shown(make_project: MakeProject) -> None:
    project = make_project(
        "return df if df.height != 105 else df.head(0)",
        scenarios=(
            "  - {type: duplicate_rows, fraction: 0.05}\n"
            "  - {type: null_spike, columns: [amount], fraction: 0.1}"
        ),
    )

    with pytest.warns(PipefaultWarning, match="nothing was checked"):
        report = check_suite(project.config)

    assert report.status == SuiteStatus.PASSED


def test_pytest_output_does_not_quote_data(tmp_path: Path) -> None:
    """pytest prints chained exceptions, and the parser's message quotes the row."""
    (tmp_path / "bad.csv").write_text('a,b\n1,2\n1,2,"SECRET-7\n')
    (tmp_path / "steps.py").write_text("def transform(df):\n    return df\n")
    (tmp_path / "pipefault.yaml").write_text(
        "version: 1\npipeline: {callable: 'steps:transform', input: bad.csv}\n"
        "scenarios: [{type: duplicate_rows, fraction: 0.5}]\n"
        f"assertions:{CHECKS}"
    )
    (tmp_path / "test_suite.py").write_text(
        "from pipefault.testing import check_suite\n\ndef test_it():\n    check_suite()\n"
    )

    result = run_pytest(tmp_path)

    assert result.returncode == 1, result.stdout
    assert "Configuration error" in result.stdout
    assert "SECRET-7" not in result.stdout + result.stderr


def write_same_named_project(directory: Path, multiplier: int) -> Path:
    directory.mkdir()
    (directory / "steps.py").write_text(
        "from helpers import multiplier\n\n"
        "def transform(df):\n    return df.with_columns(df['amount'] * multiplier)\n"
    )
    (directory / "helpers.py").write_text(f"multiplier = {multiplier}\n")
    (directory / "orders.csv").write_text("amount\n1\n2\n")
    (directory / "pipefault.yaml").write_text(
        "version: 1\npipeline: {callable: 'steps:transform', input: orders.csv}\n"
        "scenarios: [{type: duplicate_rows, fraction: 0.5}]\n"
        "assertions: [{type: matches_baseline, keys: [amount], scenarios: [duplicate_rows]}]\n"
    )
    return directory / "pipefault.yaml"


def test_projects_whose_modules_share_a_name_stay_apart(tmp_path: Path) -> None:
    """Python caches modules by name, so the second suite could test the first one's code."""
    good = write_same_named_project(tmp_path / "good", 1)
    bad = write_same_named_project(tmp_path / "bad", 1)
    (bad.parent / "helpers.py").write_text("raise ValueError('the second project')\n")
    before = set(sys.modules)

    with pytest.raises(pytest.fail.Exception, match="duplicated"):
        check_suite(good)
    with pytest.raises(pytest.fail.Exception, match="importing 'steps' raised ValueError"):
        check_suite(bad)

    assert not {"steps", "helpers"} & (set(sys.modules) - before)


def test_a_helper_the_test_file_imported_does_not_replace_the_projects_own(tmp_path: Path) -> None:
    """The project's helper does nothing, so the suite must fail."""
    clean = "def clean(df):\n    return df.unique('id')\n"
    for name, helper in (("one", clean), ("two", "def clean(df):\n    return df\n")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "helpers.py").write_text(helper)
    (tmp_path / "two" / "jobs.py").write_text(
        "from helpers import clean\n\ndef transform(df):\n    return clean(df)\n"
    )
    (tmp_path / "two" / "ids.csv").write_text("id\n1\n2\n")
    (tmp_path / "two" / "pipefault.yaml").write_text(
        "version: 1\npipeline: {callable: 'jobs:transform', input: ids.csv}\n"
        "scenarios: [{type: duplicate_rows, fraction: 0.5}]\n"
        "assertions: [{type: unique, columns: [id]}]\n"
    )
    (tmp_path / "test_suite.py").write_text(
        "import sys\nfrom pipefault.testing import check_suite\n\n"
        "sys.path.insert(0, 'one')\nimport helpers\n\n"
        "def test_it():\n    check_suite('two/pipefault.yaml')\n"
    )

    result = run_pytest(tmp_path)

    assert result.returncode == 1, result.stdout
    assert "duplicated key" in result.stdout


def write_ids_project(directory: Path, scenario: str) -> None:
    (directory / "ids.csv").write_text("id\n1\n2\n")
    (directory / "pipefault.yaml").write_text(
        "version: 1\npipeline: {callable: 'jobs:transform', input: ids.csv}\n"
        f"scenarios: [{scenario}]\nassertions: [{{type: unique, columns: [id]}}]\n"
    )


def test_a_test_helper_does_not_replace_the_projects_own(tmp_path: Path) -> None:
    """tests/helpers.py is inside the project, but it is not what the project imports."""
    write_ids_project(tmp_path, "{type: duplicate_rows, fraction: 0.5}")
    (tmp_path / "helpers.py").write_text("def clean(df):\n    return df\n")
    (tmp_path / "jobs.py").write_text(
        "from helpers import clean\n\ndef transform(df):\n    return clean(df)\n"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/helpers.py").write_text("def clean(df):\n    return df.unique('id')\n")
    (tmp_path / "tests/test_suite.py").write_text(
        "import helpers\nfrom pipefault.testing import check_suite\n\n"
        "def test_it():\n    check_suite()\n"
    )

    result = run_pytest(tmp_path)

    assert result.returncode == 1, result.stdout
    assert "duplicated key" in result.stdout


def test_a_warning_is_not_a_rejection(tmp_path: Path) -> None:
    """pytest can turn warnings into errors, and pipefault run does not."""
    write_ids_project(tmp_path, "{type: duplicate_rows, fraction: 0.5, expect: rejection}")
    (tmp_path / "jobs.py").write_text(
        "import warnings\n\ndef transform(df):\n    if df.height > 2:\n"
        "        warnings.warn('odd input')\n    return df\n"
    )
    (tmp_path / "test_suite.py").write_text(
        "from pipefault.testing import check_suite\n\ndef test_it():\n    check_suite()\n"
    )

    result = run_pytest(tmp_path, "-W", "error")

    assert result.returncode == 1, result.stdout
    assert "expected to reject" in result.stdout
