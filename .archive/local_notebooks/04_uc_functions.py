#!/usr/bin/env python3
"""
04 — Register UC Functions as governed metric APIs.

Each metric from semantic/metrics/*.yml becomes a SQL UDF registered in
Unity Catalog.  This means Claude/Cursor agents call governed, audited
metric functions — they never hit raw tables directly.

Usage:
    make uc-functions
    # or
    python notebooks/04_uc_functions.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db.databricks_client import (
    get_connection,
    get_schema,
    get_catalog,
    ensure_schema,
    tag_table,
    is_certification_enabled,
)
from engine.config_loader import load_semantic_layer

# ---------------------------------------------------------------------------
# UC Function DDL templates
# ---------------------------------------------------------------------------


def _fn_name(metric_id: str) -> str:
    """Normalise metric ID into a valid UC function name."""
    return f"fn_{metric_id}"


def _simple_metric_ddl(metric_id: str, metric: dict, catalog: str, schema: str) -> str:
    """
    Build CREATE FUNCTION DDL for a simple (sum/avg/count/ratio/percentile) metric.
    Returns the SQL string.
    """
    fn = f"`{catalog}`.`{schema}`.{_fn_name(metric_id)}"
    table = f"`{catalog}`.`{schema}`.`{metric['source_table']}`"
    expression = metric["expression"]
    group_by = metric.get("group_by", [])
    filters = metric.get("filters", [])
    description = metric.get("description", metric_id).replace("'", "\\'")

    where_parts = []
    for f in filters:
        where_parts.append(f"`{f['column']}` {f['operator']} {f['value']}")
    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    if group_by:
        gb = ", ".join(f"`{c}`" for c in group_by)
        return f"""
CREATE OR REPLACE FUNCTION {fn}
RETURNS TABLE (
    {', '.join(f'`{c}` STRING' for c in group_by)},
    metric_value DOUBLE
)
COMMENT '{description}'
RETURN
SELECT
    {', '.join(f'`{c}`' for c in group_by)},
    {expression} AS metric_value
FROM {table}
{where_clause}
GROUP BY {gb}
ORDER BY metric_value DESC
"""
    else:
        # Scalar: no group_by
        return f"""
CREATE OR REPLACE FUNCTION {fn}
RETURNS DOUBLE
COMMENT '{description}'
RETURN
SELECT {expression}
FROM {table}
{where_clause}
"""


def _derived_metric_ddl(metric_id: str, metric: dict, catalog: str, schema: str) -> str:
    """Build DDL for derived metrics (CTEs, window functions, etc.)."""
    fn = f"`{catalog}`.`{schema}`.{_fn_name(metric_id)}"
    description = metric.get("description", metric_id).replace("'", "\\'")
    raw_sql = metric["expression"]

    # Replace {catalog}.{schema} placeholders
    raw_sql = raw_sql.replace("{catalog}", f"`{catalog}`").replace("{schema}", f"`{schema}`")

    return f"""
CREATE OR REPLACE FUNCTION {fn}
RETURNS TABLE (
    metric_row STRING
)
COMMENT '{description}'
RETURN
SELECT CAST(t AS STRING) FROM (
    {raw_sql}
) t
"""


def _rank_metric_ddl(metric_id: str, metric: dict, catalog: str, schema: str) -> str:
    """Build DDL for ranked queries (top-N)."""
    fn = f"`{catalog}`.`{schema}`.{_fn_name(metric_id)}"
    description = metric.get("description", metric_id).replace("'", "\\'")
    raw_sql = metric["expression"]
    raw_sql = raw_sql.replace("{catalog}", f"`{catalog}`").replace("{schema}", f"`{schema}`")

    return f"""
CREATE OR REPLACE FUNCTION {fn}
RETURNS TABLE (
    metric_row STRING
)
COMMENT '{description}'
RETURN
SELECT CAST(t AS STRING) FROM (
    {raw_sql}
) t
"""


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_uc_functions():
    """Load metric YAMLs and register each as a UC Function."""
    catalog = get_catalog()
    schema = get_schema()

    semantic = load_semantic_layer()
    metrics = semantic["metrics"]

    print(f"\n  Catalog: {catalog}")
    print(f"  Schema:  {schema}")
    print(f"  Found {len(metrics)} metrics to register\n")

    conn = get_connection()
    ensure_schema(conn)
    cursor = conn.cursor()

    registered, skipped, errors = 0, 0, []

    for metric_id, metric_def in metrics.items():
        fn_type = metric_def.get("type", "sum")
        try:
            if metric_def.get("group_by") and fn_type not in ("derived", "rank"):
                ddl = _simple_metric_ddl(metric_id, metric_def, catalog, schema)
            elif fn_type == "derived":
                ddl = _derived_metric_ddl(metric_id, metric_def, catalog, schema)
            elif fn_type == "rank":
                ddl = _rank_metric_ddl(metric_id, metric_def, catalog, schema)
            else:
                ddl = _simple_metric_ddl(metric_id, metric_def, catalog, schema)

            t0 = time.time()
            # Databricks SQL doesn't support CREATE FUNCTION via JDBC for all types,
            # so we fall back to a VIEW when FUNCTION DDL fails.
            try:
                cursor.execute(ddl)
                print(f"  ✅ fn_{metric_id:<45} ({time.time()-t0:.1f}s)")
                registered += 1
            except Exception as fn_err:
                # Fallback: register as a VIEW instead (always works via JDBC)
                fn_name = _fn_name(metric_id)
                table = f"`{catalog}`.`{schema}`.`{metric_def['source_table']}`"
                expression = metric_def["expression"]
                group_by = metric_def.get("group_by", [])
                filters = metric_def.get("filters", [])
                description = metric_def.get("description", metric_id)

                where_parts = []
                for f in filters:
                    where_parts.append(f"`{f['column']}` {f['operator']} {f['value']}")
                where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

                if group_by:
                    gb = ", ".join(f"`{c}`" for c in group_by)
                    view_sql = f"""
CREATE OR REPLACE VIEW `{catalog}`.`{schema}`.`{fn_name}`
COMMENT '{description}'
AS SELECT
    {', '.join(f'`{c}`' for c in group_by)},
    {expression} AS metric_value
FROM {table}
{where_clause}
GROUP BY {gb}
ORDER BY metric_value DESC
"""
                else:
                    view_sql = f"""
CREATE OR REPLACE VIEW `{catalog}`.`{schema}`.`{fn_name}`
COMMENT '{description}'
AS SELECT {expression} AS metric_value
FROM {table}
{where_clause}
"""
                cursor.execute(view_sql)
                print(f"  ✅ view_{metric_id:<45} ({time.time()-t0:.1f}s)  [view fallback]")
                registered += 1

        except Exception as e:
            errors.append((metric_id, str(e)))
            print(f"  ❌ {metric_id}: {e}")

    cursor.close()
    conn.close()

    print(f"\n{'='*60}")
    print(f"  ✅ Registered {registered} UC metric views/functions")
    if errors:
        print(f"  ❌ {len(errors)} failed:")
        for mid, err in errors:
            print(f"     {mid}: {err}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    register_uc_functions()
