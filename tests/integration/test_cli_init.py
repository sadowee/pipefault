import re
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
        ("return pl.read_csv(df)", 3, "It gets one polars dataframe, not a file"),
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
        (["pipelines/orders.py", "data/orders.parquet"], "pipelines/orders.py does not exist"),
        (["orders", "data/orders.parquet"], "file:function"),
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


def test_a_function_can_be_named_by_its_file(pipeline: Callable[..., str]) -> None:
    module, _, function = pipeline().partition(":")

    result = invoke("init", f"{module}.py:{function}", "data/orders.parquet")

    assert result.exit_code == 0, result.output
    assert load_config(Path("pipefault.yaml")).config.pipeline.callable == f"{module}:{function}"


@pytest.mark.parametrize("command", ["init", "run"])
def test_the_only_function_of_a_file_needs_no_name(
    pipeline: Callable[..., str], command: str
) -> None:
    module = pipeline().partition(":")[0]
    with Path(f"{module}.py").open("a") as file:
        file.write("\n\ndef _helper(x):\n    pass\n\n\ndef join(a, b):\n    pass\n")
        file.write("\n\ndef main(path):\n    pass\n\n\ndef log(text=''):\n    pass\n")

    result = invoke(command, f"{module}.py", "data/orders.parquet")

    assert load_config(Path("pipefault.yaml")).config.pipeline.callable == f"{module}:transform"
    assert result.exit_code == (1 if command == "run" else 0), result.output


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("def load(path): ...\ndef clean(df, *, how=1): ...", "steps.py:load or steps.py:clean"),
        ("import polars as pl", "no function that takes one dataframe"),
        # These run without an input, so they would do their work and ignore the faults.
        ("def main(argv=None): ...", "no function that takes one dataframe"),
        ("def job(path='orders.csv'): ...", "no function that takes one dataframe"),
        (
            "if 1 > 2:\n    ...\ndef f(df): ...\ndef f(df): ...\ndef g(df): ...",
            "name one: steps.py:f or steps.py:g",
        ),
        ("def f(:", "cannot read steps.py"),
        ("\0", "cannot read steps.py"),
    ],
    ids=["several", "none", "main", "a default", "twice", "a mistake", "not text"],
)
def test_a_file_that_leaves_the_function_open_is_not_run(code: str, message: str) -> None:
    Path("steps.py").write_text(f"open('ran', 'w').close()\n{code}\n")
    ORDERS.write_csv("orders.csv")

    result = invoke("run", "steps.py", "orders.csv")

    assert result.exit_code == 2
    assert message in result.stderr
    assert not Path("ran").exists()
    assert not Path("pipefault.yaml").exists()


def test_run_starts_from_a_function_and_its_data(pipeline: Callable[..., str]) -> None:
    command = ("run", pipeline(), "data/orders.parquet")

    first = invoke(*command)

    assert first.exit_code == 1, first.output
    assert " CREATED  pipefault.yaml" in first.stdout
    assert "GUESS" in first.stdout
    assert " scenarios failed" in first.stdout
    config = Path("pipefault.yaml")
    config.write_text(config.read_text().replace("seed: 42", "seed: 7"))
    for again in (invoke(*command), invoke("run")):
        assert again.exit_code == 1, again.output
        assert "CREATED" not in again.stdout
        assert "seed 7" in again.stdout


def test_run_does_not_use_a_config_for_something_else(pipeline: Callable[..., str]) -> None:
    function = pipeline("open('ran', 'w').close()\nreturn df")
    invoke("init")
    before = Path("pipefault.yaml").read_text()

    result = invoke("run", function, "data/orders.parquet")

    assert result.exit_code == 2
    assert "pipefault.yaml is for pipelines.orders:transform" in result.stderr
    assert "-c" in result.stderr
    assert Path("pipefault.yaml").read_text() == before
    assert not Path("ran").exists()


def test_run_writes_where_it_is_told_to(pipeline: Callable[..., str]) -> None:
    function = pipeline()
    Path("suites").mkdir()
    Path(f"{function.partition(':')[0]}.py").rename(f"suites/{function.partition(':')[0]}.py")
    command = ("run", function, "data/orders.parquet", "-c", "suites/a.yaml")

    assert invoke(*command).exit_code == 1
    assert invoke(*command).exit_code == 1
    assert load_config(Path("suites/a.yaml")).config.pipeline.callable == function


def test_run_finds_its_config_after_a_function_was_added(pipeline: Callable[..., str]) -> None:
    file = f"{pipeline().partition(':')[0]}.py"
    command = ("run", file, "data/orders.parquet")
    assert invoke(*command).exit_code == 1
    with Path(file).open("a") as code:
        code.write("\n\ndef tidy(df):\n    return df\n")

    again = invoke(*command)

    assert again.exit_code == 1, again.output
    assert " scenarios failed" in again.stdout


@pytest.mark.parametrize("named", ["", ":transform"])
@pytest.mark.parametrize("absolute", [False, True])
def test_a_file_is_found_from_the_current_folder(
    pipeline: Callable[..., str], tmp_path: Path, named: str, absolute: bool
) -> None:
    module = pipeline().partition(":")[0]
    Path("suites").mkdir()
    Path(f"{module}.py").rename(f"suites/{module}.py")
    file = f"{tmp_path if absolute else '.'}/suites/{module}.py{named}"

    result = invoke("run", file, "data/orders.parquet", "-c", "suites/a.yaml")

    assert result.exit_code == 1, result.output
    assert load_config(Path("suites/a.yaml")).config.pipeline.callable == f"{module}:transform"


def test_a_file_outside_the_folder_of_the_config(
    pipeline: Callable[..., str], tmp_path: Path
) -> None:
    file = f"{pipeline().partition(':')[0]}.py"
    Path("suites").mkdir()

    result = invoke("run", file, "data/orders.parquet", "-c", "suites/a.yaml")

    assert result.exit_code == 2
    assert f"{file} is not in the config's folder" in result.stderr
    assert str(tmp_path) not in result.output


def test_a_refusal_shows_no_full_path(pipeline: Callable[..., str], tmp_path: Path) -> None:
    function = pipeline()
    invoke("init", function, "data/orders.parquet")
    config = Path("pipefault.yaml")
    text = config.read_text().replace("data/orders.parquet", f"{tmp_path.as_posix()}/data/b.csv")
    config.write_text(text)

    result = invoke("run", function, "data/orders.parquet")

    assert result.exit_code == 2
    assert "data/b.csv, so nothing was run" in result.stderr
    assert str(tmp_path) not in result.output


def test_run_does_not_follow_a_link_to_nowhere(pipeline: Callable[..., str]) -> None:
    function = pipeline("open('ran', 'w').close()\nreturn df")
    Path("pipefault.yaml").symlink_to("elsewhere.yaml")

    result = invoke("run", function, "data/orders.parquet")

    assert result.exit_code == 2
    assert "already exists" in result.stderr
    assert not Path("ran").exists()


@pytest.mark.parametrize("argument", ["other.yaml", "orders.py"])
def test_run_needs_the_function_and_the_data(argument: str) -> None:
    result = invoke("run", argument)

    assert result.exit_code == 2
    assert "pipefault run pipelines/orders.py data/orders.csv" in result.stderr


def test_run_with_a_function_that_fails_writes_nothing(pipeline: Callable[..., str]) -> None:
    result = invoke("run", pipeline("raise ValueError('SECRET-7')"), "data/orders.parquet")

    assert result.exit_code == 3
    assert "ValueError" in result.stderr
    assert "SECRET-7" not in result.output
    assert not Path("pipefault.yaml").exists()


PANDAS_BODIES = {
    "imported": "return pd.DataFrame(df).groupby('customer_id')[['amount']].sum()",
    "not imported": "return df.groupby('customer_id').agg(total=('amount', 'sum'))",
}


@pytest.mark.parametrize("body", PANDAS_BODIES.values(), ids=PANDAS_BODIES)
def test_a_pandas_function_needs_no_option(pipeline: Callable[..., str], body: str) -> None:
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    function = pipeline(body)
    if "pd." in body:
        file = Path(f"{function.partition(':')[0]}.py")
        file.write_text(file.read_text().replace("import polars as pl", "import pandas as pd"))

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 0, result.output
    assert load_config(Path("pipefault.yaml")).config.pipeline.engine == "pandas"
    assert "uses pandas" in result.stdout


@pytest.mark.parametrize(
    ("imports", "body", "engine"),
    [
        ("import pandas as pd", "return df[['customer_id', 'amount']]", "pandas"),
        ("import pandas as pd", "return df.unique('customer_id')", "polars"),
        ("import pandas as pd\nimport polars as pl", "return df[['customer_id']]", "polars"),
    ],
    ids=["works on both", "works on polars only", "imports both"],
)
def test_the_imports_decide_if_both_kinds_would_work(
    pipeline: Callable[..., str], imports: str, body: str, engine: str
) -> None:
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    function = pipeline(body)
    file = Path(f"{function.partition(':')[0]}.py")
    file.write_text(file.read_text().replace("import polars as pl", imports))

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 0, result.output
    assert load_config(Path("pipefault.yaml")).config.pipeline.engine == engine
    assert ("uses pandas" in result.stdout) is (engine == "pandas")


def test_a_pandas_function_without_the_extra_says_what_to_install(
    pipeline: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    function = pipeline(PANDAS_BODIES["not imported"])
    monkeypatch.setitem(sys.modules, "pyarrow", None)

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 2
    assert "uses pandas" in result.stderr
    assert "pipefault[pandas]" in result.stderr


def test_a_wrong_guess_does_not_hide_the_first_error(pipeline: Callable[..., str]) -> None:
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    function = pipeline("return df.select(col('typo'))")
    file = Path(f"{function.partition(':')[0]}.py")
    file.write_text(
        file.read_text().replace(
            "import polars as pl", "import pandas as pd\nfrom polars import col"
        )
    )

    result = invoke("init", function, "data/orders.parquet")

    assert result.exit_code == 3
    fails = "the transformation fails on clean input"
    # Which error it is depends on the version of pandas.
    assert re.search(rf"With pandas: {fails}: \w+ at {re.escape(str(file))}:6", result.stderr)
    assert f"With polars: {fails}: ColumnNotFoundError at {file}:6" in result.stderr
    assert "--engine" not in result.stderr


def test_an_engine_the_user_named_is_not_replaced(pipeline: Callable[..., str]) -> None:
    function = pipeline(PANDAS_BODIES["not imported"])

    result = invoke("init", function, "data/orders.parquet", "--engine", "polars")

    assert result.exit_code == 3
    assert "seems to use pandas, so try --engine pandas" in result.stderr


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
