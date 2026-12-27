"""Reading the user's data and importing the user's code."""

from __future__ import annotations

import ast
import hashlib
import importlib
import inspect
import os
import sys
import sysconfig
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache
from importlib.machinery import PathFinder
from pathlib import Path
from types import ModuleType
from typing import Any

import polars as pl

from pipefault.errors import ConfigError

_CALLABLE = "pipeline.callable"
_INPUT = "pipeline.input"
_HOW_TO_WRITE_ONE = (
    "Put the steps between reading and saving your data into one that takes a dataframe and "
    "returns one, such as def transform(df)"
)


def shown_path(path: Path, base_dir: Path) -> str:
    """A path without anything above the project, which could reveal a username."""
    try:
        # Before Python 3.13, Path.resolve() raises for a link that leads to itself.
        return Path(os.path.realpath(path)).relative_to(base_dir).as_posix()
    except ValueError:  # outside the project, or no possible path
        return path.name


def load_frame(path: Path, base_dir: Path, setting: str = _INPUT) -> pl.DataFrame:
    """Read a dataset. ``setting`` is the one to blame if it cannot be read."""
    shown = shown_path(path, base_dir)
    if not path.is_file():
        raise ConfigError(f"{shown} does not exist", setting)
    try:
        match path.suffix.lower():
            case ".parquet":
                return pl.read_parquet(path)
            case ".csv":
                # Read every row before choosing types, so a late value cannot change the outcome.
                return pl.read_csv(path, try_parse_dates=True, infer_schema_length=None)
    except (pl.exceptions.PolarsError, OSError) as error:
        raise ConfigError(f"cannot read {shown} ({type(error).__name__})", setting) from error
    raise ConfigError(f"{shown} must be a Parquet or CSV file", setting)


def file_sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


# pipefault shares these with the user's code. The compiled ones cannot be loaded twice, and
# two copies of pyspark or py4j would share one Java process.
_ALWAYS_KEPT = {
    "__main__",
    "pipefault",
    "numpy",
    "polars",
    "pandas",
    "pyarrow",
    "pydantic",
    "pydantic_core",
    "pyspark",
    "py4j",
}
# Windows keeps the compiled part of the standard library in DLLs.
_STANDARD_LIBRARY = tuple(
    path.resolve() for path in (Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix, "DLLs"))
)


@contextmanager
def import_path(directory: Path) -> Iterator[None]:
    """Let the user's code be imported, and import its own modules, from ``directory``.

    The aim is to run the code that a new process would run. Python caches modules by name, so
    a module imported earlier can hide one of this project, or be tied to a module that does.
    Only installed packages are therefore kept. Everything else is set aside during the run and
    imported afresh, and what the run imported is taken out after it.

    Known differences from a new process: folders that the caller added to ``sys.path`` stay, but
    those with tests in them come last; modules without a file, such as a test's stub, stay; an
    installed package keeps any project module it imported earlier; and a project module named
    after one of the standard library, such as ``statistics.py``, is ignored if Python had
    already imported the standard one.

    Raises ``ConfigError`` afterwards if Python still used another project's file.
    """
    entry, directory = str(directory), directory.resolve()
    path = sys.path[:]
    importlib.invalidate_caches()
    aside = _take_out_uninstalled(directory)
    sys.path[:] = [entry, *sorted(path, key=_holds_tests)]
    try:
        yield
        _refuse_foreign_modules(directory)
    finally:
        sys.path[:] = path
        _take_out_uninstalled(directory)
        for name, module in aside.items():
            sys.modules[name] = module
            parent, _, child = name.rpartition(".")
            if parent in sys.modules and parent not in aside:
                setattr(sys.modules[parent], child, module)


def _holds_tests(folder: str) -> bool:
    return any(any(Path(folder).glob(name)) for name in ("conftest.py", "test_*.py", "*_test.py"))


def _take_out_uninstalled(directory: Path) -> dict[str, ModuleType]:
    """Remove the modules that a new process would import again for this project."""
    offered = {
        top
        for top in {name.partition(".")[0] for name in sys.modules}
        if top not in sys.stdlib_module_names and _own_file(top, directory)
    }
    taken = {
        name: module
        for name, module in list(sys.modules.items())
        if (top := name.partition(".")[0]) not in _ALWAYS_KEPT
        and (top in offered or not _is_installed(name, module, directory))
    }
    for name in taken:
        del sys.modules[name]
    for name, module in taken.items():
        # A parent that stays would still offer the module by attribute.
        parent, _, child = name.rpartition(".")
        if parent in sys.modules and _attribute(sys.modules[parent], child) is module:
            delattr(sys.modules[parent], child)
    return taken


def _is_installed(name: str, module: ModuleType, directory: Path) -> bool:
    """From the standard library or a site-packages folder, so the same for every project."""
    places = _places(module)
    if not places:  # built in, or an object that code put in place of a module
        return _own_file(name, directory) is None
    return any(_holds_installed(place.parent, directory) for place in places)


@cache  # hundreds of modules share a few folders
def _holds_installed(folder: Path, directory: Path) -> bool:
    folder = folder.resolve()
    if any(folder.is_relative_to(library) for library in _STANDARD_LIBRARY):
        return True
    parts = (folder.relative_to(directory) if folder.is_relative_to(directory) else folder).parts
    return "site-packages" in parts or "dist-packages" in parts


def _refuse_foreign_modules(directory: Path) -> None:
    """A package anywhere on the path beats a folder of this project without __init__.py."""
    for name, module in list(sys.modules.items()):
        file = _attribute(module, "__file__")
        if (
            isinstance(file, str)
            and name.partition(".")[0] not in _ALWAYS_KEPT
            and not _is_installed(name, module, directory)
            and not _real(file).is_relative_to(directory)
            and (_own_file(name, directory) or _has_code(directory.joinpath(*name.split("."))))
        ):
            raise ConfigError(
                f"Python imported a module named '{name}' from outside this project instead of "
                "the project's own; rename it, or add an __init__.py to its folder",
                _CALLABLE,
            )


def _own_file(module_name: str, directory: Path) -> Path | None:
    """The file this project has for a module, by Python's own rules."""
    folder = directory.joinpath(*module_name.split(".")[:-1])
    spec = PathFinder.find_spec(module_name, [str(folder)])
    return _real(spec.origin) if spec and spec.origin else None


def _has_code(folder: Path) -> bool:
    return any(folder.glob("*.py"))


def _places(module: ModuleType) -> list[Path]:
    # A folder without __init__.py has no file, only the paths it covers.
    try:
        found = [_attribute(module, "__file__"), *(_attribute(module, "__path__") or ())]
    except Exception:  # not a list of paths, so not from a folder
        return []
    return [Path(place) for place in found if isinstance(place, str)]


def _real(file: str) -> Path:
    """Resolve the folder but not the file, so a link belongs to the project that has it."""
    path = Path(file)
    return path.parent.resolve() / path.name


def _attribute(module: ModuleType, name: str) -> Any:
    """Anything can sit in ``sys.modules``, and some of it raises when asked for a file."""
    try:
        return getattr(module, name, None)
    except Exception:
        return None


def find_function(file: Path, base_dir: Path) -> str:
    """The only function of ``file`` that can take a dataframe. This does not run the file."""
    shown = shown_path(file, base_dir)
    if not file.is_file():
        raise ConfigError(f"{shown} does not exist", _CALLABLE)
    try:
        code = ast.parse(file.read_bytes())
    except (OSError, SyntaxError, ValueError) as error:
        line = f" in line {error.lineno}" if isinstance(error, SyntaxError) and error.lineno else ""
        raise ConfigError(
            f"cannot read {shown} ({type(error).__name__}{line})", _CALLABLE
        ) from error
    found = [item for item in code.body if isinstance(item, ast.FunctionDef)]
    # A main() runs the whole script, which can write files and ignore the input.
    names = {f.name: None for f in found if f.name[0] != "_" and f.name != "main" and _needs_one(f)}
    if not names:
        raise ConfigError(
            f"{shown} has no function that takes one dataframe. {_HOW_TO_WRITE_ONE}", _CALLABLE
        )
    if len(names) > 1:
        choices = " or ".join(f"{shown}:{name}" for name in names)
        raise ConfigError(f"{shown} has more than one function, so name one: {choices}", _CALLABLE)
    return next(iter(names))


def _needs_one(function: ast.FunctionDef) -> bool:
    """Whether it needs exactly one input. One that needs none may not use what it gets."""
    inputs = function.args
    needed = len(inputs.posonlyargs) + len(inputs.args) - len(inputs.defaults)
    return needed == 1 and None not in inputs.kw_defaults  # None: named, without a default


def load_callable(spec: str, base_dir: Path) -> Callable[..., Any]:
    """Import ``package.module:function``. This executes the user's module."""
    module_name, _, function_name = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
    except (ImportError, SyntaxError) as error:
        # Python's own messages name a module or a file, never data. Others can say anything.
        source = error.filename if isinstance(error, SyntaxError) else error.name
        pythons_own = type(error).__module__ == "builtins" and source
        relative = str(error).startswith("attempted relative import")  # Python leaves out the name
        reason = f": {error}" if pythons_own or relative else ""
        if isinstance(error, ImportError) and error.path:  # Python quotes the module's full path
            shown = shown_path(Path(error.path), base_dir)
            # The real path goes first, as it can contain the other: /private/tmp and /tmp.
            for full in (os.path.realpath(error.path), str(error.path)):
                reason = reason.replace(full, shown)
        missing = error.name if isinstance(error, ModuleNotFoundError) else None
        src = base_dir / "src"
        if missing and ((src / missing).is_dir() or (src / f"{missing}.py").is_file()):
            install = "install your project with pip install -e ."
            if module_name.partition(".")[0] == missing and _own_file(module_name, src):
                file = f"src/{module_name.replace('.', '/')}.py"
                reason += f"; write {file}:{function_name} instead. If that fails too, {install}"
            else:
                reason += f"; it is in the src folder, so {install}"
        raise ConfigError(
            f"importing '{module_name}' raised {type(error).__name__}{reason}", _CALLABLE
        ) from error
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # sys.exit(), pytest.skip() and panics are not Exceptions
        raise ConfigError(
            f"importing '{module_name}' raised {type(error).__name__}", _CALLABLE
        ) from error
    own = _own_file(module_name, base_dir)
    if own and own != _real(_attribute(module, "__file__") or ""):
        raise ConfigError(
            f"Python already imported another module named '{module_name}'; rename one of them",
            _CALLABLE,
        )
    function = getattr(module, function_name, None)
    if function is None:
        raise ConfigError(
            f"'{module_name}' has no function named '{function_name}'; {_functions(module)}",
            _CALLABLE,
        )
    if not callable(function):
        raise ConfigError(f"'{spec}' is not callable", _CALLABLE)
    _check_inputs(function, function_name)
    return function  # type: ignore[no-any-return]


def _functions(module: ModuleType) -> str:
    own = [
        name
        for name, value in vars(module).items()
        if inspect.isfunction(value)
        and value.__module__ == module.__name__
        and not name.startswith("_")
    ]
    if own:
        return f"it has: {', '.join(own)}"
    return f"no functions were found in it. {_HOW_TO_WRITE_ONE}"


def _check_inputs(function: Callable[..., Any], name: str) -> None:
    try:
        # A decorated function is called through its wrapper, which can need fewer inputs.
        signature = inspect.signature(function, follow_wrapped=False)
    except Exception:  # some built-in callables do not tell, and an object can raise anything
        return
    try:
        signature.bind(object())
    except TypeError:
        needed = [
            p.name
            for p in signature.parameters.values()
            if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
        if len(needed) > 1:
            problem = (
                f"'{name}' needs more than one input ({', '.join(needed)}), but pipefault gives it "
                "one dataframe. Name a function that takes only that and gets the rest itself"
            )
        else:
            problem = (
                f"'{name}' must take a dataframe as its first input and return one; read and save "
                "your data outside of it"
            )
        raise ConfigError(problem, _CALLABLE) from None
