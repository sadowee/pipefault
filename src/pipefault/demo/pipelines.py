"""Two versions of the same transformation: revenue per customer."""

from __future__ import annotations

import polars as pl


def naive_revenue(orders: pl.DataFrame) -> pl.DataFrame:
    """Looks right, and is right, until the source misbehaves."""
    return orders.group_by("customer_id").agg(
        pl.len().alias("orders"), pl.col("amount").sum().round(2).alias("revenue")
    )


def hardened_revenue(orders: pl.DataFrame) -> pl.DataFrame:
    """Counts each order once, and keeps orders whose customer is unknown visible."""
    return naive_revenue(
        orders.unique("order_id", keep="first", maintain_order=True).with_columns(
            pl.col("customer_id").fill_null("unknown")
        )
    )
