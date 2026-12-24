"""Synthetic orders. Every value is made up."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import polars as pl


def make_orders(orders: int = 500, customers: int = 40, seed: int = 7) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    first_day = date(2026, 1, 1)
    return pl.DataFrame(
        {
            "order_id": [f"order-{i:05}" for i in range(orders)],
            "customer_id": [f"customer-{i:03}" for i in rng.integers(0, customers, orders)],
            "ordered_on": [first_day + timedelta(days=int(d)) for d in rng.integers(0, 90, orders)],
            "amount": rng.gamma(shape=2.0, scale=30.0, size=orders).round(2),
        }
    )
