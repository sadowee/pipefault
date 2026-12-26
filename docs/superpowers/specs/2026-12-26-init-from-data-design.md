# Init from data design

Status: approved by the maintainer on 2026-12-26.

## Why

`pipefault init` writes an example config with four marked lines to edit, and nothing works until they are right. New users have to learn what a key is before they see a result. Given their function and their data, `init` can fill in those lines itself.

## Goals

- Someone with a function and a data file gets a config that `pipefault run` accepts as it is.
- Each choice says why it was made, so it is easy to correct.
- A guess that cannot be made well is left out, and `init` says so.

**Not goals:** asking questions, changing an existing config, drift checks (they need a second file), and allowed values or number ranges (they would copy data into the config).

**It would be a failure if** a data value reached the config or the terminal, a file was overwritten, or a config was written that `run` refuses.

## What the user types

```text
pipefault init pipelines.orders:transform data/orders.parquet
```

- `--engine spark` for a function that takes a Spark dataframe. `--config` works as today.
- `pipefault init` alone writes the same example as today. One argument without the other is a command error (exit 2).
- The data path is relative to the current folder, as in any command. The config stores it relative to its own folder. The function is imported from the config's folder, as `run` does.

## What it writes

For the example in the README, checked by hand with 0.4.0:

```yaml
# Suggested by pipefault init. Read each guess, then run: pipefault run

version: 1

pipeline:
  callable: pipelines.orders:transform
  input: data/orders.parquet

run:
  seed: 42

scenarios:
  # The source sends some rows twice.
  - type: duplicate_rows
    fraction: 0.05

  # The rows arrive in a different order.
  - type: shuffle_rows

  # The load stops part of the way through.
  - type: truncated_batch
    keep_fraction: 0.5

  # The columns that identify a row of your result are sometimes empty in the input.
  - type: null_spike
    columns: [customer_id]
    fraction: 0.05

assertions:
  # GUESS: these columns identify one row of your result. They had no nulls or repeats in it.
  - type: not_null
    columns: [customer_id]

  - type: unique
    columns: [customer_id]

  # GUESS: repeated or reordered rows must not change the result.
  - type: matches_baseline
    keys: [customer_id]
```

The terminal names the file, the key it chose and anything it left out, then says to run `pipefault run`.

## How it chooses

1. **Refuse early.** If the config exists, stop before running anything.
2. **Run the function twice** on the clean data, through the same code as `run`.
3. **Find the key.** Of the output columns without nulls, leave out decimal numbers, true/false, lists and structs. Take the first column with no repeats. If there is none, try pairs and then groups of three, among the first eight columns. Do all of this first with only the columns whose values all come from the input's column of that name, its times last, and then with the rest.
4. **Choose the faults.** Use each of the four only if it fits the data. `null_spike` needs a key column that is also in the input.
5. **Check the result.** The new config must load before it is written.

Trying the input's own columns first matters, and comparing their values does too: a sum that keeps its column's name can be unique by accident. In a trial on ten made-up functions, taking the first unique column picked a revenue column once and a rank once. With this rule, eight keys were right, one function had no key, and one returned a single row.

| Case | What is written |
|---|---|
| No key, or a result with a single row (anything is unique in one row) | `row_count` with `min: 1`, and a comment that says how to add the key checks |
| The two runs differ, or cannot be compared | No `matches_baseline`, and a comment that says why |
| The function fails, returns no rows, or returns something else | Nothing. The error names the exception and the line, without its message, and the exit code is 3, as in `run` |
| The data or the function cannot be read | Nothing. The usual error, exit code 2 |

A column name goes into the file only as quoted YAML, never in a comment, so a name cannot add a setting.

## Known limits

- A key is a guess from one dataset. A column can be unique by accident, above all in a small one. A row number that the function adds also looks like a key.
- For a function that returns one total, the config does not notice that repeated rows change it. The comment says so.
- `init` with a function runs your code, as `run` does. The help text, `docs/configuration.md` and `SECURITY.md` will say so.

## Approaches

| Approach | Trade-off |
|---|---|
| **Run the function** (chosen) | The checks fit the result, and the config works at once. It runs the user's code during setup |
| Read only the data | Runs no code, but checks are about the output, so the user still writes them |
| Ask questions | Exact, but slow, and new users would need the terms first |

## Left to the builder

- The wording of the comments and messages.
- Where the code lives. `cli.py` should only parse arguments and print.
- Released as 0.5.0. No new dependency, and the config format does not change.
