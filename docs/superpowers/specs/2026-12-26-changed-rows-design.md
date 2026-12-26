# Rows of a passed scenario that changed

Status: approved by the maintainer on 2026-12-26.

## Why

A scenario can pass every check while its output differs from the clean run. The report says so and counts the rows, but not which ones they are. With pandas this matters more: `groupby` leaves out rows with a blank key, so the totals are too low and every check passes.

## What the reader sees

`pipefault run -i`, after opening `null_spike`:

```text
> ✓ passed   null_spike   Set 5 values to null in column 'customer_id', …

    the output differs from the clean run: values differ in revenue
    (4 rows), orders (4 rows)

    customer_id   column    clean   with fault
    c0            revenue   450.0   380.0
    c0            orders    10      8
    …
    and 1 more row

    ✓ passed   not_null(customer_id): no nulls
```

## Rules

- **A pass stays a pass.** The verdict and the exit code do not change. Some differences are right: `truncated_batch` removes rows, so totals must change.
- The rows look like those of a failed `matches_baseline`: the same table, up to 10 rows, and a count of the rest.
- Values stay on the screen. They are collected only with `-i` and reach no report.
- As the note does today, it needs a `matches_baseline` in the config, because that names the columns that identify a row.
- If columns are missing, extra or of another type, there are no rows. The note names the columns.
- No "Look closer" hint after a run where everything passed. Such differences are often right, so the hint would nearly always show. The guide mentions it.

## Approaches

1. **Under the note in the view (chosen).** The comparison already happens, so only its rows need keeping.
2. A separate screen that compares every scenario. More to build and to learn, for the same information.
3. A warning instead of a pass. Correct pipelines would get warnings all the time.

## How

The collected rows are found by the scenario and the position of the check. The rows of the note belong to no check, so their position is `None`.

## Tests

- The right rows are collected for a pass and for a warning, only when asked, and reach no report.
- Nothing is collected if the output is the same or its columns changed. A crash while finding rows changes no result.
- The view shows the rows under the note and before the checks.
