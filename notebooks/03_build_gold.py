# Databricks notebook source
# MAGIC %md
# MAGIC # 03 — Gold Layer: Business-Ready Delta Marts
# MAGIC 
# MAGIC Creates the query-facing tables that the semantic layer exposes.
# MAGIC These are discoverable by Genie Space, UC Functions, and Vector Search.

# COMMAND ----------

CATALOG = "healer1"
SCHEMA = "olist_ecommerce"

def gold_table(name, sql, description=""):
    full_name = f"`{CATALOG}`.`{SCHEMA}`.`{name}`"
    print(f"Building {full_name}...")
    spark.sql(f"DROP TABLE IF EXISTS {full_name}")
    spark.sql(sql)
    
    if description:
        escaped = description.replace("'", "\\'")
        spark.sql(f"COMMENT ON TABLE {full_name} IS '{escaped}'")
    
    try:
        spark.sql(f"""
            ALTER TABLE {full_name} SET TAGS (
                'layer' = 'gold',
                'domain' = 'olist_ecommerce',
                'certified' = 'true',
                'access_level' = 'public',
                'semantic_layer' = 'true',
                'data_quality' = 'production_ready'
            )
        """)
    except Exception:
        pass
    
    count = spark.sql(f"SELECT COUNT(*) FROM {full_name}").collect()[0][0]
    print(f"   ✅ {count:,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: Revenue Mart

# COMMAND ----------

gold_table("gold_revenue", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`gold_revenue`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true, delta.autoOptimize.autoCompact = true)
    AS
    SELECT
        o.order_id, o.customer_id,
        o.purchase_timestamp, o.order_month, o.order_quarter, o.order_year,
        o.order_status,
        c.customer_state, c.customer_city,
        SUM(oi.price) AS total_revenue,
        SUM(oi.freight_value) AS total_freight,
        SUM(oi.price + oi.freight_value) AS total_order_value,
        COUNT(DISTINCT oi.product_id) AS num_products,
        COUNT(DISTINCT oi.seller_id) AS num_sellers
    FROM `{CATALOG}`.`{SCHEMA}`.`silver_orders` o
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_order_items` oi ON o.order_id = oi.order_id
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_customers` c ON o.customer_id = c.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY o.order_id, o.customer_id, o.purchase_timestamp,
             o.order_month, o.order_quarter, o.order_year,
             o.order_status, c.customer_state, c.customer_city
""", "Olist E-Commerce — Order-level revenue facts (core metric source: total_revenue, aov, revenue_by_state)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: Product Performance

# COMMAND ----------

gold_table("gold_product_performance", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`gold_product_performance`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        oi.product_id, oi.product_category_name,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        COUNT(DISTINCT o.customer_id) AS unique_customers,
        SUM(oi.price) AS total_revenue,
        AVG(oi.price) AS avg_price,
        AVG(r.review_score) AS avg_review_score
    FROM `{CATALOG}`.`{SCHEMA}`.`silver_order_items` oi
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_orders` o ON oi.order_id = o.order_id
    LEFT JOIN `{CATALOG}`.`{SCHEMA}`.`silver_reviews` r ON oi.order_id = r.order_id
    WHERE o.order_status = 'delivered'
    GROUP BY oi.product_id, oi.product_category_name
""", "Olist E-Commerce — Product/category performance (revenue_by_category, avg_price, avg_review_score)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: Seller Performance

# COMMAND ----------

gold_table("gold_seller_performance", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`gold_seller_performance`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        oi.seller_id, s.seller_state, s.seller_city,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        SUM(oi.price) AS total_revenue,
        AVG(oi.price) AS avg_order_value,
        AVG(CAST(DATEDIFF(o.delivered_customer, o.purchase_timestamp) AS DOUBLE)) AS avg_delivery_days,
        AVG(r.review_score) AS avg_review_score
    FROM `{CATALOG}`.`{SCHEMA}`.`silver_order_items` oi
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_orders` o ON oi.order_id = o.order_id
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_sellers` s ON oi.seller_id = s.seller_id
    LEFT JOIN `{CATALOG}`.`{SCHEMA}`.`silver_reviews` r ON oi.order_id = r.order_id
    WHERE o.order_status = 'delivered'
    GROUP BY oi.seller_id, s.seller_state, s.seller_city
""", "Olist E-Commerce — Seller performance (revenue, avg_order_value, delivery_days, rating)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold: Delivery Performance & Payment Analysis

# COMMAND ----------

gold_table("gold_delivery_performance", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`gold_delivery_performance`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        o.order_id, c.customer_state, o.order_month,
        DATEDIFF(o.delivered_customer, o.purchase_timestamp) AS actual_delivery_days,
        DATEDIFF(o.estimated_delivery, o.purchase_timestamp) AS expected_delivery_days,
        CASE WHEN o.delivered_customer <= o.estimated_delivery THEN 'on_time' ELSE 'late' END AS delivery_status,
        DATEDIFF(o.delivered_carrier, o.purchase_timestamp) AS processing_days,
        DATEDIFF(o.delivered_customer, o.delivered_carrier) AS shipping_days
    FROM `{CATALOG}`.`{SCHEMA}`.`silver_orders` o
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_customers` c ON o.customer_id = c.customer_id
    WHERE o.order_status = 'delivered' AND o.delivered_customer IS NOT NULL
""", "Olist E-Commerce — Delivery analysis (avg_delivery_days, late_rate, shipping_days)")

gold_table("gold_payment_analysis", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`gold_payment_analysis`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        p.order_id, p.payment_type, p.payment_installments, p.payment_value,
        o.purchase_timestamp, o.order_month, c.customer_state
    FROM `{CATALOG}`.`{SCHEMA}`.`silver_payments` p
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_orders` o ON p.order_id = o.order_id
    JOIN `{CATALOG}`.`{SCHEMA}`.`silver_customers` c ON o.customer_id = c.customer_id
""", "Olist E-Commerce — Payment analysis (payment_method_share, avg_installments)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Verify: All Gold Tables

# COMMAND ----------

display(spark.sql(f"""
    SELECT table_name, table_type
    FROM `{CATALOG}`.`information_schema`.`tables`
    WHERE table_schema = '{SCHEMA}' AND table_name LIKE 'gold_%'
    ORDER BY table_name
"""))

# Row-count verification
for t in ["gold_revenue", "gold_product_performance", "gold_seller_performance", 
          "gold_delivery_performance", "gold_payment_analysis"]:
    count = spark.sql(f"SELECT COUNT(*) FROM `{CATALOG}`.`{SCHEMA}`.`{t}`").collect()[0][0]
    print(f"  {t}: {count:,} rows")
