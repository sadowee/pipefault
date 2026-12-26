import sys
import textwrap
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.conftest import ORDERS
from typer.testing import CliRunner, Result

from pipefault import cli
from pipefault.config import load_config


def invoke(*arguments: str) -> Result:
    return CliRunner().invoke(cli.app, list(arguments))


@pytest.fixture(autouse=True)
def _in_an_empty_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def test_creates_a_config_that_loads_and_says_what_to_edit() -> None:
    result = invoke("init")

    assert result.exit_code == 0
    config = load_config(Path("pipefault.yaml")).config
    assert config.pipeline.callable in result.stdout
    assert config.pipeline.input.as_posix() in result.stdout
    assert [path.name for path in Path().iterdir()] == ["pipefault.yaml"]


def test_the_path_can_be_chosen() -> None:
    assert invoke("init", "--config", "other.yaml").exit_code == 0
    assert Path("other.yaml").is_file()


def test_the_untouched_starter_runs_once_its_pipeline_and_data_exist() -> None:
    invoke("init")
    config = load_config(Path("pipefault.yaml")).config
    module, _, function = config.pipeline.callable.partition(":")
    source = Path(module.replace(".", "/")).with_suffix(".py")
    source.parent.mkdir(parents=True)
    source.write_text(f"def {function}(df):\n    return df.unique('order_id')\n")
    config.pipeline.input.parent.mkdir(parents=True)
    ORDERS.write_parquet(config.pipeline.input)

    result = invoke("run")

    assert result.exit_code == 0, result.output
    assert result.stdout.startswith(" PASSED ")


def test_an_existing_file_is_never_overwritten() -> None:
    Path("pipefault.yaml").write_text("mine")

    result = invoke("init")

    assert result.exit_code == 2
    assert "already exists" in result.stderr
    assert Path("pipefault.yaml").read_text() == "mine"


def test_a_link_to_nowhere_is_not_followed() -> None:
    Path("pipefault.yaml").symlink_to("elsewhere.yaml")

    assert invoke("init").exit_code == 2
    assert not Path("elsewhere.yaml").exists()


def test_a_missing_folder_is_an_environment_error() -> None:
    result = invoke("init", "--config", "no/such/folder.yaml")

    assert result.exit_code == 4
    assert "folder.yaml" in result.stderr


SUMMARY = "return df.group_by('customer_id').agg(pl.col('amount').sum())"


@pytest.fixture
def pipeline(tmp_path: Path) -> Callable[[str], str]:
    """Write a function and its data in the current folder, and return the function's name."""

    def write(body: str = SUMMARY) -> str:
        module = f"user_{uuid.uuid4().hex}"
        code = f"import polars as pl\n\n\ndef transform(df):\n{textwrap.indent(body, '    ')}\n"
        (tmp_path / f"{module}.py").write_text(code)
        (tmp_path / "data").mkdir()
        ORDERS.write_parquet(tmp_path / "data/orders.parquet")
        return f"{module}:transform"

    return write


def test_a_function_and_its_data_give_a_config_that_runs(pipeline: Callable[..., str]) -> None:
    function = pipeline()

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 0, result.output
    assert " CREATED  pipefault.yaml" in result.stdout
    assert "identified by customer_id" in result.stdout
    assert result.stdout.endswith("   pipefault run\n")
    config = load_config(Path("pipefault.yaml")).config
    assert config.pipeline.callable == function
    assert config.pipeline.input == Path("data/orders.parquet")
    run = invoke("run")
    assert run.exit_code == 1, run.output  # repeated orders change the sum, which is a finding
    assert "matches_baseline(customer_id)" in run.stdout


def test_what_was_left_out_is_said(pipeline: Callable[..., str]) -> None:
    result = invoke("init", pipeline("return df.select(pl.len())"), "data/orders.parquet")

    assert result.exit_code == 0
    assert "Left out most checks" in result.stdout
    assert "identified by" not in result.stdout
    assert "GUESS" not in result.stdout
    assert invoke("run").exit_code == 0


def test_paths_are_stored_from_the_folder_of_the_config(
    pipeline: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    function = pipeline()
    Path("elsewhere").mkdir()
    monkeypatch.chdir("elsewhere")

    result = invoke("init", function, "../data/orders.parquet", "-c", "../suite.yaml")

    assert result.exit_code == 0, result.output
    loaded = load_config(Path("../suite.yaml"))
    assert loaded.config.pipeline.input == Path("data/orders.parquet")
    assert invoke("run", "-c", "../suite.yaml").exit_code == 1


def test_data_outside_the_folder_of_the_config(pipeline: Callable[..., str]) -> None:
    function = pipeline()
    Path("suites").mkdir()
    module = f"{function.partition(':')[0]}.py"
    Path(module).rename(Path("suites", module))

    result = invoke("init", function, "data/orders.parquet", "-c", "suites/a.yaml")

    assert result.exit_code == 0, result.output
    loaded = load_config(Path("suites/a.yaml"))
    assert loaded.config.pipeline.input == Path("../data/orders.parquet")
    assert invoke("run", "-c", "suites/a.yaml").exit_code == 1


@pytest.mark.parametrize("link", [False, True])
def test_nothing_runs_if_the_config_exists(pipeline: Callable[..., str], link: bool) -> None:
    function = pipeline("open('ran', 'w').close()\nreturn df")
    config = Path("pipefault.yaml")
    config.symlink_to("nowhere.yaml") if link else config.write_text("mine")

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 2
    assert "already exists" in result.stderr
    assert not Path("ran").exists()
    assert not Path("nowhere.yaml").exists()


def test_nothing_runs_if_the_folder_is_missing(pipeline: Callable[..., str]) -> None:
    function = pipeline("open('ran', 'w').close()\nreturn df")

    result = invoke("init", function, "data/orders.parquet", "-c", "no/such.yaml")

    assert result.exit_code == 4
    assert "Could not write" in result.stderr
    assert not Path("ran").exists()


@pytest.mark.parametrize(
    ("body", "exit_code", "message"),
    [
        ("raise ValueError('SECRET-7')", 3, "fails on clean input: ValueError at "),
        ("return df.lazy()", 3, "Call .collect() on it first"),
        ("return df.clear()", 3, "returns no rows"),
    ],
)
def test_nothing_is_written_if_the_function_gives_nothing_to_check(
    pipeline: Callable[..., str], body: str, exit_code: int, message: str
) -> None:
    result = invoke("init", pipeline(body), "data/orders.parquet")

    assert result.exit_code == exit_code
    assert message in result.stderr
    assert "SECRET" not in result.output
    assert not Path("pipefault.yaml").exists()


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["{function}"], "both"),
        (["--engine", "spark"], "both"),
        (["pipelines/orders.py", "data/orders.parquet"], "module:function"),
        (["{function}", "data/none.parquet"], "data/none.parquet does not exist"),
        (["{function}x", "data/orders.parquet"], "has no function named"),
        (["no_such_module:transform", "data/orders.parquet"], "No module named"),
        (["{function}", "empty.csv"], "has no rows"),
    ],
)
def test_mistakes_in_the_command(
    pipeline: Callable[..., str], arguments: list[str], message: str
) -> None:
    function = pipeline()
    Path("empty.csv").write_text("customer_id,amount\n")

    result = invoke("init", *(argument.format(function=function) for argument in arguments))

    assert result.exit_code == 2
    assert message in result.stderr
    assert not Path("pipefault.yaml").exists()


def test_without_pyspark_the_message_says_what_needs_it(
    pipeline: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    function = pipeline()
    monkeypatch.setitem(sys.modules, "pyspark", None)

    result = invoke("init", function, "data/orders.parquet", "--engine", "spark")

    assert result.exit_code == 2
    assert "--engine spark: needs PySpark" in result.stderr


@pytest.mark.spark
@pytest.mark.usefixtures("spark_engine")
def test_a_function_for_spark(pipeline: Callable[..., str]) -> None:
    function = pipeline("return df.groupBy('customer_id').sum('amount')")

    result = invoke("init", function, "data/orders.parquet", "--engine", "spark")

    assert result.exit_code == 0, result.output
    assert load_config(Path("pipefault.yaml")).config.pipeline.engine == "spark"
    assert "identified by customer_id" in result.stdout
