# Databricks notebook source
# MAGIC %md
# MAGIC # 06 — Configure the Olist Business Analytics Genie Space
# MAGIC
# MAGIC Genie is Databricks' native NL→SQL coworker. This notebook creates
# MAGIC the space and attaches the gold/silver tables so agents (and this
# MAGIC notebook's own smoke test) can ask natural-language questions
# MAGIC against them.
# MAGIC
# MAGIC ## API note — this replaces an earlier, incorrect draft
# MAGIC
# MAGIC An earlier version of this notebook called `w.genie.list_genie_spaces`,
# MAGIC `create_genie_space`, `attach_asset`, `add_business_definition`,
# MAGIC `add_sample_question`, and `grant_use` — **none of these methods
# MAGIC exist** in `databricks-sdk` (verified against v0.122.0). The real
# MAGIC `GenieAPI` surface is `list_spaces`, `create_space`, `get_space`,
# MAGIC `update_space`, `trash_space`, and the conversation methods
# MAGIC (`start_conversation_and_wait`, `create_message_and_wait`).
# MAGIC
# MAGIC `create_space` takes a `serialized_space` JSON string whose schema
# MAGIC is undocumented; reverse-engineered here via the API's own
# MAGIC validation error messages (each attempt narrowed the shape):
# MAGIC
# MAGIC ```
# MAGIC {
# MAGIC   "version": 2,
# MAGIC   "data_sources": {
# MAGIC     "tables": [{"identifier": "catalog.schema.table"}, ...]
# MAGIC     # NOTE: entries MUST be sorted by identifier, or the API
# MAGIC     # rejects the payload with "must be sorted by identifier".
# MAGIC   }
# MAGIC }
# MAGIC ```
# MAGIC
# MAGIC Adding curated Q&A pairs (`benchmarks.questions[]`) is possible but
# MAGIC requires a `benchmark_question.id` (32-hex UUID) and a fully-formed
# MAGIC `answer` array whose element schema wasn't fully resolved — Genie
# MAGIC answers naturally well without seeding curated pairs, so this
# MAGIC notebook skips that field and relies on the attached tables' own
# MAGIC column comments (set in notebooks 01-03) for context.

# COMMAND ----------

import json
from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
CATALOG = "healer1"
SCHEMA = "olist_ecommerce"
GENIE_SPACE_NAME = "Olist Business Analytics"

# Hardcoded to match the auto-healer workspace's Serverless Starter
# Warehouse (same convention as WAREHOUSE_ID in the other notebooks'
# DATABRICKS_HTTP_PATH). Update if the target warehouse changes.
WAREHOUSE_ID = "2c9840254c41029f"
print(f"Using warehouse_id={WAREHOUSE_ID}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Create the space (idempotent — reuse if name already exists)

# COMMAND ----------

existing = [s for s in w.genie.list_spaces().spaces or [] if s.title == GENIE_SPACE_NAME]

TABLES = sorted([
    "gold_revenue",
    "gold_product_performance",
    "gold_seller_performance",
    "gold_delivery_performance",
    "gold_payment_analysis",
    "silver_customers",
    "silver_reviews",
])
serialized_space = json.dumps({
    "version": 2,
    "data_sources": {
        "tables": [
            {"identifier": f"{CATALOG}.{SCHEMA}.{t}"} for t in TABLES
        ]
    },
})

if existing:
    genie_space_id = existing[0].space_id
    # Keep the table attachment list current on every notebook run, if
    # this runtime's SDK version supports update_space. Older Databricks
    # Serverless runtimes may ship an SDK snapshot predating this method
    # — degrade gracefully rather than failing the whole notebook.
    try:
        w.genie.update_space(space_id=genie_space_id, serialized_space=serialized_space)
        print(f"Space already exists: {genie_space_id} (tables refreshed)")
    except AttributeError:
        print(
            f"Space already exists: {genie_space_id} "
            f"(SDK on this runtime lacks update_space — reusing existing table list)"
        )
else:
    space = w.genie.create_space(
        warehouse_id=WAREHOUSE_ID,
        serialized_space=serialized_space,
        title=GENIE_SPACE_NAME,
        description="Governed NL analytics over Olist gold/silver tables",
    )
    genie_space_id = space.space_id
    print(f"Created space: {genie_space_id}")

print(f"Attached tables: {', '.join(TABLES)}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Smoke test — ask the 8 canonical sample questions
# MAGIC
# MAGIC This proves the space actually answers, not just that it exists.
# MAGIC Mirrors tests/integration/test_genie_space.py so a notebook run and
# MAGIC a pytest run agree.

# COMMAND ----------

sample_questions = [
    "What was total revenue last quarter by state?",
    "Which seller had the most revenue in 2018?",
    "What is the late delivery rate in São Paulo?",
    "Average review score by product category",
    "Compare revenue Q1 vs Q2 2018",
    "Which states have the worst average delivery time?",
    "Top 10 product categories by revenue",
    "How many unique customers purchased in 2017?",
]

for q in sample_questions:
    msg = w.genie.start_conversation_and_wait(space_id=genie_space_id, content=q)
    has_query = any(att.query for att in (msg.attachments or []))
    has_text = any(att.text for att in (msg.attachments or []))
    status_icon = "✅" if (has_query or has_text) else "⚠️"
    print(f"  {status_icon} {q}")

# COMMAND ----------

print(f"\n✅ Genie Space ready. Save this ID into .env as GENIE_SPACE_ID:")
print(f"   GENIE_SPACE_ID={genie_space_id}")
print(f"\n   MCP endpoint (managed, production path):")
print(f"   https://{w.config.host}/api/2.0/mcp/genie/{genie_space_id}")
