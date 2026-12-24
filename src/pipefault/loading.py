"""Reading the user's data and importing the user's code."""

from __future__ import annotations

import hashlib
import importlib
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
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


@contextmanager
def import_path(directory: Path) -> Iterator[None]:
    """Let the user's code be imported, and import its own modules, from ``directory``."""
    entry = str(directory)
    sys.path.insert(0, entry)
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path.remove(entry)


def load_callable(spec: str) -> Callable[..., Any]:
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
    function = getattr(module, function_name, None)
    if function is None:
        raise ConfigError(f"'{module_name}' has no function named '{function_name}'", _CALLABLE)
    if not callable(function):
        raise ConfigError(f"'{spec}' is not callable", _CALLABLE)
    return function  # type: ignore[no-any-return]
