# Onboarding — MCP Semantic Layer on Databricks

Welcome. This doc gets you from zero to "I understand what this is, why it
exists, and I can run it" in about 20 minutes. Read top to bottom the
first time; use it as a reference after that.

---

## 1. What this is

A **governed semantic layer for natural-language analytics on Databricks**,
built on the real [Olist Brazilian E-Commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
(~100K real orders, 2016–2018).

Concretely, it is:

- A **Databricks medallion pipeline** (Bronze → Silver → Gold) that loads
  the Olist CSVs into Delta tables in Unity Catalog
- A set of **UC SQL Functions and views** that expose governed metrics
  (`fn_total_revenue`, `fn_revenue_by_date_range`, etc.)
- A **live Genie Space** ("Olist Business Analytics") that answers plain-English
  questions against those tables
- A **custom MCP server** (`mcp-olist`) that Claude Desktop, Cursor, or any
  MCP client can attach to, which wraps all of the above with three things
  Databricks doesn't give you out of the box (see §2)

Everything runs against a **real Databricks workspace** — this isn't a
mock or a local simulation. Ask it "what was total revenue last quarter?"
and it queries live Delta tables and returns real numbers.

## 2. Why this exists

Databricks ships most of what a semantic layer needs natively: Unity
Catalog, Genie (NL→SQL), UC Functions, managed MCP endpoints, Unity AI
Gateway policies. What it does **not** give you — and what enterprise
semantic-layer vendors charge real money for — are three specific gaps:

| Gap | The problem | Where it's solved here |
|---|---|---|
| **Synonym resolution** | "AOV", "average basket", and "avg order value" need to resolve to the *same* metric, regardless of how the user phrases it | `src/synonym_resolver.py` |
| **Certification signals** | An agent needs to know *before* querying whether a metric is trustworthy (finance-grade) or experimental | `src/certification.py` |
| **Reusable analytical workflows** | "Do a trend analysis", "prepare a business review" — these are repeatable multi-step prompts, not ad-hoc questions | `src/prompts.py` |

**Everything else is native Databricks.** The custom code in this repo
is deliberately small (~1,800 lines in `src/`) because the goal is to
prove you can get enterprise-semantic-layer behavior by writing *only*
the delta on top of what Databricks already ships — not by rebuilding a
warehouse connector, a query engine, or an MCP transport from scratch.

If you want the fuller "why" — including a table of what's native vs.
what's custom, and a deeper rationale for the design decisions — see
[`docs/architecture-faq.md`](architecture-faq.md).

## 3. How to start using this

### 3.1 Prerequisites

- Python 3.11+
- [Databricks CLI](https://docs.databricks.com/en/dev-tools/cli/) v1.9+
  (`databricks -v` to check)
- A Databricks workspace with Unity Catalog enabled, and a profile in
  `~/.databrickscfg` (this repo's reference deployment uses a profile
  named `auto-healer`)
- A SQL Warehouse in that workspace (Serverless Starter Warehouse is
  what this was built and tested against)

### 3.2 First-time setup

```bash
git clone <this repo>
cd mcp-powered-semantic-layer

# 1. Python environment
make setup                      # creates .venv, installs -e .[dev]
cp .env.example .env             # then fill in DATABRICKS_HOST / TOKEN / HTTP_PATH

# 2. Point the Databricks CLI at your workspace
databricks auth login            # or ensure ~/.databrickscfg has your profile

# 3. Validate and deploy the Databricks Asset Bundle
databricks bundle validate
databricks bundle deploy -p auto-healer   # swap the profile name for yours

# 4. Run the full data pipeline (Bronze → Silver → Gold → UC Functions → Genie)
databricks bundle run olist_pipeline -p auto-healer
```

That last command uploads and runs 6 Databricks notebooks in dependency
order. It takes a few minutes — bronze ingestion alone loads ~100K rows
across 9 CSVs. See §4.1 for what each notebook actually does.

For granular control, `make load-bronze` / `make build-silver` /
`make build-gold` / `make deploy-uc-functions` / `make configure-genie`
each trigger a single notebook task instead of the whole pipeline.

### 3.3 Run the test suite

```bash
make test
# or directly:
set -a && . .env && set +a && PYTHONPATH=. pytest tests/ -v
```

122 tests currently pass (54 pure-Python unit tests need no Databricks
connection at all; the rest are integration/golden tests against the
live workspace — see §5 for the breakdown). Expect the full run to take
~2.5 minutes; the Genie integration tests alone take ~140s because each
one is a real LLM-backed conversation round-trip, not a mock.

### 3.4 Start the MCP server and talk to it

```bash
make run-mcp-local
# server listens on Streamable HTTP; point Claude Desktop / Cursor's
# MCP config at it, or use any MCP client
```

Once attached, try asking:

- *"What metrics do you have?"* → calls `list_metrics`
- *"What was total revenue last quarter?"* → resolves the synonym,
  routes to a UC Function, returns a markdown table + certification
  badge + the generated SQL for audit
- *"Compare revenue Q1 vs Q2 2018"* → `compare_periods`, shows a real
  delta (`↑ Δ +3.8%`), not a placeholder
- *"What's our NPS?"* → if unresolvable, the server suggests the
  closest real metric names rather than failing silently

A full walkthrough with example transcripts is in
[`docs/olist-demo-walkthrough.md`](olist-demo-walkthrough.md).

---

## 4. Technical introduction to the components

The repo has four moving parts: **data pipeline**, **Unity Catalog
objects**, **the custom MCP server**, and **deployment/test scaffolding**.
Here's what each one does and where to find it.

### 4.1 Data pipeline — `notebooks/`

Six Databricks notebooks, deployed and orchestrated as a single DAB job
(`olist_pipeline` in `databricks.yml`), run in this dependency order:

```
01_load_bronze.py            CSVs (UC Volume) → bronze_* Delta tables
        │
02_build_silver.py           bronze_* → silver_* (typed, cleaned, joined)
        │
03_build_gold.py             silver_* → gold_* (business-ready marts)
        │
        ├── 04_create_metric_views.py   gold_* → native UC Metric Views*
        ├── 05_register_uc_functions.py gold_* → fn_* views + 2 parameterised
        │                                        UC SQL Functions
        └── 06_configure_genie_space.py gold_*/silver_* → live Genie Space
```

\* `CREATE METRIC VIEW` DDL is unsupported on Serverless Starter
Warehouses today, so `04` fails on that specific tier — `05` and `06`
are deliberately decoupled from it (they depend only on `build_gold`)
so the rest of the pipeline still succeeds. This is a real, current
constraint of the Databricks tier used here, not a bug in this repo.

**Notebook 05 is worth a closer look** — it registers two kinds of UC
objects:
- 13 parameter-less **views** (`fn_total_revenue`, `fn_avg_delivery_days`, …)
  for simple lookups
- 2 date-**parameterised UC SQL Functions**
  (`fn_revenue_by_date_range(start, end)`, `fn_orders_by_date_range(start, end)`)
  that make period comparisons actually filter data, rather than
  returning the same all-time number for every window

### 4.2 Unity Catalog objects (what's queryable)

| Layer | Naming | Example |
|---|---|---|
| Bronze | `bronze_*` | `bronze_orders`, `bronze_order_items` |
| Silver | `silver_*` | `silver_customers`, `silver_reviews` |
| Gold | `gold_*` | `gold_revenue`, `gold_seller_performance` |
| Metric proxies | `fn_*` | `fn_total_revenue`, `fn_revenue_by_date_range` |
| Genie Space | — | "Olist Business Analytics" — has 7 gold/silver tables attached |

### 4.3 The custom MCP server — `src/`

This is the ~1,800-line delta mentioned in §2. Module by module:

```
src/_mcp.py            The shared FastMCP instance (kept in its own leaf
                       module to avoid circular imports between server.py
                       and the handler modules below).

src/server.py          Entrypoint. Imports tools/resources/prompts (which
                       self-register via decorators), then runs the
                       Streamable HTTP transport.

src/synonym_resolver.py   GAP 1. Loads semantic/synonyms.yml. Three-layer
                          matching: exact, snake_case↔spaces, normalized
                          alphanumeric. resolve("AOV") → canonical metric
                          id; suggest("revnu") → ranked "did you mean?"
                          candidates.

src/certification.py      GAP 2. Parses [cert=authoritative|owner=@finance]
                          tags out of UC object COMMENTs into a Badge
                          (🟢 authoritative / 🟡 estimated / 🔴 experimental).
                          allow_for_use_case() denies experimental metrics
                          for use_case="production-reporting".

src/prompts.py             GAP 3. Four reusable analytical templates:
                          trend_analysis, business_review, seller_diagnosis,
                          data_quality_audit. Each returns a system-prompt
                          string that chains the other tools together.

src/tools.py            The 5 MCP tools an agent actually calls:
                          list_metrics, describe_metric, query_metric,
                          compare_periods, resolve_synonym. This is where
                          synonym resolution + certification badges get
                          glued onto every response.

src/resources.py        The 3 MCP resources (passively-pulled context,
                          not actively called): schema://olist,
                          catalog://metrics (JSON-LD), lineage://{metric}.

src/gen_client.py       The bridge to Databricks. Every tool/resource
                          call funnels through here — never talks to
                          Databricks directly from tools.py. Two modes:
                          LOCAL (direct SQL connector / SDK calls, used
                          in dev and by the test suite) and REMOTE
                          (pseudocode stub for calling managed MCP
                          endpoints from inside a deployed Databricks App).

src/policies.py         Unity AI Gateway policy reference implementations
                          (PII column blocking, cross-region isolation,
                          rate limiting, certification enforcement). These
                          model what the *real* gateway enforces in
                          production; see evaluate() for the orchestrator.
```

**The request flow for a typical question** ("What was total revenue in
Q2 2018?"):

1. MCP client calls the `query_metric` tool (`src/tools.py`)
2. `synonym_resolver.resolve()` maps "total revenue" → `revenue_metrics.total_revenue`
3. `certification.py` checks the badge and enforces `use_case` policy
4. Routing logic picks the parameterised UC Function (dates supplied) over the plain view
5. `gen_client.call_uc_function()` executes `SELECT * FROM catalog.schema.fn_revenue_by_date_range(...)`
6. Result comes back as a markdown table + badge header + the raw SQL (audit trail)

### 4.4 Deployment & orchestration

- `databricks.yml` — the Databricks Asset Bundle. Defines the `olist_pipeline`
  job (6 notebook tasks) and the `mcp-olist` Databricks App resource.
- `app.yaml` — the App manifest (how `mcp-olist` runs as a hosted service)
- `Makefile` — thin wrappers over `databricks bundle` commands plus local
  dev shortcuts (`run-mcp-local`, `test`, `lint`)
- `semantic/synonyms.yml` / `semantic/governance.yml` — the YAML data
  that `synonym_resolver.py` and `policies.py` load; edit these to add
  new metric aliases or governance rules without touching Python

### 4.5 Testing strategy

```
tests/unit/          54 test functions — pure Python, zero Databricks
                     dependency (synonym resolver, certification badges,
                     policies, prompt rendering, Genie defensive paths).
                     Run in <1s.

tests/integration/   ~63 test functions (several parametrized, so pytest
                     reports more individual cases) — need a live
                     Databricks connection. Covers the 5 MCP tools, the
                     3 MCP resources, the parameterised UC Functions,
                     the live Genie Space (real LLM round-trips), and
                     the Streamable HTTP transport over real uvicorn+HTTP.

tests/golden/        5 test functions — hand-computed values from the
                     raw Olist CSVs (via pandas) cross-checked against
                     what the Databricks-side metrics report. This is
                     the strongest evidence the pipeline is correct:
                     if gold_revenue's total ever drifts from the CSV
                     truth by more than a few cents, these fail.
```

Everything was built test-first: write the assertion, watch it fail for
a real reason, fix the implementation, watch it pass. Two production
bugs were caught this way that manual testing had missed — `list_metrics`
silently returning "no metrics found" despite 13 working views existing,
and `metric_lineage` crashing on workspaces without lineage capture
enabled. Both are fixed and now covered by regression tests.

---

## 5. Where to go next

| If you want to... | Read |
|---|---|
| See a full demo script with example questions | [`docs/olist-demo-walkthrough.md`](olist-demo-walkthrough.md) |
| Understand the strategic "why" in more depth | [`docs/architecture-faq.md`](architecture-faq.md) |
| Add a new metric or synonym | Edit `semantic/synonyms.yml`, add the UC object in `notebooks/05_register_uc_functions.py` |
| Add a new governance rule | Edit `src/policies.py` + `semantic/governance.yml` |
| Understand exact Databricks API quirks discovered along the way | `git log` — commit messages document every workaround (e.g. UC Functions need `SELECT * FROM catalog.schema.fn(args)`, not `TABLE(...)`, on Serverless SQL) |
