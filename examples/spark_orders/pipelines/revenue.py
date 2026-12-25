"""Revenue per customer: two versions. Neither reads or writes, so both can be tested anywhere."""

from pyspark.sql import DataFrame
from pyspark.sql import functions as sf


def naive_revenue(orders: DataFrame) -> DataFrame:
    """Looks right, and is right, until the source misbehaves."""
    return orders.groupBy("customer_id").agg(
        sf.count("*").alias("orders"), sf.round(sf.sum("amount"), 2).alias("revenue")
    )


def hardened_revenue(orders: DataFrame) -> DataFrame:
    """Counts each order once, and keeps orders whose customer is unknown visible."""
    return naive_revenue(
        orders.dropDuplicates(["order_id"]).fillna("unknown", subset=["customer_id"])
    )
