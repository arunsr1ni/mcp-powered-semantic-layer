# Databricks notebook source
# MAGIC %md
# MAGIC # 01 — Bronze Layer: Load CSVs from UC Volume into Delta Tables
# MAGIC 
# MAGIC Reads Olist CSVs from Unity Catalog Volume and writes Delta tables
# MAGIC with `bronze_` prefix in `healer1.olist_ecommerce`.

# COMMAND ----------

# Configuration
VOLUME_PATH = "/Volumes/healer1/olist_ecommerce/csv_data"
CATALOG = "healer1"
SCHEMA = "olist_ecommerce"
TABLE_PREFIX = "bronze"

# CSV file → table name mapping
CSV_TABLES = {
    "olist_orders_dataset": ("orders", "Order status and delivery timestamps"),
    "olist_order_items_dataset": ("order_items", "Line items: product, seller, price, freight"),
    "olist_order_payments_dataset": ("order_payments", "Payment method, installments, and value"),
    "olist_order_reviews_dataset": ("order_reviews", "Customer review scores and comments"),
    "olist_products_dataset": ("products", "Product category, dimensions, and weight"),
    "olist_sellers_dataset": ("sellers", "Seller location (city, state, zipcode)"),
    "olist_customers_dataset": ("customers", "Customer location (city, state, zipcode)"),
    "olist_geolocation_dataset": ("geolocation", "Lat/long for Brazilian zipcodes"),
    "product_category_name_translation": ("category_translation", "Portuguese→English category mapping"),
}

# COMMAND ----------

# MAGIC %md
# MAGIC ## Create schema and load CSVs

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{CATALOG}`.`{SCHEMA}`")
print(f"✅ Schema ready: `{CATALOG}`.`{SCHEMA}`")

# COMMAND ----------

for csv_name, (table_name, description) in CSV_TABLES.items():
    full_table = f"`{CATALOG}`.`{SCHEMA}`.`{TABLE_PREFIX}_{table_name}`"
    csv_path = f"{VOLUME_PATH}/{csv_name}.csv"
    
    print(f"\n📦 {csv_name}.csv → {full_table}")
    
    try:
        # Read CSV with schema inference.
        # multiLine=True + escape='"' are required because several Olist
        # review comments contain embedded newlines/quotes that would
        # otherwise shift columns (e.g. review_comment_message text
        # spanning multiple physical lines inside a quoted CSV field).
        df = (spark.read
            .option("multiLine", "true")
            .option("escape", '"')
            .csv(csv_path, header=True, inferSchema=True))
        
        # Write as managed Delta table with metadata
        (df.write
            .mode("overwrite")
            .option("overwriteSchema", "true")
            .format("delta")
            .saveAsTable(full_table))
        
        # Add table comment
        escaped_desc = description.replace("'", "\\'")
        spark.sql(f"COMMENT ON TABLE {full_table} IS 'Olist E-Commerce — {escaped_desc}'")
        
        # Add UC tags for governance
        spark.sql(f"""
            ALTER TABLE {full_table} SET TAGS (
                'layer' = 'bronze',
                'domain' = 'olist_ecommerce',
                'source' = 'kaggle_csv',
                'certified' = 'true',
                'access_level' = 'public'
            )
        """)
        
        row_count = spark.sql(f"SELECT COUNT(*) FROM {full_table}").collect()[0][0]
        print(f"   ✅ {row_count:,} rows loaded")
        
    except Exception as e:
        print(f"   ❌ Error: {e}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Verify Bronze Layer

# COMMAND ----------

tables = spark.sql(f"""
    SELECT table_name, table_type 
    FROM `{CATALOG}`.`information_schema`.`tables` 
    WHERE table_schema = '{SCHEMA}' 
    AND table_name LIKE 'bronze_%'
    ORDER BY table_name
""")
display(tables)
