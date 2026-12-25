# Databricks notebook source
# What the notebook holds once the logic is in a module. pipefault never runs this file.

from pipelines.revenue import hardened_revenue

# COMMAND ----------

# Databricks provides `spark`. The table names are made up.
orders = spark.read.table("main.sales.orders")  # noqa: F821
hardened_revenue(orders).write.mode("overwrite").saveAsTable("main.sales.customer_revenue")
