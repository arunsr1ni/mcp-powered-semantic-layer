# Databricks notebook source
# MAGIC %md
# MAGIC # 02 — Silver Layer: Clean, Type, and Enrich Bronze Tables
# MAGIC 
# MAGIC Reads bronze Delta tables and produces cleaned silver tables
# MAGIC with proper types, joins, and derived columns.

# COMMAND ----------

CATALOG = "healer1"
SCHEMA = "olist_ecommerce"

def silver_table(name, sql, description=""):
    """Execute a CREATE OR REPLACE TABLE AS SELECT for a silver table."""
    full_name = f"`{CATALOG}`.`{SCHEMA}`.`{name}`"
    print(f"Building {full_name}...")
    
    spark.sql(f"DROP TABLE IF EXISTS {full_name}")
    spark.sql(sql)
    
    # Add metadata
    if description:
        escaped = description.replace("'", "\\'")
        spark.sql(f"COMMENT ON TABLE {full_name} IS 'Olist E-Commerce — {escaped}'")
    
    try:
        spark.sql(f"""
            ALTER TABLE {full_name} SET TAGS (
                'layer' = 'silver',
                'domain' = 'olist_ecommerce',
                'certified' = 'true',
                'access_level' = 'public',
                'data_quality' = 'validated'
            )
        """)
    except Exception:
        pass
    
    count = spark.sql(f"SELECT COUNT(*) FROM {full_name}").collect()[0][0]
    print(f"   ✅ {count:,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver Orders

# COMMAND ----------

silver_table("silver_orders", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_orders`
    USING DELTA
    TBLPROPERTIES (
        delta.enableChangeDataFeed = true,
        delta.autoOptimize.autoCompact = true
    )
    AS
    SELECT
        order_id,
        customer_id,
        order_status,
        CAST(order_purchase_timestamp       AS TIMESTAMP) AS purchase_timestamp,
        CAST(order_approved_at              AS TIMESTAMP) AS approved_at,
        CAST(order_delivered_carrier_date   AS TIMESTAMP) AS delivered_carrier,
        CAST(order_delivered_customer_date  AS TIMESTAMP) AS delivered_customer,
        CAST(order_estimated_delivery_date  AS TIMESTAMP) AS estimated_delivery,
        DATE_TRUNC('month',   CAST(order_purchase_timestamp AS TIMESTAMP)) AS order_month,
        DATE_TRUNC('quarter', CAST(order_purchase_timestamp AS TIMESTAMP)) AS order_quarter,
        YEAR(CAST(order_purchase_timestamp AS TIMESTAMP))                   AS order_year
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_orders`
    WHERE order_status IN ('delivered', 'shipped', 'invoiced', 'processing')
""", "Clean orders with parsed timestamps and calendar dimensions")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver Order Items (enriched with product info)

# COMMAND ----------

silver_table("silver_order_items", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_order_items`
    USING DELTA
    TBLPROPERTIES (
        delta.enableChangeDataFeed = true,
        delta.autoOptimize.autoCompact = true
    )
    AS
    SELECT
        oi.order_id,
        oi.order_item_id,
        oi.product_id,
        oi.seller_id,
        CAST(oi.shipping_limit_date AS TIMESTAMP)  AS shipping_limit_date,
        CAST(oi.price         AS DOUBLE)           AS price,
        CAST(oi.freight_value AS DOUBLE)           AS freight_value,
        (CAST(oi.price AS DOUBLE) + CAST(oi.freight_value AS DOUBLE)) AS total_item_value,
        p.product_category_name,
        CAST(p.product_weight_g   AS INT)          AS product_weight_g,
        CAST(p.product_length_cm  AS INT)          AS product_length_cm,
        CAST(p.product_height_cm  AS INT)          AS product_height_cm,
        CAST(p.product_width_cm   AS INT)          AS product_width_cm
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_order_items` oi
    LEFT JOIN `{CATALOG}`.`{SCHEMA}`.`bronze_products` p
        ON oi.product_id = p.product_id
""", "Enriched order items with product category and dimensions")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Silver Customers, Reviews, Sellers, Payments

# COMMAND ----------

silver_table("silver_customers", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_customers`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        customer_id,
        customer_unique_id,
        customer_city,
        customer_state,
        customer_zip_code_prefix
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_customers`
""", "Customer locations (city, state, zip)")

silver_table("silver_reviews", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_reviews`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        review_id,
        order_id,
        CAST(review_score AS INT) AS review_score,
        review_comment_title,
        review_comment_message,
        CAST(review_creation_date    AS TIMESTAMP) AS review_created,
        CAST(review_answer_timestamp AS TIMESTAMP) AS review_answered,
        CASE
            WHEN CAST(review_score AS INT) >= 4 THEN 'positive'
            WHEN CAST(review_score AS INT) =  3 THEN 'neutral'
            ELSE 'negative'
        END AS review_sentiment
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_order_reviews`
""", "Reviews with sentiment classification")

silver_table("silver_sellers", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_sellers`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT seller_id, seller_zip_code_prefix, seller_city, seller_state
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_sellers`
""", "Seller locations")

silver_table("silver_payments", f"""
    CREATE TABLE `{CATALOG}`.`{SCHEMA}`.`silver_payments`
    USING DELTA
    TBLPROPERTIES (delta.enableChangeDataFeed = true)
    AS
    SELECT
        order_id,
        payment_sequential,
        payment_type,
        CAST(payment_installments AS INT)    AS payment_installments,
        CAST(payment_value        AS DOUBLE) AS payment_value
    FROM `{CATALOG}`.`{SCHEMA}`.`bronze_order_payments`
""", "Typed payment data")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Verify Silver Layer

# COMMAND ----------

spark.sql(f"""
    SELECT table_name, table_type
    FROM `{CATALOG}`.`information_schema`.`tables`
    WHERE table_schema = '{SCHEMA}' AND table_name LIKE 'silver_%'
    ORDER BY table_name
""").show()
