# Pandas design

Status: approved by the maintainer on 2026-12-26.

## Why

pipefault tests functions that take a Polars or a Spark dataframe. Many people who would use it write pandas. Today they need a wrapper, and the obvious one hides bugs: pandas keeps the column it grouped by in the index, and a plain conversion to Polars drops the index. In a trial with a revenue function and 5 repeated orders, the suite then passed. With the index kept, it failed, with a wrong revenue for 4 customers.

## Goals

- A pandas function works as it is, with the same faults, checks, reports and `init`.
- It gets the data it would get from `pd.read_parquet`.
- No part of its result is dropped without a word.

**Not goals:** hiding how pandas behaves, guessing the engine from the function, GeoPandas, Dask and other lookalikes, and dtypes backed by PyArrow as an option.

**It would be a failure if** a lost index made a broken function pass, the function could change the data of a later scenario, or an error quoted a value.

## What the user does

```bash
pip install "pipefault[pandas]"
pipefault init pipelines.orders:transform data/orders.parquet --engine pandas
```

The config then has `engine: pandas`. Without the packages, the error says how to install them, as for Spark.

## Going in

- Types are those of `pd.read_parquet`: whole numbers with blanks become `float64`, dates are Python dates, and text is `object` in pandas 2 and `str` in pandas 3.
- Every run gets its own copy.
- 128-bit whole numbers do not fit. That is a configuration error that names the column.

## Coming out

| The result has | What happens |
|---|---|
| An index with names, as after `groupby` | Its levels become columns |
| An index of whole numbers without a name | Dropped: it is a row number |
| Any other index without a name, as after `describe()` | Refused, with a hint: name the index, or drop it with `reset_index(drop=True)` |
| An index with the name of a column | Refused, with a hint: rename one of them |
| Column names in several levels, as after `agg` with a list | Refused, with a hint: give them single names |
| Column names that are not text, as after `pivot` | Turned into text. Refused if two become the same |
| Two columns with the same name | Refused |
| A Series, or anything else that is not a DataFrame | Refused. For a Series, the hint is `.to_frame()` |
| A column that Polars cannot hold, such as mixed numbers and text, or periods. Also a mix that would convert with a loss, such as dates and times | Refused, naming the column and never a value |
| NaN, NaT, `None` or `pd.NA` | Null |

"Refused" is `BadReturnError`, as in the other engines: the function is at fault, and it is never taken for a deliberate rejection.

## What users will notice

The docs say each of these:

- **Blanks turn whole numbers into decimals.** `null_spike` on a whole-number column changes its type, and `schema_matches` reports that. It is what pandas does with such data.
- **NaN counts as null,** so `not_null` finds it and `numeric_range` does not.
- **pandas drops blank keys when it groups,** unless told `dropna=False`. No blank reaches the result, but the totals are lower. `not_null` passes, and the report notes that the output differs.
- **Dates in a CSV arrive as dates.** `pd.read_csv` alone leaves them as text.
- **A column of dates, decimals, lists, or true/false with blanks counts as text once it has no values.** pandas keeps no type for it. Found while building.
- **An index saved in a Parquet file by pandas** arrives as a column.

## Approaches

| Approach | Trade-off |
|---|---|
| **An engine of its own** (chosen) | One setting, as for Spark. Two optional packages |
| Accept a pandas result from any function | The function still needs its input converted, so it solves half of it |
| Document a wrapper | No code, but each user can lose the index and never know |

pandas 2.2 or newer and PyArrow 16.1 or newer, in a `pandas` extra. PyArrow is what Polars uses to convert, and without it the conversion fails. Together they take over 200 MB, so they are not installed by default.

## Tests

- Every rule in the tables above, on pandas 2.2 and 3.
- The same suite on the same function, written for Polars and for pandas, gives the same results.
- GitHub's usual checks install the extra, with the oldest versions in the check that pins them. No new jobs.

## Left to the builder

- The wording of hints, and where the docs put them.
- Whether the example is a folder or a section in the docs.
- Released as 0.6.0. The config format gains one value, and existing configs are not affected.
