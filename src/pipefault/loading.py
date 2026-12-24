"""Reading the user's data and importing the user's code."""

from __future__ import annotations

import hashlib
import importlib
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import polars as pl

from pipefault.errors import ConfigError

_CALLABLE = "pipeline.callable"
_INPUT = "pipeline.input"


def load_frame(path: Path) -> pl.DataFrame:
    if not path.is_file():
        raise ConfigError(f"{path} does not exist", _INPUT)
    try:
        match path.suffix.lower():
            case ".parquet":
                return pl.read_parquet(path)
            case ".csv":
                # Read every row before choosing types, so a late value cannot change the outcome.
                return pl.read_csv(path, try_parse_dates=True, infer_schema_length=None)
    except (pl.exceptions.PolarsError, OSError) as error:
        raise ConfigError(f"cannot read {path} ({type(error).__name__})", _INPUT) from error
    raise ConfigError(f"{path.name} must be a Parquet or CSV file", _INPUT)


def file_sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


# Setting these aside would break the running program, so they win over a project's own module.
_ALWAYS_KEPT = sys.stdlib_module_names | {"__main__", "pipefault"}


@contextmanager
def import_path(directory: Path) -> Iterator[None]:
    """Let the user's code be imported, and import its own modules, from ``directory``.

    The aim is to run the code that a new process would run. Python caches modules by name, so
    modules imported earlier from another place, under a name this project uses, are set aside
    during the run. The project's own modules are taken out after it.

    Raises ``ConfigError`` afterwards if Python still used another project's file.
    """
    entry, directory = str(directory), directory.resolve()
    path = sys.path[:]
    aside = _take_out(_clashing(directory))
    before = set(sys.modules)
    sys.path.insert(0, entry)
    importlib.invalidate_caches()
    try:
        yield
        _refuse_foreign_modules(directory)
    finally:
        sys.path[:] = path
        new = [(name, module) for name, module in sys.modules.items() if name not in before]
        own = _take_out([name for name, module in new if _belongs_to(module, directory)])
        for name, module in own.items():
            # A parent imported before the run would still offer the old module by attribute.
            parent, _, child = name.rpartition(".")
            if parent in sys.modules and _attribute(sys.modules[parent], child) is module:
                delattr(sys.modules[parent], child)
        sys.modules.update(aside)


def _take_out(names: list[str]) -> dict[str, ModuleType]:
    return {name: sys.modules.pop(name) for name in names}


def _clashing(directory: Path) -> list[str]:
    """Imported modules that hide a file of this project, with the rest of their package."""
    tops = {name.partition(".")[0] for name, _ in _foreign_modules(directory)}
    return [name for name in sys.modules if name.partition(".")[0] in tops]


def _refuse_foreign_modules(directory: Path) -> None:
    # A module without a file may be the project's own, replaced by an object.
    for name, file in _foreign_modules(directory):
        if file:
            raise ConfigError(
                f"Python imported a module named '{name}' from outside this project instead of "
                "the project's own; rename it, or add an __init__.py to its folder",
                _CALLABLE,
            )


def _foreign_modules(directory: Path) -> Iterator[tuple[str, str | None]]:
    """Modules from elsewhere whose name fits a file of this project, and their own file."""
    for name, module in list(sys.modules.items()):
        own = _own_file(name, directory)
        if not own or name.partition(".")[0] in _ALWAYS_KEPT or _belongs_to(module, directory):
            continue
        file = _attribute(module, "__file__")
        if not file or Path(file).resolve() != own.resolve():
            yield name, file


def _own_file(module_name: str, directory: Path) -> Path | None:
    path = directory.joinpath(*module_name.split("."))
    candidates = (path / "__init__.py", path.parent / f"{path.name}.py")
    return next((file for file in candidates if file.is_file()), None)


def _belongs_to(module: ModuleType, directory: Path) -> bool:
    # A folder without __init__.py has no file, only the paths it covers.
    try:
        places = [_attribute(module, "__file__"), *(_attribute(module, "__path__") or ())]
    except Exception:  # not a list of paths, so not from a folder
        return False
    return any(
        isinstance(place, str)
        and Path(place).resolve().is_relative_to(directory)
        and "site-packages" not in Path(place).parts
        for place in places
    )


def _attribute(module: ModuleType, name: str) -> Any:
    """Anything can sit in ``sys.modules``, and some of it raises when asked for a file."""
    try:
        return getattr(module, name, None)
    except Exception:
        return None


def load_callable(spec: str, base_dir: Path) -> Callable[..., Any]:
    """Import ``package.module:function``. This executes the user's module."""
    module_name, _, function_name = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
    except (ImportError, SyntaxError) as error:  # these name code, never data
        raise ConfigError(
            f"importing '{module_name}' raised {type(error).__name__}: {error}", _CALLABLE
        ) from error
    except (Exception, SystemExit) as error:
        raise ConfigError(
            f"importing '{module_name}' raised {type(error).__name__}", _CALLABLE
        ) from error
    own = _own_file(module_name, base_dir)
    if own and own.resolve() != Path(module.__file__ or "").resolve():
        raise ConfigError(
            f"Python already imported another module named '{module_name}'; rename one of them",
            _CALLABLE,
        )
    function = getattr(module, function_name, None)
    if function is None:
        raise ConfigError(f"'{module_name}' has no function named '{function_name}'", _CALLABLE)
    if not callable(function):
        raise ConfigError(f"'{spec}' is not callable", _CALLABLE)
    return function  # type: ignore[no-any-return]
