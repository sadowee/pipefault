# Terminal output implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A person sees at a glance whether a run passed, and where to look if it did not.

**Architecture:** `reporting/console.py` builds one Rich view of a report. The command prints it in colour to a terminal and as plain text elsewhere. The pytest helper gets the plain text. The wording shared with the Markdown report stays where it is.

**Tech stack:** Rich, already installed by Typer, becomes a named dependency (`rich>=13.8`).

**Spec:** `docs/superpowers/specs/2026-12-25-terminal-output-design.md`

## Global constraints

- `report.md`, `report.json`, the GitHub summary, exit codes and stdout/stderr do not change.
- Words carry the meaning. Marks and colour are extras.
- No colour codes unless the stream is a terminal. `NO_COLOR` turns colour off.
- Plain output is never wrapped or cut. Text from data passes `one_line` and reaches Rich as `Text`.
- Tests on the oldest supported versions pin `rich==13.8.*`.

## Review focus

- A run that passes while some checks were skipped: the first line says so (task 1).
- All scenarios pass but a drift check fails: the badge says FAILED and the first line says why (task 1).
- Very long names in a narrow window: wrapped, not cut (task 1).
- A name holding `[red]` or terminal codes: shown as text (task 1).
- Output piped on Windows with an old code page: no marks, same words, same exit code (task 2).

## Task 1: the report

**Files:** `src/pipefault/reporting/console.py`, `src/pipefault/reporting/__init__.py`, `tests/unit/test_reporting.py`, `tests/integration/test_drift.py`, `pyproject.toml`, `.github/workflows/ci.yml`

**Produces:** `report_view(report: SuiteReport, *, marks: bool) -> RenderableType`; `render_console(report: SuiteReport) -> str`, plain and without marks, because pytest may print it to a console that lacks them; `plain(view: RenderableType) -> str`; `badge(status: SuiteStatus, text: str, label: str = "") -> RenderableType`.

- [ ] Write the tests for each row of the spec's table, the skipped checks, drift, markup, wrapping and unchanged Markdown. See them fail.
- [ ] Build the view: badge line, what ran, clean input, scenarios with their problems beneath, drift, counts, run facts. See them pass.
- [ ] Commit.

## Task 2: the command

**Files:** `src/pipefault/cli.py`, `tests/integration/test_cli_run.py`, `test_cli_init.py`, `test_demo.py`

**Consumes:** everything task 1 produces. **Produces:** `_show(view, *, err=False)`, the only place that prints.

- [ ] Write the tests: colour in a terminal, none when piped or with `NO_COLOR`, an old code page keeps the words, a config mistake has a `CONFIG ERROR` badge on stderr. See them fail.
- [ ] Send every message of `run`, `demo` and `init` through `_show`. See them pass.
- [ ] Commit.

## Task 3: documents and review

- [ ] Paste real output into `README.md` and `examples/spark_orders/README.md`; add the change to `CHANGELOG.md`.
- [ ] Run the whole suite, lint and types. Have `quality-reviewer` read the diff. Look at it in a real terminal, wide and narrow.
