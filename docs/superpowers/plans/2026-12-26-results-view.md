# Results view implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** `pipefault run -i` lets someone move through the results with the arrow keys and see the wrong rows.

**Architecture:** A check can return some of its wrong rows. `run_suite` collects them into a dictionary the caller owns, apart from the report. A new module draws the list and reads keys.

**Tech stack:** Polars, Rich, Typer's key reader on Windows, `termios` elsewhere. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-26-results-view-design.md`

## Global constraints

- Wrong rows never enter `SuiteReport`, and are collected only with `-i`. At most 10 rows for each check.
- Finding or drawing them can never change a status or an exit code.
- `-i` without a terminal: exit code 2, before anything runs.
- The terminal is restored however the view ends.
- Values pass `one_line` and reach Rich as `Text`.
- Plain `run`, `report.md`, `report.json`, the GitHub summary and `check_suite` do not change, except for one hint after a failed run in a terminal.

## Review focus

- Keys held down, and an escape sequence that arrives in two parts (task 2).
- An open row taller than the window: every line can be reached (task 2).
- A key with a null, a repeated key, and columns of different types in `matches_baseline` (task 1).
- A value with terminal codes, Rich markup or a line break (task 2).
- The window closes or changes size while the view is open (task 2).

## Task 1: wrong rows

**Files:** `assertions/base.py`, `assertions/baseline.py`, `assertions/builtins.py`, `runner.py`, `tests/unit/test_wrong_rows.py`, `tests/integration/test_runner.py`

**Produces:** `WrongRows(columns, lines, total, shown, essential)`; `Assertion.wrong_rows(output, baseline, limit) -> WrongRows | None`; `run_suite(loaded, *, include_error_messages=False, wrong_rows: Collected | None = None)` where `Collected = dict[tuple[str | None, int], WrongRows]`, keyed by scenario id (None for the clean input) and the check's position.

- [ ] Write a test for each row of the spec's table; the order, limit and total; and a check that crashes while finding rows. See them fail, implement, see them pass, commit.

## Task 2: the view

**Files:** `results_view.py`, `reporting/console.py`, `tests/unit/test_results_view.py`

**Consumes:** `Collected`. **Produces:** `show_results(report, wrong_rows, console, keys)`, where `keys` is an iterator of `"up"`, `"down"`, `"open"`, `"quit"` and `""` for nothing; `read_keys()`, a context manager that yields such an iterator.

- [ ] Write tests with scripted keys and a recording console: start on the first problem, both ends, open, close, each way out, a long list, a tall open row, 40 by 10. See them fail, implement, see them pass, commit.

## Task 3: the command

**Files:** `cli.py`, `tests/integration/test_cli_view.py`, `README.md`, `CHANGELOG.md`, `docs/configuration.md`, `SECURITY.md`

- [ ] Write tests: `-i` without a terminal, equal exit codes, no value in any report, the hint, and a real terminal session on Mac and Linux. See them fail, implement, see them pass, commit.
- [ ] Update the documents, run every check, and have `quality-reviewer` read the diff.
