#!/usr/bin/env python3
"""
02 — Silver Layer: clean, type, and enrich Bronze Delta tables.

Reads from:  catalog.schema.bronze_*
Writes to:   catalog.schema.silver_*  (Delta, UC-registered)

Usage:
    make silver
    # or
    python notebooks/02_silver_transformations.py

Prerequisites:
    Bronze layer loaded (01_load_to_databricks.py)
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db.databricks_client import (
    ensure_schema,
    full_table,
    get_catalog,
    get_schema,
    get_connection,
    get_table_comment,
    is_certification_enabled,
    tag_table,
)


# ---------------------------------------------------------------------------
# Silver transformations
# Each entry: (target_table_name, human_description, sql_template)
#
# Template placeholders are resolved at runtime via build_refs().
# ---------------------------------------------------------------------------

SILVER_TRANSFORMATIONS: list[tuple[str, str, str]] = [
    (
        "silver_orders",
        "Clean orders: parsed timestamps, filtered to valid statuses, calendar dimensions",
        """
        CREATE OR REPLACE TABLE {silver_orders_ref}
        USING DELTA
        COMMENT '{silver_orders_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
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
        FROM {bronze_orders_src}
        WHERE order_status IN ('delivered', 'shipped', 'invoiced', 'processing')
        """,
    ),
    (
        "silver_order_items",
        "Enriched order items: price/freight as DOUBLE, joined with product category/dimensions",
        """
        CREATE OR REPLACE TABLE {silver_order_items_ref}
        USING DELTA
        COMMENT '{silver_order_items_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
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
            (CAST(oi.price AS DOUBLE)
             + CAST(oi.freight_value AS DOUBLE))       AS total_item_value,
            p.product_category_name,
            CAST(p.product_weight_g   AS INT)          AS product_weight_g,
            CAST(p.product_length_cm  AS INT)          AS product_length_cm,
            CAST(p.product_height_cm  AS INT)          AS product_height_cm,
            CAST(p.product_width_cm   AS INT)          AS product_width_cm
        FROM {bronze_order_items_src} oi
        LEFT JOIN {bronze_products_src} p
            ON oi.product_id = p.product_id
        """,
    ),
    (
        "silver_customers",
        "Cleaned customer locations (city, state, zipcode)",
        """
        CREATE OR REPLACE TABLE {silver_customers_ref}
        USING DELTA
        COMMENT '{silver_customers_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            customer_id,
            customer_unique_id,
            customer_city,
            customer_state,
            customer_zip_code_prefix
        FROM {bronze_customers_src}
        """,
    ),
    (
        "silver_reviews",
        "Parsed reviews with sentiment classification (positive/neutral/negative)",
        """
        CREATE OR REPLACE TABLE {silver_reviews_ref}
        USING DELTA
        COMMENT '{silver_reviews_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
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
        FROM {bronze_reviews_src}
        """,
    ),
    (
        "silver_sellers",
        "Seller location data (city, state, zipcode)",
        """
        CREATE OR REPLACE TABLE {silver_sellers_ref}
        USING DELTA
        COMMENT '{silver_sellers_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            seller_id,
            seller_zip_code_prefix,
            seller_city,
            seller_state
        FROM {bronze_sellers_src}
        """,
    ),
    (
        "silver_payments",
        "Typed payment data: installments as INT, value as DOUBLE",
        """
        CREATE OR REPLACE TABLE {silver_payments_ref}
        USING DELTA
        COMMENT '{silver_payments_comment}'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            order_id,
            payment_sequential,
            payment_type,
            CAST(payment_installments AS INT)    AS payment_installments,
            CAST(payment_value        AS DOUBLE) AS payment_value
        FROM {bronze_payments_src}
        """,
    ),
]


# ---------------------------------------------------------------------------
# Ref builder
# ---------------------------------------------------------------------------


def build_refs() -> dict[str, str]:
    """Map template placeholders to fully-qualified UC table references."""
    return {
        # Bronze sources
        "bronze_orders_src":      full_table("bronze_orders"),
        "bronze_order_items_src": full_table("bronze_order_items"),
        "bronze_products_src":    full_table("bronze_products"),
        "bronze_customers_src":   full_table("bronze_customers"),
        "bronze_reviews_src":     full_table("bronze_order_reviews"),
        "bronze_sellers_src":     full_table("bronze_sellers"),
        "bronze_payments_src":    full_table("bronze_order_payments"),
        # Silver targets
        "silver_orders_ref":        full_table("silver_orders"),
        "silver_order_items_ref":   full_table("silver_order_items"),
        "silver_customers_ref":     full_table("silver_customers"),
        "silver_reviews_ref":       full_table("silver_reviews"),
        "silver_sellers_ref":       full_table("silver_sellers"),
        "silver_payments_ref":      full_table("silver_payments"),
        # Comments for Delta COMMENT clause (resolved before format())
        "silver_orders_comment":        "Clean orders with parsed timestamps and calendar dimensions",
        "silver_order_items_comment":   "Enriched order items with product category and dimensions",
        "silver_customers_comment":     "Customer locations (city, state, zip)",
        "silver_reviews_comment":       "Reviews with sentiment (positive / neutral / negative)",
        "silver_sellers_comment":       "Seller locations (city, state, zip)",
        "silver_payments_comment":      "Typed payments: installments and value",
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    print()
    print("=" * 62)
    print("  Olist → Databricks  |  Silver Layer (Delta + Unity Catalog)")
    print("=" * 62)
    print()

    conn = get_connection()
    ensure_schema(conn)
    print(f"   `{get_catalog()}`.`{get_schema()}` — Delta format")
    print()

    refs = build_refs()

    for table_name, description, sql_template in SILVER_TRANSFORMATIONS:
        stmt = sql_template.format(**refs)
        t0 = time.time()
        cursor = conn.cursor()
        cursor.execute(stmt)
        cursor.close()
        conn.commit()
        elapsed = time.time() - t0

        short = table_name.replace("silver_", "")
        print(f"  ✅ silver_{short:<22} ({elapsed:.1f}s)")

        # UC tags: layer, domain, certification, access
        tag_table(conn, table_name, {
            "layer": "silver",
            "domain": "olist_ecommerce",
            "certified": "true" if is_certification_enabled() else "false",
            "access_level": "public",
            "data_quality": "validated",
            "table_key": short,
        })

    conn.close()

    print()
    print("=" * 62)
    print("  ✅ Silver layer complete! (6 Delta tables)")
    print("=" * 62)
    print()
    print("  Silver tables enrich Bronze with:")
    print("    • Timestamps  → purchase_timestamp, order_month, order_quarter")
    print("    • Enrichment  → product_category_name joined to order_items")
    print("    • Derived     → review_sentiment, total_item_value")
    print()
    print("  Next step:  python notebooks/03_gold_marts.py")


if __name__ == "__main__":
    main()
