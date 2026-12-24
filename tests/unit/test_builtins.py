import polars as pl
import pytest
from pydantic import ValidationError

from pipefault.assertions.builtins import NotNull, Unique

EMPTY = pl.DataFrame(schema={"a": pl.Int64, "b": pl.String})
NO_BASELINE = pl.DataFrame()


@pytest.mark.parametrize("check", [NotNull, Unique])
def test_name_and_type(check: type[NotNull] | type[Unique]) -> None:
    built = check(columns=["a", "b"])

    assert built.type == {NotNull: "not_null", Unique: "unique"}[check]
    assert built.name == f"{built.type}(a, b)"


@pytest.mark.parametrize("check", [NotNull, Unique])
@pytest.mark.parametrize("columns", [[], ["a", "a"]])
def test_columns_must_be_present_once(
    check: type[NotNull] | type[Unique], columns: list[str]
) -> None:
    with pytest.raises(ValidationError):
        check(columns=columns)


@pytest.mark.parametrize("check", [NotNull, Unique])
def test_passes_on_clean_values(check: type[NotNull] | type[Unique]) -> None:
    frame = pl.DataFrame({"a": [1, 2], "b": ["x", "y"]})

    assert check(columns=["a", "b"]).evaluate(frame, NO_BASELINE).state == "passed"


@pytest.mark.parametrize("check", [NotNull, Unique])
@pytest.mark.parametrize("frame", [EMPTY, pl.DataFrame({"a": [1]})])
def test_missing_column_fails_even_on_zero_rows(
    check: type[NotNull] | type[Unique], frame: pl.DataFrame
) -> None:
    outcome = check(columns=["a", "gone"]).evaluate(frame, NO_BASELINE)

    assert outcome.state == "failed"
    assert "gone" in outcome.message
    assert outcome.details["missing_columns"] == ["gone"]


@pytest.mark.parametrize("check", [NotNull, Unique])
def test_zero_rows_is_skipped(check: type[NotNull] | type[Unique]) -> None:
    assert check(columns=["a"]).evaluate(EMPTY, NO_BASELINE).state == "skipped"


def test_not_null_counts_nulls_in_each_column() -> None:
    frame = pl.DataFrame({"a": [None, None, 1], "b": [None, "x", "y"], "c": [1, 2, 3]})

    outcome = NotNull(columns=["a", "b", "c"]).evaluate(frame, NO_BASELINE)

    assert outcome.state == "failed"
    assert outcome.details == {"null_columns": ["a", "b"], "nulls[a]": 2, "nulls[b]": 1}
    assert "a (2)" in outcome.message
    assert "b (1)" in outcome.message


def test_nan_is_not_a_null() -> None:
    frame = pl.DataFrame({"a": [float("nan"), 1.0]})

    assert NotNull(columns=["a"]).evaluate(frame, NO_BASELINE).state == "passed"


def test_unique_counts_repeated_keys_and_their_rows() -> None:
    frame = pl.DataFrame({"a": [1, 1, 1, 2, 2, 3]})

    outcome = Unique(columns=["a"]).evaluate(frame, NO_BASELINE)

    assert outcome.state == "failed"
    assert outcome.details == {"duplicated_keys": 2, "duplicated_rows": 5}


def test_unique_is_over_the_columns_together() -> None:
    frame = pl.DataFrame({"a": [1, 1], "b": [1, 2]})

    assert Unique(columns=["a", "b"]).evaluate(frame, NO_BASELINE).state == "passed"


def test_unique_ignores_rows_with_a_null_in_any_column() -> None:
    frame = pl.DataFrame({"a": [None, None, 1, 1, 2], "b": [1, 1, None, None, 2]})

    assert Unique(columns=["a", "b"]).evaluate(frame, NO_BASELINE).state == "passed"


def test_unique_is_skipped_when_every_row_has_a_null() -> None:
    frame = pl.DataFrame({"a": [None, 1], "b": [1, None]})

    assert Unique(columns=["a", "b"]).evaluate(frame, NO_BASELINE).state == "skipped"


def test_unique_treats_nan_as_a_value() -> None:
    frame = pl.DataFrame({"a": [float("nan"), float("nan")]})

    assert Unique(columns=["a"]).evaluate(frame, NO_BASELINE).state == "failed"


@pytest.mark.parametrize("check", [NotNull, Unique])
def test_no_data_value_is_reported(check: type[NotNull] | type[Unique]) -> None:
    frame = pl.DataFrame({"a": ["SECRET-7", "SECRET-7", None], "b": ["SECRET-7"] * 3})

    outcome = check(columns=["a", "b"]).evaluate(frame, NO_BASELINE)

    assert outcome.state == "failed"
    assert "SECRET-7" not in f"{outcome.message}{outcome.details}"
