# Databricks notebook source
# MAGIC %md
# MAGIC # 05 — Build Semantic Metadata Table for Vector Search
# MAGIC 
# MAGIC Creates a metadata table describing all tables, columns, and metrics.
# MAGIC This table can be indexed by Databricks Vector Search for semantic schema discovery.

# COMMAND ----------

CATALOG = "healer1"
SCHEMA = "olist_ecommerce"
T = f"`{CATALOG}`.`{SCHEMA}`"

# COMMAND ----------

# MAGIC %md
# MAGIC ## Collect metadata from information_schema

# COMMAND ----------

# Collect all table metadata
tables_meta = spark.sql(f"""
    SELECT 
        t.table_name,
        t.table_type,
        COALESCE(t.comment, '') AS table_comment,
        c.column_name,
        c.data_type,
        COALESCE(c.comment, '') AS column_comment,
        c.ordinal_position
    FROM `{CATALOG}`.`information_schema`.`tables` t
    JOIN `{CATALOG}`.`information_schema`.`columns` c 
        ON t.table_name = c.table_name AND t.table_schema = c.table_schema
    WHERE t.table_schema = '{SCHEMA}'
    ORDER BY t.table_name, c.ordinal_position
""")

print(f"Found {tables_meta.count()} column-level metadata records")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Infer layer and role from table/column names

# COMMAND ----------

from pyspark.sql import functions as F

# Add derived metadata columns
metadata = (tables_meta
    .withColumn("layer", 
        F.when(F.col("table_name").startswith("bronze_"), "bronze")
         .when(F.col("table_name").startswith("silver_"), "silver")
         .when(F.col("table_name").startswith("gold_"), "gold")
         .when(F.col("table_name").startswith("fn_"), "metric")
         .otherwise("other"))
    .withColumn("entity",
        F.when(F.col("table_name").contains("order"), "orders")
         .when(F.col("table_name").contains("product"), "products")
         .when(F.col("table_name").contains("seller"), "sellers")
         .when(F.col("table_name").contains("customer"), "customers")
         .when(F.col("table_name").contains("review"), "reviews")
         .when(F.col("table_name").contains("payment"), "payments")
         .when(F.col("table_name").contains("deliver"), "delivery")
         .when(F.col("table_name").contains("revenue"), "revenue")
         .when(F.col("table_name").contains("category_translation"), "categories")
         .when(F.col("table_name").contains("geolocation"), "geolocation")
         .otherwise("other"))
    .withColumn("is_measure",
        F.col("data_type").isin(["double", "bigint", "int", "decimal"]) &
        F.col("column_name").rlike("revenue|price|value|score|cost|freight|days|count|orders|installments"))
    .withColumn("is_dimension",
        (F.col("data_type") == "string") &
        F.col("column_name").rlike("state|city|status|category|type|name|sentiment|seller_id|order_id|customer_id"))
    .withColumn("search_text",
        F.concat_ws(" ", 
            F.col("table_name"), 
            F.col("column_name"), 
            F.col("table_comment"),
            F.col("column_comment")))
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Write metadata table

# COMMAND ----------

metadata_table = f"{T}.`_semantic_metadata`"
spark.sql(f"DROP TABLE IF EXISTS {metadata_table}")

(metadata
    .select(
        F.concat(F.lit(CATALOG + "." + SCHEMA + "."), F.col("table_name"), F.lit("."), F.col("column_name")).alias("id"),
        "table_name", "column_name", "data_type", "table_comment", "column_comment",
        "layer", "entity", "is_measure", "is_dimension", "search_text"
    )
    .write
    .mode("overwrite")
    .format("delta")
    .saveAsTable(metadata_table))

# Add primary key for Vector Search compatibility
try:
    spark.sql(f"ALTER TABLE {metadata_table} ADD CONSTRAINT pk_metadata PRIMARY KEY(id)")
except Exception:
    pass

count = spark.sql(f"SELECT COUNT(*) FROM {metadata_table}").collect()[0][0]
print(f"\n✅ {count} metadata records written to {metadata_table}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Summary Statistics

# COMMAND ----------

display(spark.sql(f"""
    SELECT layer, entity, COUNT(*) as columns,
           SUM(CASE WHEN is_measure THEN 1 ELSE 0 END) as measures,
           SUM(CASE WHEN is_dimension THEN 1 ELSE 0 END) as dimensions
    FROM {metadata_table}
    GROUP BY layer, entity
    ORDER BY layer, entity
"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Vector Search Index Creation
# MAGIC 
# MAGIC To create a Vector Search index on this metadata table (requires Vector Search endpoint):
# MAGIC 
# MAGIC ```python
# MAGIC from databricks.vector_search.client import VectorSearchClient
# MAGIC 
# MAGIC vsc = VectorSearchClient()
# MAGIC vsc.create_delta_sync_index(
# MAGIC     endpoint_name="mcp_semantic_vs",
# MAGIC     index_name=f"{CATALOG}.{SCHEMA}.vs_semantic_metadata",
# MAGIC     source_table_name=f"{CATALOG}.{SCHEMA}._semantic_metadata",
# MAGIC     primary_key="id",
# MAGIC     embedding_source_column="search_text",
# MAGIC     embedding_dimension=1024
# MAGIC )
# MAGIC ```

print("\nMetadata table ready. Create Vector Search index from the Catalog Explorer or run the code above.")
