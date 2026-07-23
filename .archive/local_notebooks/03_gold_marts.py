#!/usr/bin/env python3
"""
03 — Gold Layer: business-ready Delta marts for the Semantic Layer.

These tables are the query targets surfaced to MCP clients via:
  • Databricks Genie Space  (natural-language → SQL → Gold tables)
  • UC Functions            (reusable metric calculations)
  • Vector Search           (semantic search over metric/column descriptions)

Reads from:   catalog.schema.silver_*
Writes to:    catalog.schema.gold_*  (Delta, UC-registered)

Usage:
    make gold
    # or
    python notebooks/03_gold_marts.py

Prerequisites:
    Silver layer built (02_silver_transformations.py)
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
    is_certification_enabled,
    tag_table,
)


# ---------------------------------------------------------------------------
# Gold mart definitions
# Each entry: (target_table, description, sql_template)
# ---------------------------------------------------------------------------

GOLD_MARTS: list[tuple[str, str, str]] = [

    (
        "gold_revenue",
        """
        Order-level revenue fact table.
        One row per delivered order. Joinable by customer state/city,
        product category (via silver_order_items), and time (month/quarter).
        Core metric source for: total_revenue, aov, revenue_by_state.
        """,
        """
        CREATE OR REPLACE TABLE {gold_revenue_ref}
        USING DELTA
        COMMENT 'Olist E-Commerce — Order-level revenue facts (core metric source: total_revenue, aov, revenue_by_state)'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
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
            SUM(oi.price)                                    AS total_revenue,
            SUM(oi.freight_value)                            AS total_freight,
            SUM(oi.price + oi.freight_value)                 AS total_order_value,
            COUNT(DISTINCT oi.product_id)                    AS num_products,
            COUNT(DISTINCT oi.seller_id)                     AS num_sellers
        FROM {silver_orders_src} o
        JOIN {silver_order_items_src} oi
            ON o.order_id = oi.order_id
        JOIN {silver_customers_src} c
            ON o.customer_id = c.customer_id
        WHERE o.order_status = 'delivered'
        GROUP BY
            o.order_id, o.customer_id, o.purchase_timestamp,
            o.order_month, o.order_quarter, o.order_year,
            o.order_status, c.customer_state, c.customer_city
        """,
    ),

    (
        "gold_product_performance",
        """
        Product/category-level performance mart.
        Core metric source for: revenue_by_category, avg_price, avg_review_score.
        Joinable to silver_order_items for SKU-level detail.
        """,
        """
        CREATE OR REPLACE TABLE {gold_product_perf_ref}
        USING DELTA
        COMMENT 'Olist E-Commerce — Product and category performance (revenue_by_category, avg_price, avg_review_score)'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            oi.product_id,
            oi.product_category_name,
            COUNT(DISTINCT oi.order_id)    AS total_orders,
            COUNT(DISTINCT o.customer_id)  AS unique_customers,
            SUM(oi.price)                  AS total_revenue,
            AVG(oi.price)                  AS avg_price,
            AVG(r.review_score)            AS avg_review_score
        FROM {silver_order_items_src} oi
        JOIN {silver_orders_src} o
            ON oi.order_id = o.order_id
        LEFT JOIN {silver_reviews_src} r
            ON oi.order_id = r.order_id
        WHERE o.order_status = 'delivered'
        GROUP BY oi.product_id, oi.product_category_name
        """,
    ),

    (
        "gold_seller_performance",
        """
        Seller-level performance mart.
        Core metric source for: seller_revenue, avg_order_value, avg_delivery_days, seller_rating.
        """,
        """
        CREATE OR REPLACE TABLE {gold_seller_perf_ref}
        USING DELTA
        COMMENT 'Olist E-Commerce — Seller performance (seller_revenue, avg_order_value, avg_delivery_days, seller_rating)'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            oi.seller_id,
            s.seller_state,
            s.seller_city,
            COUNT(DISTINCT oi.order_id)    AS total_orders,
            SUM(oi.price)                  AS total_revenue,
            AVG(oi.price)                  AS avg_order_value,
            AVG(CAST(
                DATEDIFF(o.delivered_customer, o.purchase_timestamp) AS DOUBLE
            ))                             AS avg_delivery_days,
            AVG(r.review_score)            AS avg_review_score
        FROM {silver_order_items_src} oi
        JOIN {silver_orders_src} o
            ON oi.order_id = o.order_id
        JOIN {silver_sellers_src} s
            ON oi.seller_id = s.seller_id
        LEFT JOIN {silver_reviews_src} r
            ON oi.order_id = r.order_id
        WHERE o.order_status = 'delivered'
        GROUP BY oi.seller_id, s.seller_state, s.seller_city
        """,
    ),

    (
        "gold_delivery_performance",
        """
        Delivery time analysis mart.
        Core metric source for: avg_delivery_days, late_delivery_rate, shipping_vs_processing_days.
        """,
        """
        CREATE OR REPLACE TABLE {gold_delivery_ref}
        USING DELTA
        COMMENT 'Olist E-Commerce — Delivery performance (avg_delivery_days, late_delivery_rate, shipping_days, processing_days)'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            o.order_id,
            c.customer_state,
            o.order_month,
            DATEDIFF(o.delivered_customer, o.purchase_timestamp)  AS actual_delivery_days,
            DATEDIFF(o.estimated_delivery, o.purchase_timestamp)  AS expected_delivery_days,
            CASE
                WHEN o.delivered_customer <= o.estimated_delivery
                THEN 'on_time'
                ELSE 'late'
            END AS delivery_status,
            DATEDIFF(o.delivered_carrier,   o.purchase_timestamp) AS processing_days,
            DATEDIFF(o.delivered_customer,  o.delivered_carrier)  AS shipping_days
        FROM {silver_orders_src} o
        JOIN {silver_customers_src} c
            ON o.customer_id = c.customer_id
        WHERE o.order_status = 'delivered'
          AND o.delivered_customer IS NOT NULL
        """,
    ),

    (
        "gold_payment_analysis",
        """
        Payment type breakdown mart.
        Core metric source for: payment_method_distribution, avg_installments, boletos_vs_credit.
        """,
        """
        CREATE OR REPLACE TABLE {gold_payment_ref}
        USING DELTA
        COMMENT 'Olist E-Commerce — Payment analysis (payment_method_share, avg_installments, payment_value_by_type)'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.autoCompact = true,
            delta.autoOptimize.optimizeWrite = true
        )
        AS
        SELECT
            p.order_id,
            p.payment_type,
            p.payment_installments,
            p.payment_value,
            o.purchase_timestamp,
            o.order_month,
            c.customer_state
        FROM {silver_payments_src} p
        JOIN {silver_orders_src} o
            ON p.order_id = o.order_id
        JOIN {silver_customers_src} c
            ON o.customer_id = c.customer_id
        """,
    ),
]


# ---------------------------------------------------------------------------
# Ref builder
# ---------------------------------------------------------------------------


def build_refs() -> dict[str, str]:
    return {
        # Silver sources
        "silver_orders_src":      full_table("silver_orders"),
        "silver_order_items_src": full_table("silver_order_items"),
        "silver_customers_src":   full_table("silver_customers"),
        "silver_reviews_src":     full_table("silver_reviews"),
        "silver_sellers_src":     full_table("silver_sellers"),
        "silver_payments_src":    full_table("silver_payments"),
        # Gold targets
        "gold_revenue_ref":       full_table("gold_revenue"),
        "gold_product_perf_ref":  full_table("gold_product_performance"),
        "gold_seller_perf_ref":   full_table("gold_seller_performance"),
        "gold_delivery_ref":      full_table("gold_delivery_performance"),
        "gold_payment_ref":       full_table("gold_payment_analysis"),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    print()
    print("=" * 62)
    print("  Olist → Databricks  |  Gold Layer (Delta + Unity Catalog)")
    print("=" * 62)
    print()

    conn = get_connection()
    ensure_schema(conn)
    print(f"   `{get_catalog()}`.`{get_schema()}` — Delta format")
    print()

    refs = build_refs()

    for table_name, description, sql_template in GOLD_MARTS:
        stmt = sql_template.format(**refs)
        t0 = time.time()
        cursor = conn.cursor()
        cursor.execute(stmt)
        cursor.close()
        conn.commit()
        elapsed = time.time() - t0

        short = table_name.replace("gold_", "")
        print(f"  ✅ gold_{short:<38} ({elapsed:.1f}s)")

        # UC tags — these are what Genie Space / UC Functions / Semantic Layer read
        tag_table(conn, table_name, {
            "layer": "gold",
            "domain": "olist_ecommerce",
            "certified": "true" if is_certification_enabled() else "false",
            "access_level": "public",
            "data_quality": "production_ready",
            "table_key": short,
            "semantic_layer": "true",   # flag for MCP server discovery
        })

    conn.close()

    print()
    print("=" * 62)
    print("  🎉 Gold layer complete — 5 Delta marts in Unity Catalog")
    print("=" * 62)
    print()
    print("  Gold tables are now discoverable by:")
    print()
    print("  ┌─────────────────────────────────────────────────────────┐")
    print("  │  Databricks Genie Space                                  │")
    print("  │    Natural-language → SQL → gold_* tables               │")
    print("  │    Reads UC descriptions and certified tags             │")
    print("  │                                                         │")
    print("  │  UC Functions (SQL UDFs)                                 │")
    print("  │    Wrap gold tables as reusable metric functions        │")
    print("  │    e.g. revenue_by_state(state STRING) → TABLE          │")
    print("  │                                                         │")
    print("  │  Databricks Vector Search                                │")
    print("  │    Index column descriptions for semantic search        │")
    print("  │    'Show me delivery performance in SP' → gold_delivery │")
    print("  └─────────────────────────────────────────────────────────┘")
    print()
    print("  Your MCP governance layer queries these via:")
    print("    Synonym Resolver  → maps NL terms to gold table/column names")
    print("    Metric Catalog    → maps business metrics to gold table queries")
    print("    RLS Injection     → adds customer_state filters by user role")
    print("    Certification     → only queries tables tagged 'certified=true'")
    print()
    print("  Next step:  python -m mcp_server.server   (start MCP governance server)")
    print()


if __name__ == "__main__":
    main()
