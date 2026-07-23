#!/usr/bin/env python3
"""
05 — Build a Vector Search index over semantic-layer metadata.

This creates a Delta table containing descriptions, synonyms, and
column info from the semantic YAMLs, then (on a Databricks cluster)
registers it as a Vector Search index for semantic schema discovery.

The MCP server queries this index to resolve natural language like
"delivery performance in São Paulo" → gold_delivery_performance + customer_state.

Usage:
    make vector-index
    # or
    python notebooks/05_vector_search.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from db.databricks_client import (
    get_connection,
    get_schema,
    get_catalog,
    ensure_schema,
    full_table,
)
from engine.config_loader import load_semantic_layer


def build_metadata_records(semantic: dict) -> list[dict]:
    """
    Flatten semantic YAMLs into one record per (table, column/metric)
    for vector search indexing.
    """
    records = []

    # ── Model columns ─────────────────────────────────────
    for model_id, model_def in semantic.get("models", {}).items():
        table_name = model_def.get("uc_table", model_id)
        model_desc = model_def.get("description", "")

        # Table-level record
        records.append({
            "id": f"table__{table_name}",
            "type": "table",
            "table_name": table_name,
            "name": model_id,
            "description": model_desc,
            "synonyms": "",
            "category": "",
            "layer": model_def.get("layer", "gold"),
            "is_measure": False,
            "is_dimension": False,
        })

        for col_name, col_def in model_def.get("columns", {}).items():
            syns = col_def.get("synonyms", [])
            records.append({
                "id": f"column__{table_name}__{col_name}",
                "type": "column",
                "table_name": table_name,
                "name": col_name,
                "description": col_def.get("description", ""),
                "synonyms": ", ".join(syns) if syns else "",
                "category": "",
                "layer": model_def.get("layer", "gold"),
                "is_measure": col_def.get("measure", False),
                "is_dimension": col_def.get("dimensions", False),
            })

    # ── Metrics ───────────────────────────────────────────
    for metric_id, metric_def in semantic.get("metrics", {}).items():
        table_name = metric_def.get("source_table", "")
        syns = metric_def.get("synonyms", [])

        records.append({
            "id": f"metric__{metric_id}",
            "type": "metric",
            "table_name": table_name,
            "name": metric_id,
            "description": metric_def.get("description", ""),
            "synonyms": ", ".join(syns) if syns else "",
            "category": metric_def.get("category", ""),
            "layer": "metric",
            "is_measure": True,
            "is_dimension": False,
        })

    # ── Synonym entries (table-level from synonyms.yml) ──
    for pattern, target_table in semantic.get("table_synonyms", {}).items():
        records.append({
            "id": f"synonym__{pattern}",
            "type": "table_synonym",
            "table_name": target_table,
            "name": pattern,
            "description": f"Natural language alias for {target_table}",
            "synonyms": pattern,
            "category": "",
            "layer": "gold",
            "is_measure": False,
            "is_dimension": False,
        })

    # ── Value synonyms ────────────────────────────────────
    for pattern, value in semantic.get("value_synonyms", {}).items():
        records.append({
            "id": f"value__{pattern}",
            "type": "value_synonym",
            "table_name": "",
            "name": str(value),
            "description": f"'{pattern}' maps to value '{value}'",
            "synonyms": pattern,
            "category": "",
            "layer": "",
            "is_measure": False,
            "is_dimension": False,
        })

    return records


def create_metadata_table(conn, catalog: str, schema: str, records: list[dict]):
    """Create a Delta table with all semantic metadata records."""
    table_ref = full_table("_semantic_metadata")

    df = pd.DataFrame(records)
    # Ensure correct types
    df["is_measure"] = df["is_measure"].astype(bool)
    df["is_dimension"] = df["is_dimension"].astype(bool)

    cursor = conn.cursor()

    cursor.execute(f"DROP TABLE IF EXISTS {table_ref}")
    cursor.execute(f"""
        CREATE TABLE {table_ref} (
            id            STRING,
            type          STRING,
            table_name    STRING,
            name          STRING,
            description   STRING,
            synonyms      STRING,
            category      STRING,
            layer         STRING,
            is_measure    BOOLEAN,
            is_dimension  BOOLEAN
        )
        USING DELTA
        COMMENT 'Semantic layer metadata — indexed by Vector Search for NL→table/column resolution'
        TBLPROPERTIES (
            delta.enableChangeDataFeed = true,
            delta.autoOptimize.optimizeWrite = true
        )
    """)
    conn.commit()

    # Insert records in batches
    placeholders = ", ".join(["%s"] * len(df.columns))
    col_names = ", ".join(f"`{c}`" for c in df.columns)
    insert_sql = f"INSERT INTO {table_ref} ({col_names}) VALUES ({placeholders})"

    rows = [
        tuple(None if pd.isna(x) else x for x in row)
        for row in df.values
    ]

    batch_size = 500
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        cursor.executemany(insert_sql, batch)
        conn.commit()

    cursor.close()
    print(f"  ✅ {len(records)} metadata records → {table_ref}")
    return table_ref


def create_vector_search_index(conn, table_ref: str, catalog: str, schema: str):
    """
    Register a Vector Search index on the metadata table.

    This requires a Databricks cluster with Vector Search enabled.
    On SQL Warehouse, we create the DDL but note the cluster requirement.
    """
    index_name = f"`{catalog}`.`{schema}`._semantic_metadata_vs_index`"
    endpoint_name = "semantic_layer_vs_endpoint"

    vs_ddl = f"""
    -- This creates a Vector Search index on the metadata table.
    -- Requires a Vector Search endpoint named '{endpoint_name}'.
    -- Run this on a Databricks cluster with Vector Search enabled.

    -- CREATE VECTOR INDEX IF NOT EXISTS vs_semantic_metadata
    -- ON {table_ref}
    -- COLUMNS (description, synonyms, name)
    -- SYNC;
    """

    # Try the newer ALTER TABLE ... CREATE VECTOR INDEX syntax
    try:
        cursor = conn.cursor()
        cursor.execute(f"""
            ALTER TABLE {table_ref}
            ADD CONSTRAINT pk_semantic_metadata PRIMARY KEY (id)
        """)
        conn.commit()
        cursor.close()
        print(f"  ✅ Primary key added for Vector Search compatibility")
    except Exception as e:
        print(f"  ⚠️  Could not add PK (may already exist): {e}")

    print(f"\n  ┌─────────────────────────────────────────────────┐")
    print(f"  │  Vector Search Index Setup                      │")
    print(f"  │                                                 │")
    print(f"  │  The metadata table is ready.  To create the    │")
    print(f"  │  Vector Search index, run in a Databricks       │")
    print(f"  │  notebook with a cluster:                       │")
    print(f"  │                                                 │")
    print(f"  │  from databricks.vector_search.client import     │")
    print(f"  │      VectorSearchClient                         │")
    print(f"  │                                                 │")
    print(f"  │  vsc = VectorSearchClient()                     │")
    print(f"  │  vsc.create_delta_sync_index(                   │")
    print(f'  │      endpoint_name="{endpoint_name}",        │')
    print(f'  │      index_name="{catalog}.{schema}            │')
    print(f'  │          .vs_semantic_metadata",               │')
    print(f'  │      source_table_name="{catalog}.{schema}     │')
    print(f'  │          ._semantic_metadata",                 │')
    print(f'  │      primary_key="id",                          │')
    print(f'  │      embedding_dimension=768,                   │')
    print(f'  │      embedding_source_column="description"      │')
    print(f"  │  )                                              │")
    print(f"  └─────────────────────────────────────────────────┘")


def main():
    print(f"\n{'='*60}")
    print(f"  Semantic Metadata → Vector Search Index")
    print(f"{'='*60}\n")

    catalog = get_catalog()
    schema = get_schema()

    semantic = load_semantic_layer()
    records = build_metadata_records(semantic)

    print(f"  Built {len(records)} metadata records from YAMLs:")
    type_counts = {}
    for r in records:
        type_counts[r["type"]] = type_counts.get(r["type"], 0) + 1
    for t, c in sorted(type_counts.items()):
        print(f"    {t}: {c}")
    print()

    conn = get_connection()
    ensure_schema(conn)

    table_ref = create_metadata_table(conn, catalog, schema, records)
    create_vector_search_index(conn, table_ref, catalog, schema)

    conn.close()

    print(f"\n{'='*60}")
    print(f"  ✅ Semantic metadata table ready")
    print(f"     {table_ref}")
    print(f"     {len(records)} records")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
