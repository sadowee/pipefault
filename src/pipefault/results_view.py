"""Moves through a report with the arrow keys, and shows the rows that break a check.

Those rows hold data values. They are drawn on a screen of their own, which the terminal discards
when the view closes, and go nowhere else.
"""

from __future__ import annotations

import os
import re
import select
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from itertools import chain
from typing import Any

import typer
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.control import Control
from rich.panel import Panel
from rich.screen import Screen
from rich.segment import Segment, SegmentLines
from rich.style import Style
from rich.table import Table
from rich.text import Text

from pipefault.assertions.base import WrongRows
from pipefault.models import Status, SuiteReport
from pipefault.reporting.console import (
    GAP,
    Item,
    drift_items,
    indent,
    one_line,
    result_items,
    side_by_side,
    verdict,
    word,
)

_WIDEST_CELL = 30
_ACTIONS = (
    dict.fromkeys(("\x1b[A", "\x1bOA", "\x00H", "\xe0H", "k"), "up")
    | dict.fromkeys(("\x1b[B", "\x1bOB", "\x00P", "\xe0P", "j"), "down")
    | dict.fromkeys(("\r", "\n", " "), "open")
    | dict.fromkeys(("q", "Q", "\x1b", "\x03", "\x04"), "quit")  # Escape, Ctrl+C and Ctrl+D
)
_KEY = re.compile(rb"\x1b[\[O][0-9;]*[@-~]?|.", re.DOTALL)
_UNFINISHED_KEY = re.compile(rb"\x1b([\[O][0-9;]*)?$")

Lines = list[list[Segment]]


def show_results(
    report: SuiteReport,
    wrong_rows: Mapping[tuple[str | None, int | None], WrongRows],
    console: Console,
    actions: Iterator[str],
    *,
    marks: bool,
) -> None:
    """Draw the results and obey ``actions`` until one is "quit"."""
    view = _View(report, wrong_rows, marks)
    drawn = None
    with console.screen(hide_cursor=True):
        for action in chain([""], actions):
            if action == "quit":
                return
            if action or drawn != console.size:
                view.act(action)
                drawn = console.size
                view.draw(console)


class _View:
    def __init__(
        self,
        report: SuiteReport,
        wrong_rows: Mapping[tuple[str | None, int | None], WrongRows],
        marks: bool,
    ) -> None:
        self.tables = {place: _Table(rows) for place, rows in wrong_rows.items()}
        self.items = result_items(report, marks=marks, tables=self.tables) + drift_items(report)
        widest = max(Text(one_line(item.name)).cell_len for item in self.items)
        self.name_width = min(widest, _WIDEST_CELL)
        self.verdict = verdict(report)
        self.marks = marks
        self.selected = next(
            (i for i, item in enumerate(self.items) if item.status is not Status.PASSED), 0
        )
        self.opened: int | None = None
        # In lines of the list: the first visible one, how many are visible, the selected row.
        self.top, self.room, self.start, self.end = 0, 1, 0, 0
        self.last_action = ""

    def act(self, action: str) -> None:
        """Move or open. A row that is taller than the window scrolls before it is left."""
        self.last_action = action
        if action == "open":
            self.opened = None if self.opened == self.selected else self.selected
        elif action == "down" and self.end > self.top + self.room:
            self.top += 1
            self.last_action = "scroll"
        elif action == "up" and self.start < self.top:
            self.top -= 1
            self.last_action = "scroll"
        elif action == "down":
            self.selected = min(self.selected + 1, len(self.items) - 1)
        elif action == "up":
            self.selected = max(self.selected - 1, 0)

    def draw(self, console: Console) -> None:
        above = console.render_lines(self.verdict)
        arrows = "\u2191\u2193" if self.marks else "arrows"
        help_ = Text(f" {arrows} move   enter open or close   q quit", "dim")
        below = console.render_lines(help_)
        self.room = max(1, console.height - len(above) - len(below) - 2)  # 2 for the box

        lines: Lines = []
        for index, item in enumerate(self.items):
            start = len(lines)
            lines += self._item(console, index, item)
            if index == self.selected:
                self.start, self.end = start, len(lines)
        self._scroll(len(lines))
        visible = lines[self.top : self.top + self.room]
        box = Panel(
            SegmentLines(visible, new_lines=True),
            title="more above" if self.top else None,
            subtitle="more below" if self.top + self.room < len(lines) else None,
            border_style="dim",
        )
        console.control(Control.home())
        parts: list[RenderableType] = [
            SegmentLines(above, new_lines=True),
            box,
            SegmentLines(below, new_lines=True),
        ]
        console.print(Screen(Group(*parts)), end="")

    def _scroll(self, total: int) -> None:
        """Keep the selected row visible, moving the list as little as possible."""
        if self.last_action != "scroll":
            last = self.end - self.room
            if self.last_action == "up":
                self.top = max(min(self.top, self.start), last)
            else:
                self.top = min(max(self.top, last), self.start)
        self.top = max(0, min(self.top, total - self.room))

    def _item(self, console: Console, index: int, item: Item) -> Lines:
        width = console.width - 4  # the box
        options = console.options.update(width=width)
        is_selected = index == self.selected
        is_narrow = width < 56
        name = Text(one_line(item.name), "bold")
        name.pad_right(self.name_width - name.cell_len)
        status = Text.assemble("> " if is_selected else "  ", word(item.status, self.marks))
        cells = [status, name] if is_narrow else [status, name, item.text]
        style = Style(reverse=True) if is_selected else None
        lines = console.render_lines(side_by_side(*cells), options, style=style)
        if index == self.opened:
            details: list[RenderableType] = list(item.details)
            if is_narrow:
                details.insert(0, item.text)
            if not details:
                details = [Text("Nothing more to show.", "dim")]
            beneath = Group(GAP, *(indent(detail, 4) for detail in details), GAP)
            for limit in (10, 7, 5, 3, 2, 1, 10):  # fewer wrong rows, if all is visible then
                for table in self.tables.values():
                    table.limit = limit
                below = console.render_lines(beneath, options)
                if len(lines) + len(below) <= self.room:
                    break
            lines += below
        return lines


class _Table:
    """The wrong rows, with as many columns as fit."""

    def __init__(self, rows: WrongRows) -> None:
        self.rows = rows
        self.limit = 10

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        rows, shown = self.rows, self.rows.rows[: self.limit]
        cells = [_cells(line, rows.compared) for row in shown for line in row]
        names = [Text(one_line(name)) for name in rows.columns]
        grid = Table.grid(padding=(0, 2))
        used = fitting = 0
        for name, *values in zip(names, *cells, strict=True):
            widest = max(cell.cell_len for cell in (name, *values))
            if fitting < rows.essential:
                grid.add_column(overflow="fold")
            else:
                widest = min(widest, _WIDEST_CELL)
                if used + widest > options.max_width:
                    break
                grid.add_column(no_wrap=True, overflow="ellipsis", max_width=_WIDEST_CELL)
            used += widest + 2
            fitting += 1
        for name in names:
            name.stylize("dim")
        for line in (names, *cells):
            grid.add_row(*line[:fitting])
        yield grid

        more = [
            f"{count} more {what}{'s' if count != 1 else ''}"
            for what, count in (
                ("row", rows.total - len(shown)),
                ("column", len(names) - fitting),
            )
            if count
        ]
        if more:
            yield Text(f"and {' and '.join(more)}", "dim")


def _cells(line: tuple[Any, ...], compared: bool) -> list[Text]:
    cells = [_cell(value) for value in line]
    if compared and line[-2] != line[-1] and cells[-2].plain == cells[-1].plain:
        # They differ in a way that is cut off or cannot be seen, so show exactly that part.
        exact = [repr(value) for value in line[-2:]]
        start = max(0, len(os.path.commonprefix(exact)) - 20)  # noqa: RUF071 - not paths
        cells[-2:] = [Text(("…" if start else "") + one_line(e[start:][:200])) for e in exact]
    return cells


def _cell(value: object) -> Text:
    if value is None:
        return Text("null", "dim")
    # Twelve digits show every difference that matters, without the noise of 0.1 + 0.2.
    text = f"{value:.12g}" if isinstance(value, float) else str(value)
    text = one_line(text if len(text) <= 200 else f"{text[:200]}…")
    return Text(text if text and text == text.strip() else f'"{text}"')


@contextmanager
def read_keys() -> Iterator[Iterator[str]]:
    """The actions someone types, until the end of the block."""
    if sys.platform == "win32":
        yield _windows_keys()
        return
    import termios

    keyboard = sys.stdin.fileno()
    before = termios.tcgetattr(keyboard)
    now = termios.tcgetattr(keyboard)
    # Key by key and unseen for the whole time. Switching for each key would lose fast ones.
    now[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
    now[6][termios.VMIN], now[6][termios.VTIME] = 1, 0
    try:
        termios.tcsetattr(keyboard, termios.TCSAFLUSH, now)
        yield _unix_keys(keyboard)
    finally:
        termios.tcsetattr(keyboard, termios.TCSAFLUSH, before)


def _windows_keys() -> Iterator[str]:
    while True:
        try:
            key = typer.getchar()
        except (KeyboardInterrupt, EOFError):
            yield "quit"
            return
        yield _ACTIONS.get(key, "")


def _unix_keys(keyboard: int) -> Iterator[str]:
    while True:
        # Waking up now and then lets the view notice that the window has a new size.
        if not select.select([keyboard], [], [], 0.25)[0]:
            yield ""
            continue
        typed = _read(keyboard)
        # An arrow key can arrive in parts, and its first part looks like Escape.
        while _UNFINISHED_KEY.search(typed) and select.select([keyboard], [], [], 0.05)[0]:
            rest = _read(keyboard)
            if not rest:
                break
            typed += rest
        if not typed:  # the terminal is gone
            yield "quit"
            return
        for key in _KEY.findall(typed):
            yield _ACTIONS.get(key.decode("latin-1"), "")


def _read(keyboard: int) -> bytes:
    try:
        return os.read(keyboard, 1024)
    except OSError:
        return b""
