# Scenarios

A scenario is one fault. pipefault injects it into a copy of your input, runs your transformation on that copy, and checks the result. Your input file is never changed, and faults do not add up: each scenario starts from the clean input.

See also [configuration and checks](configuration.md) and [GitHub Actions](github-actions.md).

## Settings every scenario has

| Setting | Default | Meaning |
|---|---|---|
| `type` | required | Which fault, one of the headings below |
| `id` | the type | Name in reports and in `scenarios` / `exclude_scenarios`. Letters, digits, `_` and `-`. Must be unique, so two faults of one type need their own ids |
| `expect` | `contract` | `contract`: the output must pass the checks. `rejection`: your code must stop with an error |
| `error` | none | With `expect: rejection` only: the exception class your code must raise |

Unknown settings are configuration errors.

## Expecting a rejection

Some faults should stop your pipeline. With `expect: rejection`, the scenario passes if your function raises an exception, and fails if it returns. No checks run on it, so it needs none.

Without `error`, any ordinary exception counts, including an accidental crash, so read the exception type in the report. With `error: ColumnNotFoundError`, that class or a subclass of it must be raised. The name is the class name without its module. These never count as a rejection: import errors, memory errors, recursion errors, returning something that is not a dataframe, and exits such as `sys.exit()`.

```yaml
- type: drop_column
  column: amount
  expect: rejection
  error: ColumnNotFoundError
```

Without `expect: rejection`, an exception under a fault is a failed scenario.

## Sampling and reproducibility

Faults with a `fraction` pick an exact number of rows, without replacement.

- `fraction` is above 0 and at most 1. It must be a number, not text.
- The count is `fraction` times the number of things the fault can change, rounded to the nearest whole number with halves rounded up, and never less than 1. For example, 0.145 of 100 is 15.
- Nulls are never counted or picked. Nor are values the fault could not change. Each fault says which values qualify.

The random choices come from the run `seed` and the scenario `id`. The same input, config and seed give the same faults. Adding or reordering scenarios does not change the others, but renaming one changes its choices. NumPy may change its random streams between versions, so reports record the versions used.

A fault that cannot be injected, or that would change nothing, is a configuration error (exit code 2). This is checked for every scenario before anything runs. Each section lists the cases. A column that a fault reads or changes must exist in the input, and must not be named `*` or `^...$`, which Polars reads as patterns.

## Numeric faults

`numeric_shift` and `outliers` work on number columns (integers, floats and decimals) and keep the column's type.

- Only finite values are used to compute the mean, spread and median, and only finite values change. Nulls, NaN and infinity stay as they are.
- Whole-number and decimal columns are rounded. The arithmetic uses 64-bit floats, so whole numbers above 2^53 and decimals with more than about 15 digits are approximate once changed. Values that do not change stay exact.
- A new value that does not fit the type, such as a negative number in `UInt8`, is a configuration error. Values are never clipped.

## `duplicate_rows`

A source that retries and sends some records twice.

| Setting | Default | Limits |
|---|---|---|
| `fraction` | required | Above 0, at most 1 |
| `keys` | none | One or more column names, each once |

- **Changes:** appends exact copies at the end. Without `keys`, it copies a `fraction` of the rows. With `keys`, it picks a `fraction` of the distinct key values (a null is a value here) and copies all their rows.
- **Does not change:** existing rows, columns or types.
- **Configuration error:** the input has no rows, or a key column is missing.

```yaml
- type: duplicate_rows
  fraction: 0.05
  keys: [order_id]
```

## `null_spike`

A source that stops filling in a field.

| Setting | Default | Limits |
|---|---|---|
| `columns` | required | One or more column names, each once |
| `fraction` | required | Above 0, at most 1 |

- **Changes:** sets a `fraction` of each column's non-null values to null, picked separately for each column.
- **Does not change:** the number of rows, the types, or other columns.
- **Configuration error:** the input has no rows, a column is missing, or a column is already all null.

```yaml
- type: null_spike
  id: missing-customers
  columns: [customer_id]
  fraction: 0.15
```

## `drop_column`

An upstream change that removes a field.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A column name |

- **Changes:** removes the column.
- **Does not change:** the other columns or any row. It works on input with no rows.
- **Configuration error:** the column is missing, or it is the only column.

```yaml
- type: drop_column
  column: amount
```

## `add_column`

An upstream change that adds a field you did not ask for.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A name not already in the input |
| `value` | required | Text, a finite number or `true`/`false`. A whole number must fit in 64 bits |

- **Changes:** adds a last column holding `value` in every row. The type is `String`, `Int64`, `Float64` or `Boolean`, from the value. Put dates in quotes, which makes them text.
- **Does not change:** existing columns or rows. It works on input with no rows.
- **Configuration error:** the column already exists, or `value` is null, a date or not finite.

The value is stored with the scenario's settings in the report, so do not use real data.

```yaml
- type: add_column
  column: channel
  value: web
```

## `rename_column`

An upstream change that renames a field.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A column name |
| `to` | required | A different name, not already in the input |

- **Changes:** the column's name.
- **Does not change:** its position, type or values, or anything else.
- **Configuration error:** `column` is missing, `to` already exists, or `to` equals `column`.

```yaml
- type: rename_column
  column: amount
  to: total
```

## `cast_column`

An upstream change that sends a field with another type, such as numbers as text.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A column name |
| `to` | required | `Boolean`, `Int8`, `Int16`, `Int32`, `Int64`, `UInt8`, `UInt16`, `UInt32`, `UInt64`, `Float32`, `Float64`, `String`, `Categorical`, `Binary`, `Date`, `Datetime`, `Time` or `Duration` |
| `invalid` | `error` | `error` or `null` |

- **Changes:** converts the column with Polars' cast. With `invalid: null`, values that cannot convert become null and the report counts them.
- **Does not change:** other columns or the number of rows.
- **Configuration error:** the column is missing, already has that type, or Polars cannot convert between the two types. Also values that cannot convert while `invalid` is `error`.

Only values that would become null count as unable to convert. A cast that loses precision goes through silently: `Float64` to `Int64` turns 2.7 into 2.

```yaml
- type: cast_column
  column: amount
  to: String
```

## `late_events`

Records that arrive late, so their event time is older than the rest of the batch. Choose a `delay` that fits your data: one longer than the whole period makes every late record the oldest.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A `Date` or `Datetime` column |
| `delay` | required | A whole number of at least 1 and a unit: `s`, `m` (minutes), `h`, `d` or `w`. For example `30s`, `15m`, `2d` |
| `fraction` | required | Above 0, at most 1 |

- **Changes:** moves a `fraction` of the non-null times back by `delay`. A day is always 24 hours.
- **Does not change:** row order, the column's type or time zone, or other columns.
- **Configuration error:** the input has no rows, the column is missing, not a date or time column, or all null. Also a delay that is not whole days on a `Date` column, or one that goes past the earliest value the type can hold.

```yaml
- type: late_events
  column: ordered_at
  delay: 2d
  fraction: 0.1
```

## `shuffle_rows`

A source that does not keep rows in a fixed order.

This fault has no settings of its own.

- **Changes:** the row order. If the random order happens to equal the original, rows are rotated by one. The report counts the rows that moved.
- **Does not change:** any value, column or type, or the number of rows.
- **Configuration error:** fewer than two rows, or all rows are the same.

```yaml
- type: shuffle_rows
```

## `numeric_shift`

Numbers that drift, for example after a unit or price change.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A number column |
| `shift_std` | 0 | Any finite number, in standard deviations of the column. May be negative |
| `scale` | 1 | 0 or more, finite. Spread around the mean |
| `multiply_by` | none | Any finite number except 1. Cannot be combined with the other two |

Set `multiply_by`, or change `shift_std`, `scale` or both. For a change of unit, use `multiply_by`: `scale: 1000` spreads values around their mean, which makes many of them negative.

- **Changes:** each finite value `x` becomes `x + (x - mean) * (scale - 1) + shift_std * std`, where `std` is the sample standard deviation. `scale: 0` sets every value to the mean. With `multiply_by`, each finite value is multiplied by it instead.
- **Does not change:** nulls, NaN, infinity, other columns or the number of rows. See [numeric faults](#numeric-faults) for types.
- **Configuration error:** the column is missing or not numbers. Without `multiply_by`, also a column with fewer than two finite values, or where they are all the same. Also a result that does not fit the type, or settings that change no value, such as a change so small that rounding undoes it.

```yaml
- type: numeric_shift
  column: amount
  shift_std: 2.0

# Kilowatt-hours that arrive as watt-hours
- type: numeric_shift
  id: wrong-unit
  column: amount
  multiply_by: 1000
```

## `category_shift`

A change in the mix of categories, such as one country or status suddenly dominating, or a new one appearing.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A text (`String`, `Categorical`, `Enum`), whole-number or `Boolean` column |
| `to` | required | One value the column can hold |
| `fraction` | required | Above 0, at most 1 |

- **Changes:** sets a `fraction` of the values that are neither null nor already `to` to `to`. In `String` and `Categorical` columns, `to` may be new.
- **Does not change:** nulls, rows that already hold `to`, the type, or other columns.
- **Configuration error:** the input has no rows, the column is missing or of another type, or it cannot hold `to` (including a category an `Enum` does not have). Also a column with nothing to change, because it is all null or already all `to`. For fractional numbers, use `numeric_shift`.

The one-sentence summary does not show `to`, but the scenario's settings in the report do.

```yaml
- type: category_shift
  column: status
  to: refunded
  fraction: 0.3
```

## `outliers`

A broken sensor or a mistyped amount that gives extreme values.

| Setting | Default | Limits |
|---|---|---|
| `column` | required | A number column |
| `fraction` | required | Above 0, at most 1 |
| `magnitude` | 10 | Above 0, finite |
| `direction` | `both` | `both`, `high` or `low` |

- **Changes:** sets picked values to the median plus or minus `magnitude` times 1.4826 times the median absolute deviation. With `both`, each picked value gets a random side. Only finite values strictly inside the target can be picked, so each one moves outwards.
- **Does not change:** nulls, NaN, infinity, other columns or the number of rows. See [numeric faults](#numeric-faults) for types.
- **Configuration error:** the column is missing or not numbers, has no finite values, or its median absolute deviation is zero (for example, more than half the values are the same). Also a target that does not fit the type, or no value inside the target.

```yaml
- type: outliers
  column: amount
  fraction: 0.01
  direction: high
```

## `empty_batch`

A load that delivers no rows.

This fault has no settings of its own.

- **Changes:** removes every row.
- **Does not change:** the columns and types.
- **Configuration error:** the input already has no rows.

Checks on values are skipped when the output is empty. To forbid an empty output, use [`row_count`](configuration.md#row_count) with `min: 1`.

```yaml
- type: empty_batch
```

## `truncated_batch`

A load that stops part of the way through.

| Setting | Default | Limits |
|---|---|---|
| `keep_fraction` | required | Above 0 and below 1 |

- **Changes:** keeps the first rows and removes the rest. The number kept is rounded like `fraction`.
- **Does not change:** the kept rows, their order, or the columns.
- **Configuration error:** the input has no rows, or the rounded count would keep all of them.

```yaml
- type: truncated_batch
  keep_fraction: 0.5
```
