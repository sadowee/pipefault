import importlib
import py_compile
import sys
import uuid
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipefault.errors import ConfigError
from pipefault.loading import import_path, load_callable, load_frame

FRAME = pl.DataFrame({"id": [1, 2], "name": ["a", None]})


def test_loads_parquet_and_csv(tmp_path: Path) -> None:
    FRAME.write_parquet(tmp_path / "data.parquet")
    FRAME.write_csv(tmp_path / "data.csv")

    assert_frame_equal(load_frame(tmp_path / "data.parquet", tmp_path), FRAME)
    assert_frame_equal(load_frame(tmp_path / "data.csv", tmp_path), FRAME)


def test_csv_types_come_from_the_whole_file(tmp_path: Path) -> None:
    """A late text value must not crash the load or be read as null."""
    path = tmp_path / "data.csv"
    path.write_text("code\n" + "1\n" * 5000 + "x\n")

    assert load_frame(path, tmp_path)["code"].to_list()[-1] == "x"


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [("a.txt", b"x", "Parquet or CSV"), ("a.parquet", b"not parquet", "cannot read")],
)
def test_unusable_input_is_a_config_error(
    tmp_path: Path, name: str, content: bytes, why: str
) -> None:
    (tmp_path / name).write_bytes(content)

    with pytest.raises(ConfigError, match=why):
        load_frame(tmp_path / name, tmp_path)


def test_missing_input_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_frame(tmp_path / "nope.csv", tmp_path)


def test_a_link_to_itself_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "loop.csv").symlink_to("loop.csv")

    with pytest.raises(ConfigError, match=r"loop\.csv does not exist"):
        load_frame(tmp_path / "loop.csv", tmp_path)


def test_an_impossible_path_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_frame(tmp_path / "a\0b.csv", tmp_path)


@pytest.mark.parametrize("path", ["__file__", "Path(__file__)"])
def test_an_import_error_hides_where_a_linked_module_really_is(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, path: str
) -> None:
    """As when macOS cannot load a compiled module: it lists both paths."""
    real = tmp_path_factory.mktemp("elsewhere") / "proj_linked.py"
    real.write_text(
        "from pathlib import Path\n"
        "tried = f'tried {__file__}, {Path(__file__).resolve()}'\n"
        f"raise ImportError(tried, name='x', path={path})\n"
    )
    (tmp_path / "proj_linked.py").symlink_to(real)

    with import_path(tmp_path), pytest.raises(ConfigError) as caught:
        load_callable("proj_linked:run", tmp_path)

    assert caught.value.message.endswith("tried proj_linked.py, proj_linked.py")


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


@pytest.mark.parametrize(
    ("source", "why"),
    [
        ("x = 1", "no functions were found in it.*def transform"),
        (
            "import os\nfrom shutil import copy\ndef _hidden(df): ...",
            "no functions were found in it",
        ),
        ("def revenue(df): ...\ndef clean(df): ...", "it has: revenue, clean$"),
        ("def f(): ...", "must take a dataframe as its first input"),
        ("def f(*, df): ...", "must take a dataframe as its first input"),
        ("def f(orders, customers): ...", "needs more than one input.*orders, customers"),
        ("def f(df, *, day): ...", "needs more than one input.*df, day"),
    ],
)
def test_a_function_that_cannot_work_is_explained(tmp_path: Path, source: str, why: str) -> None:
    module = f"proj_{uuid.uuid4().hex}"
    (tmp_path / f"{module}.py").write_text(source + "\n")

    with import_path(tmp_path), pytest.raises(ConfigError, match=f"(?s){why}") as caught:
        load_callable(f"{module}:f", tmp_path)

    assert caught.value.path == "pipeline.callable"


@pytest.mark.parametrize(
    "source",
    [
        "def f(df): ...",
        "def f(df, day=None, *args, **more): ...",
        "def f(*frames): ...",
        "import functools\nf = functools.partial(lambda day, df: df, 1)",
        "class C:\n    def __call__(self, df): ...\nf = C()",
        "import functools\ndef inner(df, day): ...\n@functools.wraps(inner)\ndef f(df): ...",
        "class C:\n    def __call__(self, df): ...\n"
        "    @property\n    def __signature__(self): raise RuntimeError\nf = C()",
        "f = dict",  # some built-in callables do not tell their inputs
    ],
)
def test_a_function_that_accepts_one_dataframe_is_loaded(tmp_path: Path, source: str) -> None:
    module = f"proj_{uuid.uuid4().hex}"
    (tmp_path / f"{module}.py").write_text(source + "\n")

    with import_path(tmp_path):
        assert callable(load_callable(f"{module}:f", tmp_path))


def test_a_package_in_src_is_found_for_the_reader(tmp_path: Path) -> None:
    module = f"proj_{uuid.uuid4().hex}"
    (tmp_path / "src" / module).mkdir(parents=True)
    (tmp_path / "src" / module / "clean.py").write_text("def f(df): ...\n")

    with import_path(tmp_path), pytest.raises(ConfigError, match=f"src/{module}/clean.py:f"):
        load_callable(f"{module}.clean:f", tmp_path)


@pytest.mark.parametrize(
    ("missing", "advised"), [("{package}", True), ("not_installed_anywhere", False)]
)
def test_code_that_needs_its_own_package_is_told_to_install_it(
    tmp_path: Path, missing: str, advised: bool
) -> None:
    package = f"proj_{uuid.uuid4().hex}"
    folder = tmp_path / "src" / package
    folder.mkdir(parents=True)
    (folder / "clean.py").write_text(
        f"from {missing.format(package=package)} import util\ndef f(df): ...\n"
    )

    with import_path(tmp_path), pytest.raises(ConfigError) as caught:
        load_callable(f"src.{package}.clean:f", tmp_path)

    assert ("pip install -e ." in str(caught.value)) is advised


@pytest.mark.parametrize("error", ["ImportError", "SyntaxError", "ParseError"])
def test_an_import_error_the_module_wrote_itself_is_not_quoted(tmp_path: Path, error: str) -> None:
    """It can hold data. Python's own, which name the missing module or the line, are shown."""
    (tmp_path / f"proj_own_{error}.py").write_text(
        "class ParseError(SyntaxError):\n    filename = 'orders.xml'\n"  # as lxml's
        f"raise {error}('SECRET-7')\n"
    )

    with import_path(tmp_path), pytest.raises(ConfigError, match=error) as caught:
        load_callable(f"proj_own_{error}:f", tmp_path)

    assert "SECRET-7" not in str(caught.value)
    assert "SECRET-7" in str(caught.value.__cause__)


def test_a_failed_relative_import_is_explained(tmp_path: Path) -> None:
    (tmp_path / "proj_relative.py").write_text("from . import helper\n")

    with import_path(tmp_path), pytest.raises(ConfigError, match="attempted relative import"):
        load_callable("proj_relative:f", tmp_path)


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
        write(tmp_path / project / "steps_aside.py", f"{statement}\ndef which(_=0): return NAME\n")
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
    write(
        tmp_path / "afresh.py", "import os\nMODE = os.environ['MODE']\ndef mode(_=0): return MODE\n"
    )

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

    with pytest.raises(ConfigError, match="'aid_five'"), import_path(tmp_path / "two"):
        load_callable("steps_five:transform", tmp_path / "two")

    for name in ("aid_five", "aid_five.deep"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def test_a_module_that_replaces_itself_is_accepted(tmp_path: Path) -> None:
    write(
        tmp_path / "conf_six/settings_object.py",
        "import sys\nclass Settings: ...\nsys.modules[__name__] = Settings()\n",
    )
    write(tmp_path / "steps_six.py", "import conf_six.settings_object\ndef transform(df): ...\n")

    with import_path(tmp_path):
        load_callable("steps_six:transform", tmp_path)

    assert not {"conf_six", "conf_six.settings_object", "steps_six"} & set(sys.modules)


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


def run_in(project: Path, spec: str) -> object:
    with import_path(project):
        return load_callable(spec, project)()


def test_a_module_the_test_file_imported_is_imported_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test file's copy may be tied to another helper of the same name."""
    write(tmp_path / "tests/aid_six.py", "NAME = 'the wrong helper'\n")
    write(tmp_path / "aid_six.py", "NAME = 'the project'\n")
    write(tmp_path / "steps_eight.py", "from aid_six import NAME\ndef which(_=0): return NAME\n")
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.syspath_prepend(tmp_path / "tests")
    theirs = importlib.import_module("steps_eight")
    assert theirs.which() == "the wrong helper"

    assert run_in(tmp_path, "steps_eight:which") == "the project"

    assert sys.modules["steps_eight"] is theirs
    for name in ("aid_six", "steps_eight"):
        monkeypatch.delitem(sys.modules, name)


@pytest.mark.parametrize("link", [False, True])
def test_nothing_a_project_imported_reaches_the_next_one(tmp_path: Path, link: bool) -> None:
    """Not even from a folder outside the project, or through a link to one."""
    for project in ("one", "two"):
        write(tmp_path / project / "settings_nine.py", f"NAME = {project!r}\n")
        shared = write(
            tmp_path / ("" if link else project) / "common/aid_nine.py",
            "from settings_nine import NAME\n",
        )
        jobs = tmp_path / project / "jobs"
        add = f"import sys\nsys.path[:0] = [{str(shared.parent)!r}, {str(jobs.parent)!r}]\n"
        write(
            jobs / "steps_nine.py",
            f"{'' if link else add}from aid_nine import NAME\ndef which(_=0): return NAME\n",
        )
        if link:
            (jobs / "aid_nine.py").symlink_to(shared)
            write(jobs / "settings_nine.py", f"NAME = {project!r}\n")

    for project in ("one", "two"):
        assert run_in(tmp_path / project / "jobs", "steps_nine:which") == project

    assert not {"aid_nine", "settings_nine", "steps_nine"} & set(sys.modules)


def test_a_project_module_does_not_stand_in_for_a_standard_one(tmp_path: Path) -> None:
    write(tmp_path / "this.py", "def which(_=0): return 'project'\n")
    assert "this" not in sys.modules

    assert run_in(tmp_path, "this:which") == "project"

    assert "this" not in sys.modules


def test_a_project_below_an_installed_folder_is_still_a_project(tmp_path: Path) -> None:
    project = tmp_path / "site-packages/project"
    write(project / "jobs_15/steps.py", "def which(_=0): return 'project'\n")

    assert run_in(project, "jobs_15.steps:which") == "project"

    assert not {"jobs_15", "jobs_15.steps"} & set(sys.modules)


def test_the_hosts_packages_are_left_as_they_were(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "whole/__init__.py", "steps = 'set by the package'\n")
    write(tmp_path / "whole/steps.py", "def which(_=0): return 'project'\n")
    monkeypatch.syspath_prepend(tmp_path)
    package = importlib.import_module("whole")

    assert run_in(tmp_path, "whole.steps:which") == "project"

    assert sys.modules["whole"] is package
    assert package.steps == "set by the package"
    monkeypatch.delitem(sys.modules, "whole")


def test_a_namespace_shared_with_an_installed_package_is_left_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Company code is often split like this. The installed part must stay usable."""
    installed = tmp_path / "site-packages"
    write(installed / "acme_ten/core.py", "")
    monkeypatch.syspath_prepend(installed)
    core = importlib.import_module("acme_ten.core")
    for project in ("one", "two"):
        write(
            tmp_path / project / "acme_ten/jobs.py",
            f"import acme_ten.core\ndef which(_=0): return acme_ten.core and {project!r}\n",
        )
        write(
            tmp_path / project / "steps_ten.py",
            "from acme_ten import jobs\ndef which(_=0): return jobs.which()\n",
        )
        assert run_in(tmp_path / project, "steps_ten:which") == project

    package = sys.modules["acme_ten"]
    assert package.core is core
    assert not hasattr(package, "jobs")
    for name in ("acme_ten", "acme_ten.core"):
        monkeypatch.delitem(sys.modules, name)


def test_the_hosts_part_of_a_shared_namespace_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "site-packages/acme_16/core.py", "")
    write(tmp_path / "host/acme_16/jobs.py", "")
    for folder in ("site-packages", "host"):
        monkeypatch.syspath_prepend(tmp_path / folder)
    jobs = importlib.import_module("acme_16.jobs")

    with import_path(tmp_path / "project"):
        assert "acme_16.jobs" not in sys.modules
        assert not hasattr(sys.modules["acme_16"], "jobs")

    assert sys.modules["acme_16.jobs"] is sys.modules["acme_16"].jobs is jobs
    for name in ("acme_16", "acme_16.jobs"):
        monkeypatch.delitem(sys.modules, name)


def test_polars_is_never_loaded_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It can sit outside site-packages, for example after ``pip install --target``."""
    monkeypatch.setattr(pl, "__file__", str(tmp_path / "vendored/polars/__init__.py"))
    monkeypatch.setattr(pl, "__path__", [str(tmp_path / "vendored/polars")])

    with import_path(tmp_path / "vendored"):
        assert sys.modules["polars"] is pl


@pytest.mark.parametrize("name", ["pyspark", "py4j"])
def test_spark_is_never_loaded_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """It can sit outside site-packages, for example with ``SPARK_HOME/python`` on the path."""
    module = ModuleType(name)
    module.__file__ = str(tmp_path / "spark/python" / name / "__init__.py")
    monkeypatch.setitem(sys.modules, name, module)

    with import_path(tmp_path / "project"):
        assert sys.modules.get(name) is module

    assert sys.modules[name] is module


def test_a_folder_of_tests_comes_last(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """pytest puts it first, so a test helper would beat the code the project shares."""
    write(tmp_path / "shared/aid_17.py", "NAME = 'shared'\n")
    write(tmp_path / "project/tests/aid_17.py", "NAME = 'test helper'\n")
    write(tmp_path / "project/tests/test_steps.py", "")
    write(
        tmp_path / "project/steps_17.py", "from aid_17 import NAME\ndef which(_=0): return NAME\n"
    )
    monkeypatch.syspath_prepend(tmp_path / "shared")
    monkeypatch.syspath_prepend(tmp_path / "project/tests")

    assert run_in(tmp_path / "project", "steps_17:which") == "shared"


def test_a_folder_hidden_by_another_projects_module_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "one/aid_eleven.py", "rules = None\n")
    write(tmp_path / "two/aid_eleven/rules.py", "")
    write(tmp_path / "two/steps_eleven.py", "from aid_eleven import rules\ndef f(_=0): ...\n")
    monkeypatch.syspath_prepend(tmp_path / "one")

    with pytest.raises(ConfigError, match="'aid_eleven'"):
        run_in(tmp_path / "two", "steps_eleven:f")


def test_an_installed_package_may_share_its_name_with_a_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder of jobs named after the tool they use. A new process finds the package too."""
    installed = tmp_path / "site-packages"
    write(installed / "tool_twelve/__init__.py", "")
    write(installed / "tool_twelve/models.py", "NAME = 'installed'\n")
    write(tmp_path / "project/tool_twelve/models.py", "")
    write(
        tmp_path / "project/steps_twelve.py",
        "from tool_twelve.models import NAME\ndef which(_=0): return NAME\n",
    )
    monkeypatch.syspath_prepend(installed)

    assert run_in(tmp_path / "project", "steps_twelve:which") == "installed"

    for name in ("tool_twelve", "tool_twelve.models"):
        monkeypatch.delitem(sys.modules, name)


def test_a_module_without_source_is_the_projects_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write(tmp_path / "steps_13.py", "def which(_=0): return 'project'\n")
    py_compile.compile(str(source), cfile=str(tmp_path / "steps_13.pyc"))
    source.unlink()
    write(tmp_path / "site-packages/steps_13.py", "def which(_=0): return 'another'\n")
    monkeypatch.syspath_prepend(tmp_path / "site-packages")
    monkeypatch.setitem(sys.modules, "steps_13", importlib.import_module("steps_13"))

    assert run_in(tmp_path, "steps_13:which") == "project"


def test_code_that_stops_its_own_import_is_a_config_error(tmp_path: Path) -> None:
    """pytest's skip and Polars panics are not Exceptions."""
    write(tmp_path / "steps_14.py", "class Stop(BaseException): ...\nraise Stop\n")

    with pytest.raises(ConfigError, match="raised Stop"):
        run_in(tmp_path, "steps_14:f")
