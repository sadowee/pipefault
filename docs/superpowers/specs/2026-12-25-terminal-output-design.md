# Terminal output design

Status: approved by the maintainer on 2026-12-25.

## Why

The maintainer ran the demo and could barely tell whether anything passed. The verdict is one plain word, and every line after it has the same weight. A person should see at a glance whether a run passed and, if not, where to look.

## Goals

- The verdict is the first thing seen, and the reason for each failure is right under the fault that caused it.
- `run`, `demo`, `init` and error messages share one style.
- Nothing is lost: every fact printed today is still printed.

**Not goals:** live progress, themes, a setting for the style, and changes to `report.md`, `report.json` or the GitHub summary.

**It would be a failure if** a skipped check could be taken for a pass, colour alone carried a meaning, or a log file filled up with colour codes.

## Layout

```text
 FAILED  1 of 2 scenarios failed
 pipelines.orders:transform on data/orders.parquet

 ✓ passed   clean input     100 rows in, 10 rows out

 ✗ failed   duplicate_rows  Appended copies of 5 rows
              ✗ failed   matches_baseline(customer_id): values differ in revenue (4 rows)
              ✓ passed   1 other check

 ✓ passed   cast_column     Converted column 'amount' from Float64 to String
              rejected the faulted input with InvalidOperationError, as expected
              InvalidOperationError at pipelines/orders.py:6

 1 failed, 1 passed
 seed 42, input data/orders.parquet, 100 rows, sha256 03192a6627fc, engine polars, ...
 Report  .pipefault/runs/20261225T224951Z-880208/report.md
```

| Result | Badge | Mark and word | Colour |
|---|---|---|---|
| Passed | `PASSED` | `✓ passed` | green |
| Failed | `FAILED` | `✗ failed` | red |
| A non-blocking check failed | `WARNING` | `! warning` | yellow |
| Nothing was checked | `SKIPPED` | `- skipped`, with "nothing was checked" | yellow |
| The clean input already fails | `BASELINE INVALID` | `✗ failed` on the clean input; the faults are listed as not run | red |
| Wrong config | `CONFIG ERROR` | one line per mistake, starting with the setting's path | red |
| pipefault itself failed | `ERROR` | "this run proves nothing" | red |

- The clean run comes first, as it does in a run. Then the faults, in the order of the config.
- Drift checks, when there are any, get a section of their own after the faults, in the same style.
- A pass whose output differs from the clean run still says so.
- Names stand out. Settings, versions and file paths are dimmed.
- A passed scenario with nothing more to say takes one line.

## Rules

- **Words always, colour and marks as extras.** The words carry the meaning, for people who do not see the colours, for screen readers and for logs.
- **Colour only in a terminal.** Piped output, log files and CI get the same layout as plain text. `NO_COLOR` turns colour off.
- **Marks only where they can be printed.** Some Windows consoles have no ✓ or ✗. There the marks are left out and the words remain.
- **Long lines wrap under their own column** in a terminal. Elsewhere they are never wrapped or cut, so logs can be searched.
- **Names from data cannot style anything.** They still pass through `one_line`, and reach Rich as plain text, never as markup.
- **Exit codes, and which text goes to stdout or stderr, do not change.**

## Approaches

1. **One layout everywhere, colour only in a terminal (chosen).** One thing to test and to document, and what a colleague sees in a CI log matches what you see.
2. **A new layout for terminals, today's text elsewhere.** No visible change for logs, but two layouts to keep in step, and the pytest message stays hard to read.
3. **Colour the text we have.** The smallest change, but the maintainer's complaint is about the layout as much as the colour.

For the layout itself, the maintainer chose a checklist over boxes and a table on 2026-12-25. It holds up in narrow windows, copies cleanly and has room for long names.

## How

- Rich does the colour, alignment and wrapping. Typer already installs it, but we would now use it directly, so it becomes a named dependency. Nothing new is downloaded.
- `reporting/console.py` keeps building the text. `render_console(report)` still returns plain text, for the pytest helper, and leaves the marks out because pytest may print where they do not exist; the command prints the same content in colour.
- The Markdown report shares wording helpers with the console. Its output must stay the same, byte for byte.
- README, the Spark example and the guides quote the new output.
- Released as 0.3.0, because anyone who searches the console text in a script has to adjust. `report.json` is the stable way to read results.

## Tests

- Each row of the table above, in plain text.
- No colour codes when piped, with `NO_COLOR`, or in the pytest message; colour in a terminal.
- A console that cannot print ✓ keeps the words and the exit code.
- A name that holds Rich markup or terminal codes is shown as text.
- No wrapping when piped; wrapping under the right column at 60 characters.
- Markdown and JSON reports are unchanged.

## Left to the builder

Exact spacing, shades and the wording of the short sentences.
