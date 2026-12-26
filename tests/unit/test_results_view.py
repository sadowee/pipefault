"""Moving through a report with the arrow keys."""

import os
import re
import sys
from collections.abc import Iterator
from io import StringIO
from typing import Any

import pytest
import typer
from rich.console import Console
from tests.unit.test_reporting import check, failed_report, invalid_report, report, scenario

from pipefault import results_view
from pipefault.assertions.base import WrongRows
from pipefault.models import (
    DriftCheckResult,
    DriftReport,
    PipelineFailure,
    Status,
    SuiteReport,
    SuiteStatus,
)
from pipefault.reporting import render_console, render_json, render_markdown
from pipefault.results_view import show_results

ROWS = WrongRows(
    ["customer_id", "column", "clean", "with fault"],
    [[("c1", "revenue", 562.75, 694.16)], [(None, "revenue", None, 0.1 + 0.2)]],
    total=18,
    essential=4,
)
PLACE = ("duplicate_rows", 1)


def frames(
    result: SuiteReport,
    *actions: str,
    rows: dict[Any, WrongRows] | None = None,
    width: int = 80,
    height: int = 30,
) -> list[list[str]]:
    """What the screen showed at the start and after each action, without styles."""
    file = StringIO()
    console = Console(
        file=file,
        force_terminal=True,
        color_system=None,
        legacy_windows=False,
        width=width,
        height=height,
    )
    show_results(result, rows or {}, console, iter([*actions, "quit"]), marks=True)
    text = file.getvalue()
    assert text.startswith("\x1b[?1049h")
    assert text.endswith("\x1b[?1049l\x1b[?25h")
    drawn = text.split("\x1b[H")[2:]  # one for entering the screen, then one for each drawing
    clean = [re.sub(r"\x1b\[[?\d;]*[a-zA-Z]", "", frame).splitlines() for frame in drawn]
    for frame in clean:
        assert len(frame) <= height
        assert all(len(line) <= width for line in frame)
    return clean


def last(result: SuiteReport, *actions: str, **options: Any) -> str:
    return "\n".join(line.rstrip() for line in frames(result, *actions, **options)[-1])


def selected(text: str) -> str:
    [line] = [line for line in text.splitlines() if line.startswith("│ > ")]
    return line.split()[4]


def test_it_starts_on_the_first_problem_with_everything_closed() -> None:
    text = last(failed_report())
    assert text.splitlines()[0] == " FAILED  2 of 4 scenarios failed, 1 check skipped"
    assert selected(text) == "duplicate_rows"
    assert "matches_baseline" not in text
    assert "enter open or close" in text


def test_it_starts_at_the_top_if_everything_passed() -> None:
    assert selected(last(report())) == "clean"


@pytest.mark.parametrize(
    ("actions", "name"),
    [
        (["down"], "nulls"),
        (["down", "up"], "duplicate_rows"),
        (["up"], "clean"),
        (["up"] * 5, "clean"),
        (["down"] * 9, "shuffle"),
        ([""], "duplicate_rows"),
    ],
)
def test_arrows_move_and_stop_at_both_ends(actions: list[str], name: str) -> None:
    assert selected(last(failed_report(), *actions)) == name


def test_opening_a_row_shows_the_wrong_rows() -> None:
    text = last(failed_report(), "open", rows={PLACE: ROWS})
    assert "✗ failed   matches_baseline(customer_id): 12 rows differ in column total" in text
    assert re.search(r"customer_id +column +clean +with fault", text)
    assert re.search(r"c1 +revenue +562\.75 +694\.16", text)
    assert re.search(r"null +revenue +null +0\.3 ", text)
    assert "and 16 more rows" in text
    assert "✓ passed   unique(customer_id): 3 duplicate keys" in text


def test_changed_rows_of_a_pass_come_between_the_note_and_the_checks() -> None:
    changed = scenario(reason="1 check: 1 passed; the output differs")
    text = last(report(scenarios=[changed]), "down", "open", rows={(changed.id, None): ROWS})

    parts = [
        "the output differs",
        "with fault",
        "562.75",
        "and 16 more rows",
        "unique(customer_id)",
    ]
    places = [text.find(part) for part in parts]
    assert -1 not in places
    assert places == sorted(places)


def test_only_one_row_is_open_and_the_same_key_closes_it() -> None:
    opened = last(failed_report(), "open", "down", "down", "open", rows={PLACE: ROWS})
    assert "KeyError at orders.py:12" in opened
    assert "562.75" not in opened
    assert "562.75" not in last(failed_report(), "open", "open", rows={PLACE: ROWS})


def test_an_open_row_with_nothing_to_add_says_so() -> None:
    alone = report(scenarios=[scenario(assertions=[], reason="")])
    assert "Nothing more to show." in last(alone, "down", "open")


def test_an_invalid_baseline_opens_on_the_clean_input() -> None:
    text = last(invalid_report(), "open", rows={(None, 0): ROWS})
    assert selected(text) == "clean"
    assert "two clean runs differ" in text
    assert "562.75" in text


def test_a_long_list_scrolls_with_the_selected_row() -> None:
    many = report(scenarios=[scenario(f"fault_{i}") for i in range(50)])
    shown = frames(many, *["down"] * 50, *["up"] * 50, height=12)
    names = [selected("\n".join(frame)) for frame in shown]
    assert names == ["clean", *(f"fault_{i}" for i in range(50)), *names[49::-1]]
    assert "more below" in "\n".join(shown[0])
    assert "more above" in "\n".join(shown[50])
    assert "more below" not in "\n".join(shown[50])


def test_failed_checks_come_before_passed_ones() -> None:
    text = last(failed_report(), "open", rows={PLACE: ROWS})
    assert text.index("matches_baseline(") < text.index("562.75") < text.index("unique(")


def test_fewer_wrong_rows_are_shown_if_that_makes_them_fit() -> None:
    two_lines = [[(f"row-{i}", "a"), (f"row-{i}", "b")] for i in range(10)]
    tall = WrongRows(["id", "column"], two_lines, total=18, essential=2)
    text = last(failed_report(), "open", rows={PLACE: tall}, height=20)
    shown = len(set(re.findall(r"row-\d", text)))
    assert 0 < shown < 10
    assert f"and {18 - shown} more rows" in text
    assert "unique(customer_id)" in text
    assert selected(last(failed_report(), "open", "down", rows={PLACE: tall}, height=20)) == "nulls"


def test_no_wrong_row_is_left_out_if_the_result_is_too_tall_anyway() -> None:
    checks = [check(status=Status.FAILED), *(check(name=f"check_{i}") for i in range(30))]
    tall = report(scenarios=[scenario(status=Status.FAILED, assertions=checks)])
    rows = WrongRows(["id"], [[(f"row-{i}",)] for i in range(10)], total=10, essential=1)
    shown = frames(tall, "open", *["down"] * 40, rows={("duplicate_rows", 0): rows}, height=20)
    text = "\n".join("\n".join(frame) for frame in shown)
    assert all(f"row-{i} " in text for i in range(10))


def compared(*line: Any) -> WrongRows:
    names = [*(f"key_{i}" for i in range(len(line) - 3)), "column", "clean", "with fault"]
    return WrongRows(names, [[line]], total=1, essential=len(names), compared=True)


@pytest.mark.parametrize("width", [40, 60, 80])
def test_what_matters_wraps_and_is_never_cut(width: int) -> None:
    line = ("europe-west", "customer-0001", "2024-01-31", "revenue", 5621234.75, 6941234.16)
    text = last(failed_report(), "open", rows={PLACE: compared(*line)}, width=width, height=80)
    table = text[text.index("key") : text.index("unique(")]
    assert "\u2026" not in table
    letters = re.sub(r"\s|│", "", table)
    assert sorted(letters.replace("✓passed", "")) == sorted(
        "".join(["key_0key_1key_2columncleanwithfault", *map(str, line)])
    )


@pytest.mark.parametrize(
    ("clean", "faulted", "shown"),
    [
        (1234567890123.0, 1234567890124.0, ["1234567890123.0", "1234567890124.0"]),
        ("a b", "a\xa0b", ["'a b'", r"'a\xa0b'"]),
        (None, "null", ["None", "'null'"]),
        ("x" * 300 + "1", "x" * 300 + "2", ["x1'", "x2'"]),
    ],
)
def test_two_values_that_differ_never_look_the_same(
    clean: object, faulted: object, shown: list[str]
) -> None:
    text = last(failed_report(), "open", rows={PLACE: compared("k", "c", clean, faulted)})
    assert all(value in text for value in shown)


def test_two_equal_counts_stay_as_they_are() -> None:
    text = last(failed_report(), "open", rows={PLACE: compared("k", "(number of rows)", 2, 2)})
    assert re.search(r"\(number of rows\) +2 +2 ", text)


def test_every_line_of_a_tall_open_row_can_be_reached() -> None:
    checks = [check(name=f"check_{i}") for i in range(20)]
    tall = report(scenarios=[scenario(assertions=checks), scenario("after")])
    shown = frames(tall, "down", "open", *["down"] * 25, height=10)
    text = "\n".join("\n".join(frame) for frame in shown)
    assert all(f"check_{i}:" in text for i in range(20))
    assert selected("\n".join(shown[-1])) == "after"


def test_a_small_window_shows_names_and_then_the_text() -> None:
    closed = last(failed_report(), width=40, height=10)
    assert selected(closed) == "duplicate_rows"
    assert "appended" not in closed
    text = "\n".join(
        "\n".join(frame)
        for frame in frames(
            failed_report(), "open", *["down"] * 20, rows={PLACE: ROWS}, width=40, height=10
        )
    )
    assert "appended 25 duplicate rows" in text
    assert "694.16" in text


def test_columns_without_room_are_counted() -> None:
    wide = WrongRows([f"column_{i}" for i in range(20)], [[tuple(range(20))]], 1, essential=1)
    text = last(failed_report(), "open", rows={PLACE: wide})
    assert "column_0  column_1 " in text
    assert re.search(r"and \d+ more columns", text)


def test_values_cannot_style_or_break_the_screen() -> None:
    values = ("[red]x[/red]", "a\x1b[31m\nb", "", " a ")
    hostile = WrongRows(["a", "b", "c", "[bold]d"], [[values]], 1, essential=4)
    text = last(failed_report(), "open", rows={PLACE: hostile})
    assert re.search(r'\[red\]x\[/red\] +a \[31m b +"" +" a "', text)
    assert "[bold]d" in text


def test_a_long_value_is_cut() -> None:
    long = WrongRows(["a"], [[("x" * 5000,)]], 1, essential=1)
    assert "x…" in last(failed_report(), "open", rows={PLACE: long})


def test_the_view_adds_nothing_to_the_reports() -> None:
    result = failed_report()
    before = render_console(result), render_json(result), render_markdown(result)
    last(result, "open", rows={PLACE: ROWS})
    assert (render_console(result), render_json(result), render_markdown(result)) == before


def test_the_screen_is_restored_after_a_crash() -> None:
    def crash() -> Iterator[str]:
        yield "down"
        raise RuntimeError

    file = StringIO()
    console = Console(file=file, force_terminal=True, legacy_windows=False, width=80, height=24)
    with pytest.raises(RuntimeError):
        show_results(report(), {}, console, crash(), marks=True)
    assert file.getvalue().endswith("\x1b[?1049l\x1b[?25h")


def test_drift_checks_and_crashes_are_rows_too() -> None:
    crashed = scenario(
        "boom",
        Status.FAILED,
        assertions=[],
        reason="the transformation raised KeyError",
        pipeline_failure=PipelineFailure(exception_type="KeyError", location="o.py:3"),
    )
    result = report(SuiteStatus.FAILED, scenarios=[crashed])
    assert "KeyError at o.py:3" in last(result, "open")

    drifted = DriftCheckResult(
        name="psi(amount)", type="psi", column="amount", settings={}, outcome=None,
        message="PSI 0.4", reference_rows=9, current_rows=9, status=Status.FAILED, blocking=True,
    )  # fmt: skip
    drift = DriftReport(reference=result.input, checks=[drifted])
    text = last(result.model_copy(update={"drift": drift}), "down")
    assert "PSI 0.4" in text
    assert selected(text) == "psi(amount)"


def test_windows_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    typed = iter(["\xe0H", "\x00P", "\r", " ", "x", "k", "j", "q"])
    monkeypatch.setattr(typer, "getchar", lambda: next(typed))
    keys = results_view._windows_keys()
    assert [next(keys) for _ in range(8)] == [
        "up", "down", "open", "open", "", "up", "down", "quit",
    ]  # fmt: skip


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError])
def test_ctrl_c_leaves_on_windows(
    monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def interrupt() -> str:
        raise error

    monkeypatch.setattr(typer, "getchar", interrupt)
    assert list(results_view._windows_keys()) == ["quit"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows reads keys in another way")
def test_unix_keys_arrive_together_or_in_parts() -> None:
    reader, writer = os.pipe()
    keys = results_view._unix_keys(reader)
    os.write(writer, b"\x1b[B\x1b[B\x1bOA\rkj ")
    assert [next(keys) for _ in range(7)] == ["down", "down", "up", "open", "up", "down", "open"]
    os.write(writer, b"\x1b[5~\x1b[")  # page up, then half an arrow that never ends
    assert [next(keys) for _ in range(2)] == ["", ""]
    assert next(keys) == ""  # nothing was typed for a while
    os.write(writer, b"\x1b")
    assert next(keys) == "quit"
    os.close(writer)
    assert list(keys) == ["quit"]
    os.close(reader)
