# Results view design

Status: approved by the maintainer on 2026-12-26.

## Why

pipefault says "18 rows are wrong" and leaves the reader to find out which. The maintainer wants to move through the results with the arrow keys and open one. Together, that turns "it failed" into "here is what to fix". The project is now meant for real users first, so this is the test for every choice below: does it help someone fix their pipeline?

## Goals

- Someone whose run failed sees some of the wrong rows next to the right ones, without writing any code.
- Moving, opening and leaving need no manual.
- Nothing changes for a script, for CI or for pytest.

**Not goals:** guesses about the cause, a mouse, searching or filtering, saving rows to a file, and opening an old report.

**It would be a failure if** a data value reached a report or a log, a script waited for a key press, the view changed an exit code, or the terminal was left broken.

## What the reader sees

`pipefault run -i` (or `--interactive`) runs the suite and prints the report as it does today. The view then opens on a screen of its own:

```text
 FAILED  2 of 2 scenarios failed
╭──────────────────────────────────────────────────────────────────────╮
│   ✓ passed   clean input     500 rows in, 40 rows out                │
│ > ✗ failed   duplicate_rows  Appended copies of 25 rows              │
│                                                                      │
│     ✗ failed   matches_baseline(customer_id): values differ in       │
│                orders (18 rows), revenue (18 rows)                   │
│                                                                      │
│     customer_id    column    clean     with fault                    │
│     customer-001   orders    12        14                            │
│     customer-001   revenue   562.75    694.16                        │
│     customer-003   orders    12        13                            │
│     customer-003   revenue   756.47    815.16                        │
│     and 16 more rows                                                 │
│                                                                      │
│     ✓ passed   not_null(customer_id): no nulls                       │
│     ✓ passed   unique(customer_id): no duplicates                    │
│                                                                      │
│   ✗ failed   null_spike      Set 75 values to null in column         │
│                              'customer_id', changing 75 rows         │
╰──────────────────────────────────────────────────────────────────────╯
 ↑↓ move   enter open or close   q quit
```

- The list holds the clean input, each scenario and each drift check, in the order of the report.
- The view starts on the first result that did not pass. `>` and a highlight mark the row, so it can be found without colour.
- Enter opens a row and closes the one that was open. Space does the same. `k` and `j` move too. `q`, Escape and Ctrl+C leave.
- After leaving, the normal report is still in the terminal, and the wrong rows are not.

## What an open row shows

Always the lines the report has for it, with each passed check by name and after the problems. For a failed or warning check, up to 10 of its wrong rows as well, and how many more there are:

| Check | Wrong rows |
|---|---|
| `matches_baseline` | One line for each value that differs: the keys, the column, the clean value and the value with the fault. A missing, extra or repeated key gets one line that says so. None if columns are missing or have another type: the message names them |
| `unique` | Each repeated key, and how often it occurs |
| `not_null`, and the checks on the values of a column | The rows that break the check, with the checked columns first, and as many others as fit |
| `row_count`, `schema_matches`, `column_exists` | None. The message already says what was expected and what was found |

- Rows are sorted by key, so the same run shows the same rows. The limit counts rows, not lines: in the picture, each row takes two.
- If two runs on the clean input differ, the columns are called `first run` and `second run`, because no fault was involved.
- An empty value is shown as `null`, dimmed, so it differs from the text "null". A long value is cut with `…`.
- A crash shows the error's type and place. Its text still needs `--include-error-messages`.
- If fewer than 10 rows would make the opened result fit the window, fewer are shown. The list scrolls so that the highlighted row stays visible, and the arrow keys scroll through an opened result that is still too tall.

## Rules

- **Values stay on the screen.** Wrong rows are kept apart from the report's data, so no report can hold them. They are collected only with `-i`, and at most 10 rows for each check.
- **`-i` needs a terminal** for both the keys and the screen. Without one it stops before running anything: exit code 2, with a message that says so.
- **The exit code is the run's,** however the view is left. If the view itself breaks, it says so on stderr and the verdict stands, as for the GitHub summary.
- **The terminal is always restored,** including after a crash or Ctrl+C.
- **Text from data cannot style anything.** Values pass through `one_line` and reach Rich as plain text.

## How people find it

After a run that failed in a terminal, the last line is `Look closer: pipefault run -i`, with `-c` when one was given. It does not promise rows, because not every failure has them. The demo ends with the same command.

## Approaches

1. **In the terminal, with Rich and Typer's key reader (chosen).** No new package, and the look the maintainer already approved. We write the scrolling ourselves.
2. **Textual.** Mouse, tabs and scrolling come ready-made, but every user would install it for one list. We can move to it if the view outgrows this design.
3. **A page in the browser.** The most room, but data values would be saved in a file.

## How

- An assertion gets one new method that returns its wrong rows, or nothing. `run_suite` calls it only when asked, keeps the first 10 and the total, and hands them back separately from `SuiteReport`. Two checks can have the same name, so rows are found by the scenario and the check's position.
- The view is a module of its own. It takes the report, the rows, a console and a source of keys, so tests can press keys without a terminal.
- On Mac and Linux, the terminal stays in key-by-key mode for as long as the view is open. Switching for each key, as Typer does, lost one of five fast presses in a trial.
- Spark results are already Polars dataframes by then, so the view needs nothing special for them.
- Released as 0.4.0.

## Tests

- For each check in the table: the right rows, their order, the limit of 10 and the count of the rest.
- Moving past both ends, opening, closing, leaving in each way, and a list longer than the window.
- A window 40 columns wide and 10 lines high.
- With `-i`, a value from the data appears in the view and in neither report, stdout after leaving, nor the GitHub summary. Without `-i`, no rows are collected.
- `-i` without a terminal exits with 2 and runs nothing. Each exit code is the same with and without `-i`.
- In a real terminal session on Mac and Linux: arrow keys held down, Ctrl+C, and the terminal's settings afterwards. On Windows, tests press keys without a real console, so someone should try it there once by hand.

## Left to the builder

Colours, spacing, and the wording of short messages.

## Later, if users ask

Rows for a scenario that passed although its output differs from the clean run; a way to save the wrong rows.
