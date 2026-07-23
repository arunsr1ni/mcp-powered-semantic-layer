#!/usr/bin/env python3
"""
01 — Load Olist Brazilian E-Commerce CSVs into Databricks (Bronze Delta layer).

Targets Unity Catalog: catalog.schema.bronze_*  (3-level namespace)
Format: Delta (required for UC governance, Genie Space, UC Functions)

Usage:
    make load-data
    # or
    python notebooks/01_load_to_databricks.py

Prerequisites:
    1. cp .env.example .env  → fill in Databricks credentials + UC catalog
    2. Download Olist CSVs from Kaggle into data/olist/
       https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
"""

import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db.databricks_client import (
    ensure_schema,
    full_table,
    get_catalog,
    get_schema,
    get_connection,
    get_storage_location,
    get_table_comment,
    is_certification_enabled,
    tag_table,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "olist"

# Maps CSV filename (no .csv) → (table_short_name, human description)
CSV_TABLE_MAP = {
    "olist_orders_dataset":              ("orders",               "Order status and delivery timestamps"),
    "olist_order_items_dataset":         ("order_items",          "Line items: product, seller, price, freight"),
    "olist_order_payments_dataset":      ("order_payments",       "Payment method, installments, and value per order"),
    "olist_order_reviews_dataset":       ("order_reviews",        "Customer review scores and comments"),
    "olist_products_dataset":            ("products",             "Product category, dimensions, and weight"),
    "olist_sellers_dataset":             ("sellers",              "Seller location (city, state, zipcode)"),
    "olist_customers_dataset":           ("customers",            "Customer location (city, state, zipcode)"),
    "product_category_name_translation": ("category_translation", "Portuguese→English product category mapping"),
}

# Explicit column-type overrides (pandas often mis-infers these)
SCHEMA_OVERRIDES = {
    "order_payments": {"payment_installments": "INT", "payment_value": "DOUBLE"},
    "order_reviews":  {"review_score": "INT"},
    "products": {
        "product_weight_g": "INT",
        "product_length_cm": "INT",
        "product_height_cm": "INT",
        "product_width_cm": "INT",
    },
}

BATCH_SIZE = 5_000


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def pandas_dtype_to_sql(dtype) -> str:
    """Map pandas dtype to a Databricks Delta-column SQL type."""
    dtype_str = str(dtype)
    if dtype_str == "int64":   return "INT"
    if dtype_str == "float64": return "DOUBLE"
    if "datetime" in dtype_str: return "TIMESTAMP"
    if dtype_str == "bool":    return "BOOLEAN"
    return "STRING"


def build_column_defs(df: pd.DataFrame, table_name: str) -> str:
    """Build DDL column definition list for a Delta table."""
    overrides = SCHEMA_OVERRIDES.get(table_name, {})
    parts = []
    for col in df.columns:
        sql_type = overrides.get(col, pandas_dtype_to_sql(df[col].dtype))
        parts.append(f"`{col}` {sql_type}")
    return ", ".join(parts)


def clean_row(row: tuple) -> tuple:
    """Replace NaN / NaT with None for SQL NULL compatibility."""
    return tuple(
        None if (pd.isna(val) if not isinstance(val, str) else False) else val
        for val in row
    )


def delta_options_clause() -> str:
    """Build TBLPROPERTIES for Delta table metadata (UC-visible)."""
    return (
        "TBLPROPERTIES ("
        "  delta.enableChangeDataFeed = true,"   # needed for streaming / CDC
        "  delta.autoOptimize.autoCompact = true,"
        "  delta.autoOptimize.optimizeWrite = true"
        ")"
    )


# ---------------------------------------------------------------------------
# Core loader
# ---------------------------------------------------------------------------


def load_csv(conn, csv_path: Path, table_name: str, description: str) -> int:
    """
    Read a CSV and write it as a Delta table in Unity Catalog.

    Steps:
    1. DROP TABLE IF EXISTS (replace, not append)
    2. CREATE TABLE … USING DELTA  (registered in UC)
    3. Batched INSERT INTO
    4. Apply UC tags for governance / Genie Space discovery
    """
    bronze_table = full_table(f"bronze_{table_name}")
    storage = get_storage_location()
    location_clause = f"LOCATION '{storage.rstrip('/')}/bronze_{table_name}'" if storage else ""

    df = pd.read_csv(csv_path)
    row_count = len(df)

    # ── DDL ──────────────────────────────────────────────────────────────
    cursor = conn.cursor()
    cursor.execute(f"DROP TABLE IF EXISTS {bronze_table}")

    create_stmt = f"""
        CREATE TABLE {bronze_table} (
            {build_column_defs(df, table_name)}
        )
        USING DELTA
        {get_table_comment(f"bronze_{table_name}", description)}
        {location_clause}
        {delta_options_clause()}
    """
    cursor.execute(create_stmt)
    cursor.close()

    # ── DML — batched inserts ─────────────────────────────────────────────
    col_names = ", ".join(f"`{c}`" for c in df.columns)
    placeholders = ", ".join(["%s"] * len(df.columns))
    insert_sql = f"INSERT INTO {bronze_table} ({col_names}) VALUES ({placeholders})"

    rows = [clean_row(tuple(r)) for r in df.values]

    cursor = conn.cursor()
    for i in range(0, len(rows), BATCH_SIZE):
        batch = rows[i : i + BATCH_SIZE]
        cursor.executemany(insert_sql, batch)
        conn.commit()
        pct = min(100, int((i + len(batch)) / len(rows) * 100))
        print(f"    ↗ {i + len(batch):,}/{len(rows):,} rows ({pct}%)", end="\r")
    cursor.close()
    print()

    # ── UC Tags (for Certification Engine + Genie Space + RLS) ─────────────
    tag_table(conn, f"bronze_{table_name}", {
        "layer": "bronze",
        "domain": "olist_ecommerce",
        "source": "kaggle_csv",
        "certified": "true" if is_certification_enabled() else "false",
        "access_level": "public",
        "table_key": table_name,
    })

    return row_count


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    print()
    print("=" * 62)
    print("  Olist → Databricks  |  Bronze Layer (Delta + Unity Catalog)")
    print("=" * 62)
    print()

    if not DATA_DIR.exists():
        print(f"❌ Data directory not found: {DATA_DIR}")
        print("   Download the Olist dataset from Kaggle:")
        print("   https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce")
        sys.exit(1)

    conn = get_connection()
    ensure_schema(conn)
    print()
    print(f"   Catalog:   `{get_catalog()}`")
    print(f"   Schema:    `{get_schema()}`")
    print(f"   Format:    Delta")
    storage = get_storage_location()
    print(f"   Storage:   {'external → ' + storage if storage else 'managed (UC handles storage)'}")
    print()

    loaded, skipped = 0, 0
    start = time.time()

    for csv_name, (table_name, description) in CSV_TABLE_MAP.items():
        csv_path = DATA_DIR / f"{csv_name}.csv"
        if not csv_path.exists():
            print(f"  ⚠️  Skipping {csv_name}.csv (not found)")
            skipped += 1
            continue

        label = f"bronze_{table_name}"
        print(f"  📦 {csv_name}.csv")
        print(f"      → {full_table(label)}")
        t0 = time.time()
        rows = load_csv(conn, csv_path, table_name, description)
        elapsed = time.time() - t0
        print(f"      ✅ {rows:,} rows in {elapsed:.1f}s")
        loaded += 1

    total_time = time.time() - start
    conn.close()

    print()
    print("=" * 62)
    print(f"  🎉 Bronze layer loaded!")
    print(f"     {loaded} Delta tables in `{get_catalog()}`.`{get_schema()}`")
    print(f"     {skipped} skipped | Total time: {total_time:.1f}s")
    print("=" * 62)
    print()
    print("  These tables are now visible in:")
    print("    • Unity Catalog Explorer")
    print("    • Databricks Genie Space (table discovery)")
    print("    • UC Functions & Vector Search")
    print()
    print("  Next step:  python notebooks/02_silver_transformations.py")


if __name__ == "__main__":
    main()
