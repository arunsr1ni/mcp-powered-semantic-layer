"""
MCP resources — static, addressable documents that give MCP clients the
shape of the semantic layer without having to run a query. These are
the "table of contents" and "index" that Genie Code, Cursor, and Agent
Bricks pull on startup to orient themselves.

Three resources defined per Section 8:
  schema://olist       — tables → columns → freshness → relationships
  catalog://metrics    — JSON-LD metric catalog (Schema.org Property)
  lineage://{metric}   — mermaid diagram from system.information_schema
"""

import json
import os

from src._mcp import mcp
from src import gen_client
from src import synonym_resolver as syn
from src.certification import extract_badge_from_comment
from src.gen_client import _NotConfigured

_NotReady = (NotImplementedError, _NotConfigured)


@mcp.resource("schema://olist")
def schema_overview() -> str:
    """
    Markdown document: every gold table, its columns, last refresh
    timestamp, and ER relationships (orders → items → products).
    """
    try:
        tables = gen_client.list_gold_tables()
    except _NotReady:
        tables = []
    if not tables:
        return (
            "# Olist Semantic Layer — schema\n\n"
            "_No gold tables found._\n"
            "Run `make build-gold` to populate them."
        )

    lines = ["# Olist Semantic Layer — Schema", ""]
    lines.append("## Bronze → Silver → Gold (medallion)")
    lines.append(
        "```mermaid\n"
        "graph LR\n"
        "  bronze_orders --> silver_orders --> gold_revenue\n"
        "  bronze_order_items --> silver_order_items --> gold_revenue\n"
        "  bronze_order_items --> silver_order_items --> gold_product_perf\n"
        "  bronze_products --> silver_order_items\n"
        "  bronze_sellers --> gold_seller_perf\n"
        "  bronze_customers --> silver_customers --> gold_revenue\n"
        "  bronze_order_reviews --> silver_reviews --> gold_seller_perf\n"
        "  silver_orders --> gold_delivery_perf\n"
        "```"
    )
    lines.append("")
    lines.append("## Gold tables")
    for t in tables:
        lines.append(f"### `{t['name']}`\n> {(t.get('comment') or '_no comment_')}")
    return "\n\n".join(lines)


@mcp.resource("catalog://metrics")
def metric_catalog() -> str:
    """
    JSON-LD (Schema.org Property type) representation of every Metric
    View — machine-readable for external tools that don't speak MCP
    natively (e.g. a BI tool's semantic layer importer).
    """
    try:
        views = gen_client.list_metric_views()
    except _NotReady:
        views = []

    items = []
    for v in views:
        badge = extract_badge_from_comment(v.comment)
        measure_aliases = []
        for m in v.measures:
            canonical = f"{v.name}.{m}"
            aliases = [
                a for a, _ in syn._get()._exact.items()  # noqa: SLF001 — introspection
                if syn.resolve(a) == canonical and a != m
            ]
            if aliases:
                measure_aliases.extend(aliases)
        items.append({
            "@type": "Property",
            "name": v.name,
            "canonical_id": v.metric_view,
            "description": (v.comment or "").split("[cert=")[0].strip(),
            "owner": badge.owner or v.owner,
            "certification": badge.level,
            "measures": v.measures,
            "dimensions": v.dimensions,
            "synonyms": sorted(set(measure_aliases)),
        })

    return json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "ItemList",
            "name": f"Olist Metric Catalog ({os.getenv('DATABRICKS_SCHEMA', 'olist_ecommerce')})",
            "itemListElement": items,
        },
        indent=2,
    )


@mcp.resource("lineage://{metric_name}")
def metric_lineage(metric_name: str) -> str:
    """
    Mermaid diagram showing the metric's full upstream path from bronze
    CSV → silver → gold mart → Metric View, sourced from
    system.information_schema.table_lineage.

    Unity Catalog lineage capture (system.information_schema.table_lineage)
    is a workspace-level feature that may not be enabled everywhere —
    on workspaces where it isn't, the table itself doesn't exist and
    Databricks raises a real SQL error (TABLE_OR_VIEW_NOT_FOUND), not
    one of gen_client's _NotReady sentinels. Catch broadly here so a
    missing lineage feature degrades to a friendly message instead of
    crashing the MCP resource handler.
    """
    try:
        result = gen_client.query_raw(
            "SELECT source_table_name, target_table_name "
            "FROM system.information_schema.table_lineage "
            "WHERE target_table_name ILIKE ? "
            "LIMIT 50",
            [f"%{metric_name}%"],
        )
    except _NotReady:
        return (
            f"# Lineage for `{metric_name}`\n\n"
            "_(Lineage query not available — gen_client not configured.)_"
        )
    except Exception as e:
        return (
            f"# Lineage for `{metric_name}`\n\n"
            f"_(Lineage query not available on this workspace — "
            f"Unity Catalog lineage capture may not be enabled here. "
            f"{e.__class__.__name__}: {str(e).splitlines()[0]})_"
        )

    if not result.rows:
        return f"# Lineage for `{metric_name}`\n\n_No upstream lineage rows found._"

    edges = [
        f"  {r['source_table_name']} --> {r['target_table_name']}"
        for r in result.rows
    ]
    return (
        f"# Lineage for `{metric_name}`\n\n"
        "```mermaid\ngraph LR\n" + "\n".join(edges) + "\n```"
    )
