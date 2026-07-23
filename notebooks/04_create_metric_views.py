# Databricks notebook source
# MAGIC %md
# MAGIC # 04 — Create native Metric Views in Unity Catalog
# MAGIC
# MAGIC Databricks Metric Views (GA early 2026) are the *native* semantic
# MAGIC layer. They live inside UC, are queryable by Genie Space / UC
# MAGIC Functions MCP / Databricks SQL MCP out of the box, and enforce
# MAGIC UC-level row/column security. We do NOT duplicate their logic
# MAGIC in any local YAML — we create them here and let the custom MCP
# MAGIC server READ their metadata for badges and synonyms.
# MAGIC
# MAGIC Prerequisites: gold tables from notebook 03.

# COMMAND ----------

CATALOG = "healer1"
SCHEMA = "olist_ecommerce"
T = f"`{CATALOG}`.`{SCHEMA}`"

# COMMAND ----------

# MAGIC %md
# MAGIC ## Revenue metrics — source: gold_revenue

# COMMAND ----------

spark.sql(f"""
    CREATE METRIC VIEW IF NOT EXISTS {T}.`revenue_metrics`
    COMMENT 'Olist revenue metrics [cert=authoritative|owner=@finance]'
    AS
    SELECT
        order_month                  AS order_month,
        order_quarter              AS order_quarter,
        order_year                 AS order_year,
        customer_state             AS customer_state,
        customer_city              AS customer_city,
        SUM(total_revenue)         AS total_revenue,
        SUM(total_revenue) - SUM(total_freight) AS net_revenue,
        AVG(total_order_value)     AS avg_order_value,
        COUNT(DISTINCT order_id)   AS order_count,
        COUNT(DISTINCT customer_id) AS unique_customers
    FROM {T}.`gold_revenue`
    WHERE order_status = 'delivered'
""")

spark.sql(f"GRANT SELECT ON METRIC VIEW {T}.`revenue_metrics` TO `data-consumers`")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Delivery metrics — source: gold_delivery_perf

# COMMAND ----------

spark.sql(f"""
    CREATE METRIC VIEW IF NOT EXISTS {T}.`delivery_metrics`
    COMMENT 'Delivery and logistics metrics [cert=authoritative|owner=@operations]'
    AS
    SELECT
        customer_state             AS customer_state,
        order_month                AS order_month,
        order_quarter              AS order_quarter,
        AVG(actual_delivery_days)  AS avg_delivery_days,
        SUM(CASE WHEN delivery_status = 'late' THEN 1 ELSE 0 END) * 100.0
            / COUNT(*)             AS late_delivery_rate,
        AVG(shipping_days)         AS avg_shipping_days,
        AVG(processing_days)       AS avg_processing_days
    FROM {T}.`gold_delivery_perf`
    GROUP BY customer_state, order_month, order_quarter
""")

spark.sql(f"GRANT SELECT ON METRIC VIEW {T}.`delivery_metrics` TO `data-consumers`")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Seller + customer metrics

# COMMAND ----------

spark.sql(f"""
    CREATE METRIC VIEW IF NOT EXISTS {T}.`seller_metrics`
    COMMENT 'Seller performance metrics [cert=estimated|owner=@marketplace]'
    AS
    SELECT
        seller_state               AS seller_state,
        seller_city                AS seller_city,
        SUM(total_revenue)         AS seller_revenue,
        AVG(avg_review_score)      AS seller_review_score,
        AVG(avg_delivery_days)     AS avg_delivery_days,
        COUNT(DISTINCT product_id) AS unique_products_sold
    FROM {T}.`gold_seller_perf`
    GROUP BY seller_state, seller_city
""")

spark.sql(f"""
    CREATE METRIC VIEW IF NOT EXISTS {T}.`customer_metrics`
    COMMENT 'Customer acquisition and geography [cert=authoritative|owner=@analytics]'
    AS
    SELECT
        customer_state             AS customer_state,
        order_month                AS order_month,
        order_year                 AS order_year,
        COUNT(DISTINCT customer_id) AS unique_customers,
        COUNT(DISTINCT order_id)    AS order_count,
        AVG(num_products)           AS avg_items_per_order
    FROM {T}.`gold_revenue`
    GROUP BY customer_state, order_month, order_year
""")

for mv in ("seller_metrics", "customer_metrics"):
    spark.sql(f"GRANT SELECT ON METRIC VIEW {T}.`{mv}` TO `data-consumers`")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Verify

# COMMAND ----------

display(spark.sql(f"""
    SELECT metric_view_name, comment
    FROM `{CATALOG}`.`information_schema`.`metric_views`
    WHERE table_schema = '{SCHEMA}'
    ORDER BY metric_view_name
"""))

print("Next: notebook 05 to register UC Functions that wrap these Metric Views.")
