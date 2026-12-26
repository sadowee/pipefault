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
