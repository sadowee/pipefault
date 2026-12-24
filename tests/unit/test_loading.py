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
        double = load_callable("proj_ok:double")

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
        load_callable(spec)

    assert caught.value.path == "pipeline.callable"
