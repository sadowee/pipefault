import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipefault.engines import get_engine
from pipefault.errors import BadReturnError


def test_in_place_edits_do_not_reach_the_original() -> None:
    original = pl.DataFrame({"a": [1, 2, 3]})

    handed_out = get_engine("polars").to_native(original)
    handed_out[0, "a"] = 99
    handed_out.insert_column(0, pl.Series("b", [0, 0, 0]))

    assert_frame_equal(original, pl.DataFrame({"a": [1, 2, 3]}))


def test_accepts_a_dataframe() -> None:
    frame = pl.DataFrame({"a": [1]})
    assert_frame_equal(get_engine("polars").to_polars(frame), frame)


def test_rejects_anything_else() -> None:
    engine = get_engine("polars")
    with pytest.raises(BadReturnError, match=r"LazyFrame.*\.collect\(\)"):
        engine.to_polars(pl.LazyFrame({"a": [1]}))
    with pytest.raises(BadReturnError, match="NoneType"):
        engine.to_polars(None)


def test_polars_has_nothing_to_add_to_a_run() -> None:
    engine = get_engine("polars")

    engine.check_input(pl.DataFrame({"a": [1]}))
    assert engine.problem() is None
    assert engine.versions == {}


def test_polars_has_nothing_to_put_back_and_never_breaks_down() -> None:
    engine = get_engine("polars")

    engine.close()
    assert engine.is_breakdown(ImportError("x")) is False
