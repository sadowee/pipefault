"""A self-contained example that needs no data, network access or configuration."""

from __future__ import annotations

from pathlib import Path

from pipefault.demo.data import make_orders

_CONFIG = """\
version: 1

pipeline:
  callable: pipefault.demo.pipelines:{function}
  input: orders.parquet

run:
  seed: 42
  output_dir: runs

scenarios:
  # The source sends some orders twice.
  - type: duplicate_rows
    fraction: 0.05

  # The source stops filling in some customers.
  - type: null_spike
    columns: [customer_id]
    fraction: 0.15

assertions:
  - type: not_null
    columns: [customer_id]

  - type: unique
    columns: [customer_id]

  # Duplicated orders must not change anyone's revenue.
  - type: matches_baseline
    keys: [customer_id]
"""


def write_demo(directory: Path) -> tuple[Path, Path]:
    """Write the orders and one config per pipeline. Returns (naive, hardened) configs."""
    directory.mkdir(parents=True, exist_ok=True)
    make_orders().write_parquet(directory / "orders.parquet")
    configs = []
    for name in ("naive", "hardened"):
        path = directory / f"{name}.yaml"
        path.write_text(_CONFIG.format(function=f"{name}_revenue"), encoding="utf-8")
        configs.append(path)
    return configs[0], configs[1]
