"""
Reusable analytical prompt templates — the third of the three gaps.

MCP clients invoke these via the prompts/call request; the server
returns a ready-to-use system prompt that chains together the other
tools (list_metrics → describe_metric → query_metric →
compare_periods) in a governed analytical workflow.

Four templates per Section 8, each with slot-variables filled by the
calling client.
"""

from src._mcp import mcp


@mcp.prompt()
def trend_analysis(metric: str, window: str = "last_6_months") -> str:
    """Senior-analyst workflow for a single metric over a rolling window."""
    return (
        f"You are a senior data analyst preparing a {window} trend brief.\n"
        f"Target metric: {metric!r}.\n"
        f"\n"
        f"Workflow:\n"
        f"  1. Call list_metrics to confirm the metric exists and read its badge.\n"
        f"  2. Call describe_metric({metric!r}) for definitions, dimensions, owners.\n"
        f"  3. Call query_metric with time_grain='month' and appropriate start/end.\n"
        f"  4. Identify: trend direction, seasonality, any single-month anomalies (>±2σ).\n"
        f"  5. Output: a 4-paragraph memo (headline / evidence / caveats / recommendations).\n"
        f"\n"
        f"Important: lead with the certification badge in the executive summary so\n"
        f"the reader knows the confidence level. If the metric is 'experimental',\n"
        f"explicitly flag that all subsequent conclusions carry reduced confidence."
    )


@mcp.prompt()
def business_review(period: str = "Q2 2018") -> str:
    """Period-over-period business review covering the five Olist domains."""
    return (
        f"You are preparing the Olist {period} business review.\n"
        f"\n"
        f"For each of the five domains below, do:\n"
        f"  · query monthly values for {period} and the prior period\n"
        f"  · compute delta % with compare_periods\n"
        f"  · flag anomalies (|delta| > 20% or new all-time high/low)\n"
        f"  · recommend one concrete action\n"
        f"\n"
        f"Domains and metric aliases to resolve:\n"
        f"  1. Revenue         → total_revenue, aov, order_count\n"
        f"  2. Delivery        → avg_delivery_days, late_delivery_rate\n"
        f"  3. Seller health   → seller_revenue (top 10), seller_review_score\n"
        f"  4. Product         → revenue_by_category (top 5), avg_review by category\n"
        f"  5. Customers       → unique_customers (new vs returning if available)\n"
        f"\n"
        f"Format: one table per domain + a final 'Executive Summary' with the 3\n"
        f"most important actions this period."
    )


@mcp.prompt()
def seller_diagnosis(seller_id: str) -> str:
    """Deep-dive into one seller's operational health."""
    return (
        f"Diagnose seller {seller_id!r}. Pull:\n"
        f"  · revenue trend (last 6 months via query_metric)\n"
        f"  · review score vs category-peer median (describe_metric for context)\n"
        f"  · avg_delivery_days vs category-peer median\n"
        f"  · top 3 product categories by revenue\n"
        f"\n"
        f"Output: one paragraph 'verdict' (healthy / watch / churn-risk) followed\n"
        f"by a 6-line scorecard and 3 recommended interventions."
    )


@mcp.prompt()
def data_quality_audit(table: str) -> str:
    """Audit prompt — four DQ dimensions over time windows."""
    return (
        f"Audit data quality for {table!r} over the last 90 days.\n"
        f"Check:\n"
        f"  1. Completeness — per-column NULL % trend\n"
        f"  2. Uniqueness   — primary-key duplicate count per day\n"
        f"  3. Freshness    — gap between max(timestamp) and now\n"
        f"  4. Drift        — distribution shift vs 90-day baseline (KS test if numeric)\n"
        f"\n"
        f"For each issue found, include:\n"
        f"  · severity: low / medium / high / critical\n"
        f"  · affected rows (count)\n"
        f"  · a SELECT that reproduces it\n"
        f"\n"
        f"Use query_metric and compare_periods to back every claim."
    )
