import importlib
import sys
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipefault.errors import ConfigError
from pipefault.loading import import_path, load_callable, load_frame

FRAME = pl.DataFrame({"id": [1, 2], "name": ["a", None]})


def test_loads_parquet_and_csv(tmp_path: Path) -> None:
    FRAME.write_parquet(tmp_path / "data.parquet")
    FRAME.write_csv(tmp_path / "data.csv")

    assert_frame_equal(load_frame(tmp_path / "data.parquet"), FRAME)
    assert_frame_equal(load_frame(tmp_path / "data.csv"), FRAME)


def test_csv_types_come_from_the_whole_file(tmp_path: Path) -> None:
    """A late text value must not crash the load or be read as null."""
    path = tmp_path / "data.csv"
    path.write_text("code\n" + "1\n" * 5000 + "x\n")

    assert load_frame(path)["code"].to_list()[-1] == "x"


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [("a.txt", b"x", "Parquet or CSV"), ("a.parquet", b"not parquet", "cannot read")],
)
def test_unusable_input_is_a_config_error(
    tmp_path: Path, name: str, content: bytes, why: str
) -> None:
    (tmp_path / name).write_bytes(content)

    with pytest.raises(ConfigError, match=why):
        load_frame(tmp_path / name)


def test_missing_input_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_frame(tmp_path / "nope.csv")


def test_loads_a_callable_from_the_project(tmp_path: Path) -> None:
    (tmp_path / "proj_ok.py").write_text("def double(x):\n    return x * 2\n")
    before = list(sys.path)

    with import_path(tmp_path):
        double = load_callable("proj_ok:double", tmp_path)

    assert double(4) == 8
    assert sys.path == before


@pytest.mark.parametrize(
    ("source", "spec", "why"),
    [
        (None, "proj_none:f", "proj_none"),
        ("x = 1\n", "proj_attr:f", "no function named 'f'"),
        ("f = 1\n", "proj_int:f", "not callable"),
        ("def f(:\n", "proj_syntax:f", "SyntaxError"),
        ("raise SystemExit(0)\n", "proj_exit:f", "SystemExit"),
    ],
)
def test_an_unusable_callable_is_a_config_error(
    tmp_path: Path, source: str | None, spec: str, why: str
) -> None:
    if source is not None:
        (tmp_path / f"{spec.split(':')[0]}.py").write_text(source)

    with import_path(tmp_path), pytest.raises(ConfigError, match=why) as caught:
        load_callable(spec, tmp_path)

    assert caught.value.path == "pipeline.callable"


def write(path: Path, source: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return path


def test_a_module_python_cannot_replace_is_refused(tmp_path: Path) -> None:
    """Python would run the standard library's module and not the project's."""
    write(tmp_path / "wave.py", "def open(df): ...\n")

    importlib.import_module("wave")
    with import_path(tmp_path), pytest.raises(ConfigError, match="another") as caught:
        load_callable("wave:open", tmp_path)

    assert caught.value.path == "pipeline.callable"


@pytest.mark.parametrize(
    ("helper", "statement"),
    [
        ("aid_one.py", "from aid_one import NAME"),
        ("aid_two/__init__.py", "from aid_two import NAME"),
        ("aid_three/deep.py", "from aid_three.deep import NAME"),
        ("aid_four/deep.py", "from aid_four import deep; NAME = deep.NAME"),
    ],
)
def test_another_projects_helper_is_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, helper: str, statement: str
) -> None:
    """A test file may already have imported a module of the same name."""
    for project in ("one", "two"):
        write(tmp_path / project / helper, f"NAME = {project!r}\n")
        write(tmp_path / project / "steps_aside.py", f"{statement}\ndef which(): return NAME\n")
    name = helper.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    monkeypatch.syspath_prepend(tmp_path / "one")
    theirs = importlib.import_module(name)

    with import_path(tmp_path / "two"):
        which = load_callable("steps_aside:which", tmp_path / "two")

    assert which() == "two"
    assert sys.modules[name] is theirs
    assert importlib.import_module(name) is theirs
    for loaded in [n for n in sys.modules if n.partition(".")[0] == name.partition(".")[0]]:
        monkeypatch.delitem(sys.modules, loaded)


def test_only_the_projects_own_modules_are_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(
        tmp_path / "forgettable/nested/steps.py", "import wave, vendored\ndef transform(df): ...\n"
    )
    installed = tmp_path / ".venv/lib/site-packages"
    write(installed / "vendored.py", "")
    monkeypatch.syspath_prepend(installed)

    with import_path(tmp_path):
        load_callable("forgettable.nested.steps:transform", tmp_path)

    assert not any(name.startswith("forgettable") for name in sys.modules)
    assert {"wave", "vendored"} <= set(sys.modules)
    monkeypatch.delitem(sys.modules, "vendored")


def test_a_project_is_imported_afresh_for_every_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As a new process would. Code can read the environment when it is imported."""
    write(tmp_path / "afresh.py", "import os\nMODE = os.environ['MODE']\ndef mode(): return MODE\n")

    for expected in ("one", "two"):
        monkeypatch.setenv("MODE", expected)
        with import_path(tmp_path):
            assert load_callable("afresh:mode", tmp_path)() == expected


@pytest.mark.parametrize("imported_before", [True, False])
def test_running_another_projects_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, imported_before: bool
) -> None:
    """A package anywhere on the path beats a folder without __init__.py."""
    write(tmp_path / "one/aid_five/__init__.py", "")
    write(tmp_path / "one/aid_five/deep.py", "")
    write(tmp_path / "two/aid_five/deep.py", "")
    write(tmp_path / "two/steps_five.py", "import aid_five.deep\ndef transform(df): ...\n")
    monkeypatch.syspath_prepend(tmp_path / "one")
    if imported_before:
        monkeypatch.setitem(sys.modules, "aid_five", importlib.import_module("aid_five"))

    with pytest.raises(ConfigError, match=r"'aid_five\.deep'"), import_path(tmp_path / "two"):
        load_callable("steps_five:transform", tmp_path / "two")

    for name in ("aid_five", "aid_five.deep"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def test_a_module_that_replaces_itself_is_accepted(tmp_path: Path) -> None:
    write(
        tmp_path / "settings_object.py",
        "import sys\nclass Settings: ...\nsys.modules[__name__] = Settings()\n",
    )
    write(tmp_path / "steps_six.py", "import settings_object\ndef transform(df): ...\n")

    with import_path(tmp_path):
        load_callable("steps_six:transform", tmp_path)


def test_everything_is_put_back_after_odd_code(tmp_path: Path) -> None:
    """torch.classes is a real module whose __path__ raises."""
    write(
        tmp_path / "steps_seven.py",
        "import sys, types\nsys.path.insert(0, 'added')\n"
        "class Odd(types.ModuleType):\n"
        "    def __getattr__(self, name): raise RuntimeError(name)\n"
        "sys.modules['odd_module'] = Odd('odd_module')\n"
        "def transform(df): ...\n",
    )
    before = list(sys.path)

    with import_path(tmp_path):
        load_callable("steps_seven:transform", tmp_path)

    assert sys.path == before
    assert "steps_seven" not in sys.modules
    del sys.modules["odd_module"]


def test_a_test_and_the_next_suite_share_one_copy_of_a_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the test could patch one copy while the suite runs another."""
    write(tmp_path / "whole/__init__.py", "")
    write(tmp_path / "whole/steps.py", "def transform(df): ...\n")
    monkeypatch.syspath_prepend(tmp_path)
    package = importlib.import_module("whole")

    with import_path(tmp_path):
        load_callable("whole.steps:transform", tmp_path)
    assert not hasattr(package, "steps")  # what `from whole import steps` looks at first

    steps = importlib.import_module("whole.steps")
    with import_path(tmp_path):
        assert load_callable("whole.steps:transform", tmp_path) is steps.transform
    assert sys.modules["whole.steps"] is package.steps is steps
    for name in ("whole", "whole.steps"):
        monkeypatch.delitem(sys.modules, name)
