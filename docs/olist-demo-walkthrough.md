# Olist demo walkthrough

Step-by-step run-through for live demos or recorded videos. ~15 minutes.

## Prerequisites

- Databricks CLI v1.9+ installed
- `~/.databrickscfg` with a working `[auto-healer]` (or any) profile
- Kaggle dataset already downloaded into `data/olist/` (9 CSVs)
- Claude Desktop (or Cursor) configured to point at the Databricks App

## Phase A — deploy the bundle (2 min)

```bash
cp .env.example .env
# edit DATABRICKS_HOST, DATABRICKS_TOKEN, DATABRICKS_HTTP_PATH

databricks bundle deploy -p auto-healer
# → uploads 6 notebooks, app.yaml, src/ to workspace
# → Terraform creates the Databricks App + the pipeline job
```

## Phase B — run the pipeline (5 min, serverless)

```bash
databricks bundle run olist_pipeline -p auto-healer
```

Watch in the Databricks UI as:
- **load_bronze** loads 99,441 orders + 112K line items + 103K reviews +
  ... from the UC Volume into `bronze_*` Delta tables
- **build_silver** produces typed, filtered silver tables (~98K orders)
- **build_gold** produces the five business marts
- **create_metric_views** registers the four Metric Views in UC
- **register_uc_functions** registers deterministic UC SQL functions
- **configure_genie_space** creates the "Olist Business Analytics"
  Genie Space with the 8 sample questions + 8 business definitions

Capture the final `GENIE_SPACE_ID` from the genie notebook's output and
paste it into `.env`.

## Phase C — chat with the MCP server (8 min)

Open Claude Desktop → attach to the MCP server (Databricks App URL).

### Demo beat 1: discovery
- `list_metrics` → markdown table showing all four Metric Views, each
  with a 🟢/🟡/🔴 badge.
- `describe_metric("revenue")` → resolves to `revenue_metrics` Metric
  View, prints owner, time grains, dimensions, measures.

### Demo beat 2: simple query
- "What was total revenue?" → `query_metric("total_revenue")` →
  markdown table + badge + audit SQL block.

### Demo beat 3: synonym resolution
- "What's our AOV?" → resolves "AOV" → "avg_order_value" → queries.
- "How much is the average basket?" → same result, different alias.

### Demo beat 4: did-you-mean
- "What's our NPS?" → synonym miss → server returns the three closest
  candidates → agent picks `positive_review_rate` → re-queries.

### Demo beat 5: period-over-period
- "Compare revenue Q1 vs Q2 2018" → `compare_periods` tool fires twice,
  computes delta %, emits arrow indicator + one-line verdict.

### Demo beat 6: prompt template
- Invoke `business_review("Q2 2018")` prompt → agent runs the workflow
  described in the prompt template, querying five domains sequentially.

### Demo beat 7: governance enforcement (optional)
- Ask about an "experimental" metric in a prod-reporting framing → the
  certification hook returns a denial; the agent explains why.

## Phase D — show the audit trail

```sql
SELECT ts, actor_id, tool, args, allowed
FROM main.olist_ecommerce.mcp_audit_log
WHERE ts > current_timestamp() - INTERVAL 15 MINUTE
ORDER BY ts DESC
```

Show the hiring manager that every MCP call — regardless of which client
made it — is logged, including whether the gateway policies allowed it.

## Common questions

**Q: "Is this real Databricks or a local mock?"**
A: Real. Databricks SQL Connector, Unity Catalog, serverless compute,
Unity AI Gateway policies. The only thing running locally is the thin
custom MCP server (which could itself run as a Databricks App in prod).

**Q: "What happens if I ask in Portuguese?"**
A: Genie Space handles multilingual NL natively. The synonym resolver
also maps Portuguese category names (e.g. "cama mesa banho") to the
canonical Metric View column.

**Q: "How many LOC is this really?"**
A: ~2K LOC of custom Python. The rest is Databricks native.
