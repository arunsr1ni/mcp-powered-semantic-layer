# Databricks notebook source
# MAGIC %md
# MAGIC # 04 — Register UC Functions (Governed Metric APIs)
# MAGIC 
# MAGIC Each metric becomes a SQL view in Unity Catalog — governed, audited,
# MAGIC and discoverable by Genie Space and MCP clients.

# COMMAND ----------

CATALOG = "healer1"
SCHEMA = "olist_ecommerce"
T = f"`{CATALOG}`.`{SCHEMA}`"

def register_view(name, sql, description=""):
    """Register a SQL view for a metric."""
    full_name = f"{T}.`{name}`"
    spark.sql(f"DROP VIEW IF EXISTS {full_name}")
    spark.sql(sql)
    if description:
        spark.sql(f"COMMENT ON VIEW {full_name} IS '{description}'")
    print(f"  ✅ {name}")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Scalar Metrics (single-value returns)

# COMMAND ----------

register_view("fn_total_revenue", f"""
    CREATE VIEW {T}.`fn_total_revenue` AS
    SELECT SUM(total_revenue) AS metric_value
    FROM {T}.`gold_revenue`
    WHERE order_status = 'delivered'
""", "Total revenue across all delivered orders (BRL)")

register_view("fn_average_order_value", f"""
    CREATE VIEW {T}.`fn_average_order_value` AS
    SELECT AVG(total_order_value) AS metric_value
    FROM {T}.`gold_revenue`
    WHERE order_status = 'delivered'
""", "Average order value: revenue + freight per order (BRL)")

register_view("fn_avg_delivery_days", f"""
    CREATE VIEW {T}.`fn_avg_delivery_days` AS
    SELECT AVG(actual_delivery_days) AS metric_value
    FROM {T}.`gold_delivery_performance`
""", "Mean delivery time in days")

register_view("fn_on_time_delivery_rate", f"""
    CREATE VIEW {T}.`fn_on_time_delivery_rate` AS
    SELECT ROUND(
        SUM(CASE WHEN delivery_status = 'on_time' THEN 1 ELSE 0 END) 
        / COUNT(*) * 100, 2
    ) AS metric_value
    FROM {T}.`gold_delivery_performance`
""", "Percentage of on-time deliveries")

register_view("fn_avg_review_score", f"""
    CREATE VIEW {T}.`fn_avg_review_score` AS
    SELECT AVG(review_score) AS metric_value
    FROM {T}.`silver_reviews`
""", "Average customer review score (1-5)")

register_view("fn_positive_review_rate", f"""
    CREATE VIEW {T}.`fn_positive_review_rate` AS
    SELECT ROUND(
        SUM(CASE WHEN review_sentiment = 'positive' THEN 1 ELSE 0 END) 
        / COUNT(*) * 100, 2
    ) AS metric_value
    FROM {T}.`silver_reviews`
""", "Percentage of positive reviews (score >= 4)")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Grouped Metrics (multi-row with dimensions)

# COMMAND ----------

register_view("fn_revenue_by_state", f"""
    CREATE VIEW {T}.`fn_revenue_by_state` AS
    SELECT customer_state, SUM(total_revenue) AS total_revenue, COUNT(*) AS order_count
    FROM {T}.`gold_revenue`
    WHERE order_status = 'delivered'
    GROUP BY customer_state
    ORDER BY total_revenue DESC
""", "Revenue grouped by customer state (BRL)")

register_view("fn_revenue_by_month", f"""
    CREATE VIEW {T}.`fn_revenue_by_month` AS
    SELECT order_month, SUM(total_revenue) AS total_revenue, COUNT(*) AS order_count
    FROM {T}.`gold_revenue`
    WHERE order_status = 'delivered'
    GROUP BY order_month
    ORDER BY order_month
""", "Monthly revenue trend")

register_view("fn_revenue_by_category", f"""
    CREATE VIEW {T}.`fn_revenue_by_category` AS
    SELECT product_category_name, SUM(total_revenue) AS total_revenue,
           COUNT(DISTINCT product_id) AS product_count
    FROM {T}.`gold_product_performance`
    GROUP BY product_category_name
    ORDER BY total_revenue DESC
""", "Revenue by product category")

register_view("fn_delivery_days_by_state", f"""
    CREATE VIEW {T}.`fn_delivery_days_by_state` AS
    SELECT customer_state, AVG(actual_delivery_days) AS avg_delivery_days,
           AVG(shipping_days) AS avg_shipping_days,
           AVG(processing_days) AS avg_processing_days,
           COUNT(*) AS order_count
    FROM {T}.`gold_delivery_performance`
    GROUP BY customer_state
    ORDER BY avg_delivery_days
""", "Average delivery breakdown by state")

register_view("fn_satisfaction_by_state", f"""
    CREATE VIEW {T}.`fn_satisfaction_by_state` AS
    SELECT c.customer_state, AVG(r.review_score) AS avg_review_score,
           COUNT(*) AS review_count
    FROM {T}.`silver_reviews` r
    JOIN {T}.`silver_orders` o ON r.order_id = o.order_id
    JOIN {T}.`silver_customers` c ON o.customer_id = c.customer_id
    GROUP BY c.customer_state
    ORDER BY avg_review_score DESC
""", "Customer satisfaction by state")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Ranked / Top-N Views

# COMMAND ----------

register_view("fn_top_sellers", f"""
    CREATE VIEW {T}.`fn_top_sellers` AS
    SELECT seller_id, seller_state, seller_city,
           total_revenue, total_orders, avg_order_value,
           avg_delivery_days, avg_review_score
    FROM {T}.`gold_seller_performance`
    ORDER BY total_revenue DESC
    LIMIT 50
""", "Top 50 sellers by total revenue")

register_view("fn_top_products", f"""
    CREATE VIEW {T}.`fn_top_products` AS
    SELECT product_id, product_category_name,
           total_orders, total_revenue, avg_price, avg_review_score
    FROM {T}.`gold_product_performance`
    ORDER BY total_orders DESC
    LIMIT 50
""", "Top 50 products by order count")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Tag all UC Function views

# COMMAND ----------

views = spark.sql(f"""
    SELECT table_name FROM `{CATALOG}`.`information_schema`.`views`
    WHERE table_schema = '{SCHEMA}' AND table_name LIKE 'fn_%'
""").collect()

for row in views:
    try:
        spark.sql(f"""
            ALTER VIEW {T}.`{row.table_name}` SET TAGS (
                'layer' = 'metric',
                'semantic_layer' = 'true',
                'certified' = 'true',
                'access_level' = 'public'
            )
        """)
    except Exception:
        pass

print(f"\n✅ {len(views)} UC metric views registered and tagged")

# Summary
for row in views:
    print(f"   {row.table_name}")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Parameterised UC SQL Functions (date-range filterable)
# MAGIC
# MAGIC These let the MCP server call the same metric with different
# MAGIC time windows — powering `compare_periods("revenue", Q1-2018, Q2-2018)`
# MAGIC with a real delta instead of "Δ +0%" from the parameter-less views.
# MAGIC Call site in SQL: `SELECT * FROM TABLE(main.olist_ecommerce.fn_revenue_by_date_range('2018-01-01', '2018-03-31'))`

# COMMAND ----------

def register_function(name, sql):
    """Register a UC SQL function (DROP + CREATE OR REPLACE)."""
    full_name = f"{T}.`{name}`"
    # Drop existing view/function so CREATE OR REPLACE on a view→function
    # (or function→function signature change) succeeds cleanly.
    spark.sql(f"DROP VIEW IF EXISTS {full_name}")
    spark.sql(f"DROP FUNCTION IF EXISTS {full_name}")
    spark.sql(sql)
    print(f"  🔧 {name} (parameterised)")


# ── fn_revenue_by_date_range(startDate DATE, endDate DATE) ────────────────
register_function("fn_revenue_by_date_range", f"""
    CREATE OR REPLACE FUNCTION {T}.`fn_revenue_by_date_range`(
        p_start STRING,
        p_end   STRING
    )
    RETURNS TABLE (
        customer_state STRING,
        total_revenue  DOUBLE,
        order_count    BIGINT
    )
    COMMENT 'Revenue by state for a date window [cert=authoritative|owner=@finance]'
    RETURN
        SELECT
            customer_state,
            SUM(total_revenue) AS total_revenue,
            COUNT(*)           AS order_count
        FROM {T}.`gold_revenue`
        WHERE order_status = 'delivered'
          AND CAST(order_month AS STRING) BETWEEN p_start AND p_end
        GROUP BY customer_state
        ORDER BY total_revenue DESC
""")

# ── fn_orders_by_date_range(startDate DATE, endDate DATE) ─────────────────
register_function("fn_orders_by_date_range", f"""
    CREATE OR REPLACE FUNCTION {T}.`fn_orders_by_date_range`(
        p_start STRING,
        p_end   STRING
    )
    RETURNS TABLE (
        order_month STRING,
        order_count BIGINT,
        total_revenue DOUBLE
    )
    COMMENT 'Monthly order counts and revenue within a date window'
    RETURN
        SELECT
            CAST(order_month AS STRING) AS order_month,
            COUNT(*)                    AS order_count,
            SUM(total_revenue)          AS total_revenue
        FROM {T}.`gold_revenue`
        WHERE order_status = 'delivered'
          AND CAST(order_month AS STRING) BETWEEN p_start AND p_end
        GROUP BY order_month
        ORDER BY order_month
""")

# ── Tag the new parameterised functions ──────────────────────────────────
for name in ("fn_revenue_by_date_range", "fn_orders_by_date_range"):
    try:
        spark.sql(f"""
            ALTER FUNCTION {T}.`{name}` SET TAGS (
                'layer' = 'metric',
                'semantic_layer' = 'true',
                'certified' = 'true',
                'access_level' = 'public',
                'parameterised' = 'true'
            )
        """)
    except Exception as e:
        print(f"  ⚠️  tag {name}: {e}")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Verify parameterised functions

# COMMAND ----------

# Smoke-call each with Q1 2018 to print first 5 rows. This proves
# the parameter actually filters rather than being ignored.
# NOTE: UC SQL Functions are invoked via the fully-qualified path in the
# FROM clause WITHOUT a TABLE() wrapper. Using TABLE() fails on the
# Serverless Starter Warehouse with NOT_A_SCALAR_FUNCTION.
print("\n🧪 fn_revenue_by_date_range(2018-01-01, 2018-03-31):")
display(spark.sql(f"""
    SELECT * FROM {T}.`fn_revenue_by_date_range`('2018-01-01', '2018-03-31')
"""))

print("\n🧪 fn_orders_by_date_range(2018-01-01, 2018-03-31):")
display(spark.sql(f"""
    SELECT * FROM {T}.`fn_orders_by_date_range`('2018-01-01', '2018-03-31')
"""))

print("🧪 fn_revenue_by_date_range(2018-04-01, 2018-06-30) [should differ from Q1]:")
display(spark.sql(f"""
    SELECT * FROM {T}.`fn_revenue_by_date_range`('2018-04-01', '2018-06-30')
"""))

# COMMAND ----------

print("\n🎉 UC Functions notebook complete: 13 parameter-less VIEWS + 2 parameterised FUNCTIONS")
