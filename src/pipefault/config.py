"""The YAML configuration: its shape, and errors that say exactly where a mistake is."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from pipefault.assertions.baseline import MatchesBaseline
from pipefault.assertions.builtins import (
    AllowedValues,
    ColumnExists,
    NotNull,
    NumericRange,
    RowCount,
    SchemaMatches,
    Unique,
)
from pipefault.detectors.jensen_shannon import JensenShannon
from pipefault.detectors.ks import KS
from pipefault.detectors.psi import PSI
from pipefault.detectors.robust_zscore import RobustZScore
from pipefault.errors import ConfigError
from pipefault.loading import shown_path
from pipefault.scenarios.batch import EmptyBatch, TruncatedBatch
from pipefault.scenarios.distribution import CategoryShift, NumericShift
from pipefault.scenarios.duplicates import DuplicateRows
from pipefault.scenarios.events import LateEvents, ShuffleRows
from pipefault.scenarios.null_spike import NullSpike
from pipefault.scenarios.outliers import Outliers
from pipefault.scenarios.schema import AddColumn, CastColumn, DropColumn, RenameColumn

# These unions are the registries: a new scenario, assertion or detector is added here.
AnyScenario = Annotated[
    DuplicateRows
    | NullSpike
    | DropColumn
    | AddColumn
    | RenameColumn
    | CastColumn
    | LateEvents
    | ShuffleRows
    | NumericShift
    | CategoryShift
    | Outliers
    | EmptyBatch
    | TruncatedBatch,
    Field(discriminator="type"),
]
AnyAssertion = Annotated[
    NotNull
    | Unique
    | MatchesBaseline
    | RowCount
    | ColumnExists
    | AllowedValues
    | NumericRange
    | SchemaMatches,
    Field(discriminator="type"),
]

AnyDriftCheck = Annotated[
    KS | PSI | JensenShannon | RobustZScore,
    Field(discriminator="type"),
]


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


EngineName = Literal["polars", "pandas", "spark", "duckdb"]
DialectName = Literal["duckdb", "snowflake"]


def is_query(spec: str) -> bool:
    return spec.lower().endswith(".sql")


def _module_and_function(spec: str) -> str:
    """Turn a file, as in ``pipelines/orders.py:transform``, into the module that it is."""
    if is_query(spec):
        return spec.replace("\\", "/").removeprefix("./")
    file, _, function = spec.replace("\\", "/").removeprefix("./").rpartition(":")
    name = f"{file.removesuffix('.py').replace('/', '.')}:{function}"
    if not re.fullmatch(r"\w+(\.\w+)*:\w+", name):
        raise ValueError(
            "write it as file:function, for example pipelines/orders.py:transform; the file's "
            "path starts at the config's folder, and its names have only letters, digits and _"
        )
    return name


class PipelineConfig(_Section):
    callable: Annotated[str, AfterValidator(_module_and_function)]
    engine: EngineName = "polars"
    input: Path
    tables: dict[str, Path] = {}
    """The other tables that a query reads. They get no faults."""
    dialect: DialectName = "duckdb"
    """Whose SQL the query is in. DuckDB always runs it."""

    @model_validator(mode="after")
    def _only_queries_run_in_duckdb(self) -> Self:
        if is_query(self.callable):
            if self.engine != "duckdb":
                raise ValueError("a .sql file needs engine: duckdb")
        elif self.engine == "duckdb" or self.tables or "dialect" in self.model_fields_set:
            what = "tables" if self.tables else "dialect"
            what = "engine: duckdb" if self.engine == "duckdb" else what
            raise ValueError(f"{what} is only for a .sql file, not for a function")
        return self


class RunConfig(_Section):
    seed: int = Field(default=42, ge=0, strict=True)
    output_dir: Path = Path(".pipefault/runs")


def _at_least_one(scenarios: tuple[AnyScenario, ...]) -> tuple[AnyScenario, ...]:
    # Not min_length: Pydantic counts valid entries, so one bad scenario would be two errors.
    if not scenarios:
        raise ValueError("needs at least one scenario")
    return scenarios


def _at_least_one_check(checks: tuple[AnyDriftCheck, ...]) -> tuple[AnyDriftCheck, ...]:
    if not checks:
        raise ValueError("needs at least one drift check")
    names = Counter(f"{check.type}({column})" for check in checks for column in check.columns)
    repeated = [name for name, count in names.items() if count > 1]
    if repeated:  # reports would show two results under one name
        raise ValueError(f"{', '.join(repeated)} is checked more than once")
    return checks


class DriftConfig(_Section):
    reference: Path
    """Data from a period the user trusts, in the same shape as the input."""
    checks: Annotated[tuple[AnyDriftCheck, ...], AfterValidator(_at_least_one_check)]


class Config(_Section):
    version: Literal[1]
    pipeline: PipelineConfig
    run: RunConfig = RunConfig()
    scenarios: Annotated[tuple[AnyScenario, ...], AfterValidator(_at_least_one)]
    assertions: tuple[AnyAssertion, ...] = ()
    drift: DriftConfig | None = None


HOW_TO_START = "pipefault run pipelines/orders.py data/orders.csv"


@dataclass(frozen=True)
class LoadedConfig:
    config: Config
    base_dir: Path
    """The config file's directory. Relative paths and imports start here."""


def load_config(path: Path) -> LoadedConfig:
    # Without a config there is no project folder, so the working directory stands in for it.
    shown = shown_path(path, Path.cwd())
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        hint = f". To create it, name your function's file and test data, as in {HOW_TO_START}"
        hint = hint if path.name == "pipefault.yaml" else ""
        raise ConfigError(f"{shown} does not exist{hint}") from None  # this says everything
    except OSError as error:  # its full text repeats the path
        raise ConfigError(f"cannot read {shown}: {error.strerror}") from None
    except ValueError as error:
        raise ConfigError(f"cannot read {shown}: {error}", multiline=True) from None
    return LoadedConfig(parse_config(text, shown), path.resolve().parent)


def parse_config(text: str, shown: str) -> Config:
    """Read a config's text. ``shown`` is what errors call the file."""
    try:
        data = yaml.load(text, Loader=_StrictLoader)  # noqa: S506
    except (ValueError, RecursionError, yaml.YAMLError) as error:
        if isinstance(error, yaml.MarkedYAMLError):
            for mark in (error.context_mark, error.problem_mark):
                if mark:  # keep the line number, but do not quote the line, which can hold a path
                    mark.buffer = None
        raise ConfigError(f"cannot read {shown}: {error}", multiline=True) from None
    if not isinstance(data, dict):
        raise ConfigError(f"{shown} must contain settings such as 'version' and 'pipeline'")
    try:
        config = Config.model_validate(data)
    except ValidationError as error:
        raise _as_config_error(error) from None  # it already says everything
    check_references(config)
    return config


def check_references(config: Config) -> None:
    """Check what no single entry can check alone."""
    ids: set[str] = set()
    for i, scenario in enumerate(config.scenarios):
        if scenario.id in ids:
            raise ConfigError(
                f"'{scenario.id}' is already used; give this scenario its own id",
                f"scenarios[{i}].id",
            )
        ids.add(scenario.id)

    for i, assertion in enumerate(config.assertions):
        for setting in ("scenarios", "exclude_scenarios"):
            for name in getattr(assertion, setting) or ():
                if name not in ids:
                    raise ConfigError(
                        f"there is no scenario with id '{name}'", f"assertions[{i}].{setting}"
                    )
        # An expected rejection leaves no output, so naming only such scenarios checks nothing.
        if not any(
            assertion.applies_to(scenario)
            and (scenario.expect == "contract" or assertion.scenarios is None)
            for scenario in config.scenarios
        ):
            raise ConfigError(
                "this check does not apply to any scenario with output to check; set 'scenarios'",
                f"assertions[{i}]",
            )

    for i, scenario in enumerate(config.scenarios):
        if scenario.expect == "contract" and not any(
            assertion.applies_to(scenario) for assertion in config.assertions
        ):
            raise ConfigError(
                "no assertion applies to this scenario, so it would check nothing",
                f"scenarios[{i}]",
            )


def _as_config_error(error: ValidationError) -> ConfigError:
    problems = [(_path(e["loc"]), e["msg"].removeprefix("Value error, ")) for e in error.errors()]
    if len(problems) == 1:
        path, message = problems[0]
        return ConfigError(message, path)
    return ConfigError(
        "\n".join(" ".join(f"{path}: {message}".splitlines()) for path, message in problems),
        multiline=True,
    )


def _path(loc: Sequence[int | str]) -> str:
    """Turn ``("scenarios", 1, "null_spike", "fraction")`` into ``scenarios[1].fraction``."""
    parts = list(loc)
    entry = 3 if parts[:2] == ["drift", "checks"] else 2
    if len(parts) > entry and parts[0] in ("scenarios", "assertions", "drift"):
        del parts[entry]  # Pydantic adds the entry's type, which is not in the user's file.
    path = ""
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else f".{part}" if path else part
    return path


class _StrictLoader(yaml.SafeLoader):
    """Safe YAML that refuses repeated keys instead of silently keeping the last."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[str] = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise yaml.constructor.ConstructorError(
                        None, None, f"'{key.value}' appears twice", key.start_mark
                    )
                seen.add(key.value)
        return super().construct_mapping(node, deep)


_StrictLoader.add_implicit_resolver(  # PyYAML follows YAML 1.1, in which 1e-9 is text
    "tag:yaml.org,2002:float",
    re.compile(r"[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)[eE][-+]?[0-9]+$"),
    list("-+.0123456789"),
)
