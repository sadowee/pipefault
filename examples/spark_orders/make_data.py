"""Write orders.parquet: 500 made-up orders."""

from pathlib import Path

from pipefault.demo.data import make_orders

make_orders().write_parquet(Path(__file__).with_name("orders.parquet"))
