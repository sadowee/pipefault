"""The config that ``pipefault init`` writes."""

STARTER_CONFIG = """\
# What to break, and what must still hold afterwards.
# Edit the lines marked CHANGE, then run: pipefault run

version: 1

pipeline:
  # CHANGE: your function, as module:function. It takes and returns a Polars dataframe.
  # Imports and paths start from this file's directory.
  callable: pipelines.orders:transform
  # CHANGE: a Parquet or CSV file of test data. It is never modified.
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

assertions:
  # Checked after every scenario.
  - type: not_null
    columns: [order_id]         # CHANGE: columns of your function's output

  - type: unique
    columns: [order_id]         # CHANGE

  # Repeated or reordered rows must not change the result.
  - type: matches_baseline
    keys: [order_id]            # CHANGE: the columns that identify one output row
"""
