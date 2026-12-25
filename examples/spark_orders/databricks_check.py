# Databricks notebook source
# Checks that the example gives the right results in Databricks. Choose "Run all".
# The data is made up. It writes one table, pipefault_check, and deletes it at the end.

import sys

from pipelines.revenue import hardened_revenue, naive_revenue

# COMMAND ----------

# 500 orders from 40 customers. 10 orders have no customer, and 25 others arrive twice.
orders = [
    (f"order-{i}", None if i % 50 == 7 else f"customer-{i % 40}", float(10 + i % 90))
    for i in range(500)
]
twice = orders + orders[::20]


def frame(rows):
    return spark.createDataFrame(rows, "order_id string, customer_id string, amount double")


def by_customer(result):
    return {row["customer_id"]: (row["orders"], row["revenue"]) for row in result.collect()}


def without_spark(rows, no_customer=None):
    """The right answer, worked out in plain Python."""
    totals = {}
    for _, customer, amount in rows:
        count, revenue = totals.get(customer or no_customer, (0, 0.0))
        totals[customer or no_customer] = (count + 1, revenue + amount)
    return totals


# COMMAND ----------

right = without_spark(orders, no_customer="unknown")
try:
    hardened_revenue(frame(twice)).write.mode("overwrite").saveAsTable("pipefault_check")
    saved = by_customer(spark.read.table("pipefault_check"))
finally:
    spark.sql("DROP TABLE IF EXISTS pipefault_check")

checks = {
    "hardened, clean orders": by_customer(hardened_revenue(frame(orders))) == right,
    "hardened, repeated orders": by_customer(hardened_revenue(frame(twice))) == right,
    "hardened, saved to a table": saved == right,
    "naive, clean orders": by_customer(naive_revenue(frame(orders))) == without_spark(orders),
    "naive, counts repeated orders twice": by_customer(naive_revenue(frame(twice)))
    == without_spark(twice),
}

print(f"Spark {spark.version}, Python {sys.version.split()[0]}")
for name, passed in checks.items():
    print("pass" if passed else "FAIL", name)
assert all(checks.values()), "some checks failed"
print(f"All {len(checks)} checks passed")
