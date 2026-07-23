# Architecture FAQ — MCP Semantic Layer on Databricks

Five bullet answers explaining the design rationale for this project,
useful for a Senior Data Architect / AI role context.

## 1. Why does this project exist on top of Databricks?

Databricks ships **most** of a semantic layer natively since DAIS 2026 —
Metric Views, Genie One, Managed MCP servers, Unity AI Gateway. But three
enterprise gaps remain that vendors like AtScale charge $500K/year to fill:

- **Synonym resolution**: "AOV", "average basket", "avg order value" must
  all resolve to the same Metric View measure. Databricks does not do this.
- **Certification signals**: agents must know a metric is *authoritative*
  vs *estimated* *before* trusting it in a business decision.
- **Reusable prompt templates**: trend analysis, period-over-period, seller
  diagnosis, data-quality audit — governed analytical workflows, not
  ad-hoc questions.

This repo fills exactly those three gaps as a thin custom MCP server
deployed as a Databricks App. Everything else is native Databricks.

## 2. What's native vs what did you build?

| Native from Databricks (zero code)  | We built (the 3 gaps)                  |
|--------------------------------------|-----------------------------------------|
| Metric Views (UC-governed metrics)   | Synonym resolver (`src/synonym_resolver.py`) |
| Genie Space / Genie One              | Certification badges (`src/certification.py`) |
| UC Functions MCP (governed queries)  | Prompt templates (`src/prompts.py`)     |
| Databricks SQL MCP                   | Thin FastMCP wrapper (`src/server.py`)  |
| Vector Search MCP                    | Unity AI Gateway policy pseudocode (`src/policies.py`) |
| Unity AI Gateway (runtime enforcement) | Databricks Asset Bundle (`databricks.yml`) |
| Unity Catalog (3-level namespace)    | 6 Databricks notebooks (medallion + MC + Genie) |

## 3. How is this different from AtScale / Cube?

Commercial semantic layers rebuild the whole stack (their own warehouse
connector, their own metric engine, their own MCP server) and charge
enterprise pricing. This project **uses Databricks native and adds only
the delta** — ~2K LOC of custom code that sits as a thin proxy. If
Databricks tomorrow added synonym resolution, we'd delete `src/synonym_resolver.py`
and remove the tool from `src/tools.py`. That's the whole point.

## 4. How does security/governance work?

**Two layers, not one:**

- **Unity AI Gateway** (Databricks-shipped): four UC SQL functions —
  `policy_revenue_read_access`, `policy_cross_region_isolation`,
  `policy_high_volume_throttle`, `policy_certification_required` — run
  *before* every MCP call regardless of client. PII columns are blocked
  at the gateway, not in app code.
- **Custom layer**: badge-based access control in `src/certification.py`
  — experimental metrics are denied for `use_case='production-reporting'`.
  This is the *business* signal; the gateway enforces the *technical*
  signal.

The MCP server never sees raw rows. Every query path is: client → gateway
policy check → managed MCP (UC Functions or Genie) → Unity Catalog permissions.

## 5. Walk through the demo

1. Start Databricks CLI → `databricks bundle deploy` pushes 6 notebooks
   + the Databricks App to the workspace.
2. `databricks bundle run olist_pipeline` executes bronze→silver→gold→
   Metric Views→UC Functions→Genie Space as a multi-task job.
3. Open Claude Desktop or Cursor, attach to the Databricks App's
   `/mcp` endpoint.
4. Ask "What was total revenue last quarter by state?" → server resolves
   "total revenue" via synonym resolver → calls Genie Space MCP →
   returns a markdown table with the 🟢 `certified` badge at the top.
5. Ask "Compare revenue Q1 vs Q2 2018" → triggers the `compare_periods`
   prompt template → server does two calls + delta % computation.
6. Ask "What's our NPS score?" → synonym resolver returns "did you mean
   `positive_review_rate`?" → agent self-corrects, queries the right metric.

Everything is audited in `main.olist_ecommerce.mcp_audit_log` via Unity AI
Gateway payload logging.

### Additional notes

- **Compliance gated**: GDPR and BaFin require row-level isolation + PII
  blocking + audit trails — all handled by Unity AI Gateway, not app code.
- **Production-grade**: DAB-managed Terraform state, not ad-hoc scripts.
  `bundle deploy` is idempotent and re-runnable.
- **Real data**: the Olist dataset is the industry reference, ~100K real
  orders from 2016-2018, not synthetic.
