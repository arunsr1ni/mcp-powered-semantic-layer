                    ┌─────────────┐     ┌──────────────┐
                    │  Claude /   │     │  Cursor /     │
                    │  ChatGPT    │     │  Copilot /    │
                    │  (via MCP)  │     │  Claude Code  │
                    └──────┬──────┘     │  (Direct      │
                           │            │   Import)     │
                    │ MCP Protocol     └──────┬────────┘
                    │ (JSON-RPC)              │
                           │            │ Python import │
              ┌────────────▼──────┐          │
              │  MCP Server       │          │
              │  (Thin Adapter)   │          │
              │  src/server.py    │          │
              └────────┬──────────┘          │
                       │                     │
              ┌────────▼─────────────────────▼────────┐
              │        SHARED ENGINE PACKAGE           │
              │        (No code duplication)           │
              │                                        │
              │  engine/metric_registry.py            │
              │  engine/synonym_resolver.py           │
              │  engine/governance.py                 │
              │  engine/query_builder.py              │
              │  engine/config_loader.py              │
              └────────────────┬──────────────────────┘
                               │ Databricks SQL Connector
              ┌────────────────▼──────────────────────┐
              │        Databricks SQL Warehouse         │
              │  ┌─────────┐ ┌─────────┐ ┌──────────┐ │
              │  │Bronze   │ │Silver   │ │Gold      │ │
              │  │(raw CSV)│ │(cleaned)│ │(marts)   │ │
              │  └─────────┘ └─────────┘ └──────────┘ │
              └───────────────────────────────────────┘

Project Structure 
mcp-semantic-layer/
├── README.md
├── pyproject.toml
├── .env.example
├── Makefile                          # setup, load-data, run-server
│
├── data/
│   └── olist/                        # ← Download Kaggle CSVs here
│       ├── olist_orders_dataset.csv
│       ├── olist_order_items_dataset.csv
│       ├── olist_order_payments_dataset.csv
│       ├── olist_order_reviews_dataset.csv
│       ├── olist_products_dataset.csv
│       ├── olist_sellers_dataset.csv
│       ├── olist_customers_dataset.csv
│       └── product_category_name_translation.csv
│
├── notebooks/
│   ├── 01_load_to_databricks.ipynb   # Bronze ingestion notebook
│   ├── 02_silver_transformations.ipynb
│   └── 03_gold_marts.ipynb
│
├── semantic/
│   ├── models/
│   │   ├── orders.yml
│   │   ├── order_items.yml
│   │   ├── customers.yml
│   │   ├── products.yml
│   │   ├── sellers.yml
│   │   └── reviews.yml
│   ├── metrics/
│   │   ├── revenue.yml
│   │   ├── aov.yml
│   │   ├── delivery_performance.yml
│   │   ├── seller_performance.yml
│   │   └── customer_satisfaction.yml
│   ├── synonyms.yml
│   └── governance.yml
│
├── engine/                           # 🔑 THE SHARED ENGINE
│   ├── __init__.py                   #    Importable as a package
│   ├── metric_registry.py            #    by MCP server AND coding harness
│   ├── synonym_resolver.py
│   ├── governance.py
│   ├── query_builder.py
│   └── config_loader.py
│
├── db/
│   ├── __init__.py
│   └── databricks_client.py          # ← Databricks SQL Connector
│
├── mcp_server/                       # ← Thin MCP adapter (imports engine/)
│   ├── __init__.py
│   ├── server.py                     # FastMCP entry point
│   ├── tools.py                      # @mcp.tool() wrappers
│   ├── resources.py                  # @mcp.resource() wrappers
│   └── prompts.py                    # @mcp.prompt() templates
│
└── tests/
    ├── test_metric_registry.py
    ├── test_synonym_resolver.py
    ├── test_query_builder.py
    └── test_mcp_tools.py

Key principle: engine/ is a pure Python package with zero MCP dependencies. mcp_server/ imports from engine/ and adds MCP decorators. Your coding harness (Cursor, Claude Code) imports from engine/ directly.

We will use The Dataset: Olist Brazilian E-Commerce (Real, Free, Multi-Table)
Download: kaggle.com/datasets/olistbr/brazilian-ecommerce
This is the industry reference dataset for e-commerce analytics 
GitHub - databr...n · GitHub +1
 . ~100,000 orders from 2016–2018, 8 relational tables, CSV format.

8 Tables You Get for Free:
FILE
ROWS
WHAT IT CONTAINS
olist_orders_dataset.csv
~100K
Order status, timestamps (purchase, approval, delivery)
olist_order_items_dataset.csv
~113K
Line items: product, seller, price, freight, shipping limit
olist_order_payments_dataset.csv
~104K
Payment type, installments, value per order
olist_order_reviews_dataset.csv
~100K
Review scores (1-5), comments, timestamps
olist_products_dataset.csv
~33K
Product category, dimensions, weight
olist_sellers_dataset.csv
~3K
Seller location (city, state, zipcode)
olist_customers_dataset.csv
~100K
Customer location (city, state, zipcode)
olist_geolocation_dataset.csv
~1M
Lat/long for Brazilian zipcodes
product_category_name_translation.csv
71
Portuguese → English category mapping


Perfect for semantic layer because:

Multi-table joins (orders → items → products → sellers)
Multiple business entities (customers, orders, sellers, products)
Real revenue, payment types, delivery performance
Review scores → customer satisfaction metrics
Geographic dimensions (state, city)
Time-series (2 years of orders)

Project Structure:
mcp-semantic-layer/
├── README.md
├── pyproject.toml
├── .env.example
├── Makefile                          # setup, load-data, run-server
│
├── data/
│   └── olist/                        # ← Download Kaggle CSVs here
│       ├── olist_orders_dataset.csv
│       ├── olist_order_items_dataset.csv
│       ├── olist_order_payments_dataset.csv
│       ├── olist_order_reviews_dataset.csv
│       ├── olist_products_dataset.csv
│       ├── olist_sellers_dataset.csv
│       ├── olist_customers_dataset.csv
│       └── product_category_name_translation.csv
│
├── notebooks/
│   ├── 01_load_to_databricks.ipynb   # Bronze ingestion notebook
│   ├── 02_silver_transformations.ipynb
│   └── 03_gold_marts.ipynb
│
├── semantic/
│   ├── models/
│   │   ├── orders.yml
│   │   ├── order_items.yml
│   │   ├── customers.yml
│   │   ├── products.yml
│   │   ├── sellers.yml
│   │   └── reviews.yml
│   ├── metrics/
│   │   ├── revenue.yml
│   │   ├── aov.yml
│   │   ├── delivery_performance.yml
│   │   ├── seller_performance.yml
│   │   └── customer_satisfaction.yml
│   ├── synonyms.yml
│   └── governance.yml
│
├── engine/                           # 🔑 THE SHARED ENGINE
│   ├── __init__.py                   #    Importable as a package
│   ├── metric_registry.py            #    by MCP server AND coding harness
│   ├── synonym_resolver.py
│   ├── governance.py
│   ├── query_builder.py
│   └── config_loader.py
│
├── db/
│   ├── __init__.py
│   └── databricks_client.py          # ← Databricks SQL Connector
│
├── mcp_server/                       # ← Thin MCP adapter (imports engine/)
│   ├── __init__.py
│   ├── server.py                     # FastMCP entry point
│   ├── tools.py                      # @mcp.tool() wrappers
│   ├── resources.py                  # @mcp.resource() wrappers
│   └── prompts.py                    # @mcp.prompt() templates
│
└── tests/
    ├── test_metric_registry.py
    ├── test_synonym_resolver.py
    ├── test_query_builder.py
    └── test_mcp_tools.py


Key principle: engine/ is a pure Python package with zero MCP dependencies. mcp_server/ imports from engine/ and adds MCP decorators. Your coding harness (Cursor, Claude Code) imports from engine/ directly.


1. set databricks environment 
2. Project dependencies 
# pyproject.toml
[project]
name = "mcp-semantic-layer"
version = "0.1.0"
requires-python = ">=3.11"

dependencies = [
    "mcp[cli]>=1.27.0",
    "databricks-sql-connector>=3.6.0",
    "pyyaml>=6.0",
    "python-dotenv>=1.0",
    "pydantic>=2.0",
    "pandas>=2.0",
]

[project.optional-dependencies]
dev = ["pytest", "pytest-asyncio", "ruff"]

Load Olist Data into Databricks (Bronze Layer)
# notebooks/01_load_to_databricks.py
"""
Load Olist Brazilian E-Commerce CSVs into Databricks Bronze layer.
Run once to populate your schema.
"""
from databricks import sql
from dotenv import load_dotenv
import os, glob

load_dotenv()

def get_connection():
    return sql.connect(
        server_hostname=os.getenv("DATABRICKS_HOST"),
        http_path=os.getenv("DATABRICKS_HTTP_PATH"),
        access_token=os.getenv("DATABRICKS_TOKEN"),
    )

def load_csv_to_databricks(conn, csv_path: str, table_name: str):
    """Load a CSV into Databricks as a managed table."""
    import pandas as pd
    
    df = pd.read_csv(csv_path)
    
    # Build CREATE TABLE from DataFrame schema
    col_defs = []
    for col in df.columns:
        dtype = df[col].dtype
        if dtype == 'int64':
            sql_type = 'INT'
        elif dtype == 'float64':
            sql_type = 'DOUBLE'
        elif 'datetime' in str(dtype):
            sql_type = 'TIMESTAMP'
        else:
            sql_type = 'STRING'
        col_defs.append(f"`{col}` {sql_type}")
    
    schema = os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")
    
    cursor = conn.cursor()
    cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    cursor.execute(f"DROP TABLE IF EXISTS {schema}.bronze_{table_name}")
    cursor.execute(f"""
        CREATE TABLE {schema}.bronze_{table_name} (
            {', '.join(col_defs)}
        )
    """)
    
    # Insert rows in batches
    placeholders = ', '.join(['%s'] * len(df.columns))
    col_names = ', '.join([f'`{c}`' for c in df.columns])
    insert_sql = f"INSERT INTO {schema}.bronze_{table_name} ({col_names}) VALUES ({placeholders})"
    
    rows = [tuple(None if pd.isna(x) else x for x in row) for row in df.values]
    cursor.executemany(insert_sql, rows)
    conn.commit()
    print(f"  ✅ Loaded {len(rows)} rows → bronze_{table_name}")

if __name__ == "__main__":
    conn = get_connection()
    
    csv_mapping = {
        "olist_orders_dataset": "orders",
        "olist_order_items_dataset": "order_items",
        "olist_order_payments_dataset": "order_payments",
        "olist_order_reviews_dataset": "order_reviews",
        "olist_products_dataset": "products",
        "olist_sellers_dataset": "sellers",
        "olist_customers_dataset": "customers",
    }
    
    for csv_name, table_name in csv_mapping.items():
        path = f"data/olist/{csv_name}.csv"
        if os.path.exists(path):
            print(f"Loading {csv_name}...")
            load_csv_to_databricks(conn, path, table_name)
        else:
            print(f"  ⚠️  Missing: {path}")
    
    conn.close()
    print("\n🎉 Bronze layer loaded!")

Step 1.4 — Silver/Gold Transformations (Databricks SQL)

# notebooks/02_silver_transformations.py
"""
Silver layer: clean, type, standardize Bronze tables.
Run via Databricks SQL Warehouse.
"""
from databricks import sql
from dotenv import load_dotenv
import os

load_dotenv()

SILVER_SQLS = [
    # Silver orders — parse timestamps, filter valid statuses
    """
    CREATE OR REPLACE TABLE {schema}.silver_orders AS
    SELECT
        order_id,
        customer_id,
        order_status,
        CAST(order_purchase_timestamp AS TIMESTAMP) AS purchase_timestamp,
        CAST(order_approved_at AS TIMESTAMP) AS approved_at,
        CAST(order_delivered_carrier_date AS TIMESTAMP) AS delivered_carrier,
        CAST(order_delivered_customer_date AS TIMESTAMP) AS delivered_customer,
        CAST(order_estimated_delivery_date AS TIMESTAMP) AS estimated_delivery,
        DATE_TRUNC('month', CAST(order_purchase_timestamp AS TIMESTAMP)) AS order_month,
        DATE_TRUNC('quarter', CAST(order_purchase_timestamp AS TIMESTAMP)) AS order_quarter,
        YEAR(CAST(order_purchase_timestamp AS TIMESTAMP)) AS order_year
    FROM {schema}.bronze_orders
    WHERE order_status IN ('delivered', 'shipped', 'invoiced', 'processing')
    """,

    # Silver order items — join with products for enriched view
    """
    CREATE OR REPLACE TABLE {schema}.silver_order_items AS
    SELECT
        oi.order_id,
        oi.order_item_id,
        oi.product_id,
        oi.seller_id,
        CAST(oi.shipping_limit_date AS TIMESTAMP) AS shipping_limit_date,
        CAST(oi.price AS DOUBLE) AS price,
        CAST(oi.freight_value AS DOUBLE) AS freight_value,
        (CAST(oi.price AS DOUBLE) + CAST(oi.freight_value AS DOUBLE)) AS total_item_value,
        p.product_category_name,
        CAST(p.product_weight_g AS INT) AS product_weight_g,
        CAST(p.product_length_cm AS INT) AS product_length_cm
    FROM {schema}.bronze_order_items oi
    LEFT JOIN {schema}.bronze_products p ON oi.product_id = p.product_id
    """,

    # Silver customers — enrich with geolocation
    """
    CREATE OR REPLACE TABLE {schema}.silver_customers AS
    SELECT
        c.customer_id,
        c.customer_unique_id,
        c.customer_city,
        c.customer_state,
        c.customer_zip_code_prefix
    FROM {schema}.bronze_customers c
    """,

    # Silver reviews — parse and score
    """
    CREATE OR REPLACE TABLE {schema}.silver_reviews AS
    SELECT
        review_id,
        order_id,
        CAST(review_score AS INT) AS review_score,
        review_comment_title,
        review_comment_message,
        CAST(review_creation_date AS TIMESTAMP) AS review_created,
        CAST(review_answer_timestamp AS TIMESTAMP) AS review_answered,
        CASE 
            WHEN CAST(review_score AS INT) >= 4 THEN 'positive'
            WHEN CAST(review_score AS INT) = 3 THEN 'neutral'
            ELSE 'negative'
        END AS review_sentiment
    FROM {schema}.bronze_order_reviews
    """,
]

def run_transformations():
    conn = sql.connect(
        server_hostname=os.getenv("DATABRICKS_HOST"),
        http_path=os.getenv("DATABRICKS_HTTP_PATH"),
        access_token=os.getenv("DATABRICKS_TOKEN"),
    )
    schema = os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")
    
    cursor = conn.cursor()
    for i, sql_template in enumerate(SILVER_SQLS):
        table_name = sql_template.split("silver_")[1].split(" AS")[0]
        print(f"  Building silver_{table_name}...")
        cursor.execute(sql_template.format(schema=schema))
    
    conn.commit()
    conn.close()
    print("✅ Silver layer complete!")

if __name__ == "__main__":
    run_transformations()

# notebooks/03_gold_marts.py
"""
Gold layer: business-ready marts for semantic layer queries.
"""

GOLD_SQLS = [
    # Gold: Revenue mart — the main fact table
    """
    CREATE OR REPLACE TABLE {schema}.gold_revenue AS
    SELECT
        o.order_id,
        o.customer_id,
        o.purchase_timestamp,
        o.order_month,
        o.order_quarter,
        o.order_year,
        o.order_status,
        c.customer_state,
        c.customer_city,
        SUM(oi.price) AS total_revenue,
        SUM(oi.freight_value) AS total_freight,
        SUM(oi.price + oi.freight_value) AS total_order_value,
        COUNT(DISTINCT oi.product_id) AS num_products,
        COUNT(DISTINCT oi.seller_id) AS num_sellers
    FROM {schema}.silver_orders o
    JOIN {schema}.silver_order_items oi ON o.order_id = oi.order_id
    JOIN {schema}.silver_customers c ON o.customer_id = c.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY o.order_id, o.customer_id, o.purchase_timestamp,
             o.order_month, o.order_quarter, o.order_year,
             o.order_status, c.customer_state, c.customer_city
    """,

    # Gold: Product performance mart
    """
    CREATE OR REPLACE TABLE {schema}.gold_product_performance AS
    SELECT
        oi.product_id,
        oi.product_category_name,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        COUNT(DISTINCT o.customer_id) AS unique_customers,
        SUM(oi.price) AS total_revenue,
        AVG(oi.price) AS avg_price,
        AVG(r.review_score) AS avg_review_score
    FROM {schema}.silver_order_items oi
    JOIN {schema}.silver_orders o ON oi.order_id = o.order_id
    LEFT JOIN {schema}.silver_reviews r ON oi.order_id = r.order_id
    WHERE o.order_status = 'delivered'
    GROUP BY oi.product_id, oi.product_category_name
    """,

    # Gold: Seller performance mart  
    """
    CREATE OR REPLACE TABLE {schema}.gold_seller_performance AS
    SELECT
        oi.seller_id,
        s.seller_state,
        s.seller_city,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        SUM(oi.price) AS total_revenue,
        AVG(oi.price) AS avg_order_value,
        AVG(CAST(DATEDIFF(o.delivered_customer, o.purchase_timestamp) AS DOUBLE)) 
            AS avg_delivery_days,
        AVG(r.review_score) AS avg_review_score
    FROM {schema}.silver_order_items oi
    JOIN {schema}.silver_orders o ON oi.order_id = o.order_id
    JOIN {schema}.bronze_sellers s ON oi.seller_id = s.seller_id
    LEFT JOIN {schema}.silver_reviews r ON oi.order_id = r.order_id
    WHERE o.order_status = 'delivered'
    GROUP BY oi.seller_id, s.seller_state, s.seller_city
    """,

    # Gold: Delivery performance mart
    """
    CREATE OR REPLACE TABLE {schema}.gold_delivery_performance AS
    SELECT
        o.order_id,
        o.customer_state,
        o.order_month,
        DATEDIFF(o.delivered_customer, o.purchase_timestamp) AS actual_delivery_days,
        DATEDIFF(o.estimated_delivery, o.purchase_timestamp) AS expected_delivery_days,
        CASE WHEN o.delivered_customer <= o.estimated_delivery 
             THEN 'on_time' ELSE 'late' END AS delivery_status,
        DATEDIFF(o.delivered_customer, o.delivered_carrier) AS shipping_days,
        DATEDIFF(o.delivered_carrier, o.purchase_timestamp) AS processing_days
    FROM {schema}.silver_orders o
    WHERE o.order_status = 'delivered'
      AND o.delivered_customer IS NOT NULL
    """,
]

