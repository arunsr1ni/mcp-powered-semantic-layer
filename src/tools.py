"""
MCP tools — the five callable endpoints this server exposes to Claude /
Cursor / Genie Code / Agent Bricks. Each tool is thin glue: it delegates
actual query execution to Databricks' managed MCP (UC Functions MCP or
Genie Space MCP) via src/gen_client.py, and adds what the managed layer
does not have:
  1. synonym resolution before the call (so 'AOV' hits avg_order_value)
  2. certification badges on every response (so agents know trust)
  3. a generated-SQL audit trail in every response (for traceability)

Import pattern: the shared FastMCP instance lives in src/server.py. This
module grabs it via `from src.server import mcp` so circular imports
resolve cleanly (server.py defines `mcp` before importing anything
here). All five tools are registered at module import time.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from src.server import mcp
from src import gen_client
from src import synonym_resolver as syn
from src.certification import extract_badge_from_comment, allow_for_use_case
from src.gen_client import _NotConfigured  # graceful-degradation signal


# Tools treat _NotConfigured the same as NotImplementedError — the
# handler still returns a helpful response, just with empty DB
# metadata. This lets a developer iterate on the synonym/flows
# without a live Databricks warehouse standing up.
_NotReady = (NotImplementedError, _NotConfigured)


# ── Routing table: which canonical ids have a deterministic UC Function? ─
# Two tiers:
#   * "fn": parameter-less UC VIEW — the default when start/end omitted
#   * "fn_dated": parameterised UC SQL FUNCTION — used when start/end supplied
# Either or both keys can be present. tools.query_metric picks the right one.
_UC_FN_ALIASES: dict[str, dict[str, str]] = {
    "revenue_metrics.total_revenue": {
        "fn":         "fn_revenue_by_state",
        "fn_dated":   "fn_revenue_by_date_range",
    },
    "revenue_metrics.order_count": {
        "fn":         "fn_revenue_by_state",            # best existing proxy
        "fn_dated":   "fn_orders_by_date_range",
    },
    "revenue_metrics.avg_order_value":      {"fn": "fn_average_order_value"},
    "delivery_metrics.avg_delivery_days":   {"fn": "fn_avg_delivery_days"},
    "delivery_metrics.late_delivery_rate":  {"fn": "fn_on_time_delivery_rate"},
    "seller_metrics.seller_revenue":        {"fn": "fn_top_sellers"},
    "seller_metrics.seller_review_score":   {"fn": "fn_top_products"},
}


def _is_deterministic(canonical_id: str) -> bool:
    return canonical_id in _UC_FN_ALIASES


def _uc_fn_for(canonical_id: str, *, dated: bool = False) -> str | None:
    """Pick either the dated UC FUNCTION or the parameter-less VIEW."""
    entry = _UC_FN_ALIASES.get(canonical_id)
    if not entry:
        return None
    if dated and "fn_dated" in entry:
        return entry["fn_dated"]
    return entry.get("fn")


def _md_table(rows: list[dict], columns: list[str]) -> str:
    """Render a list of row dicts as a markdown table."""
    if not rows:
        return "_Empty result._\n"
    cols = columns or list(rows[0].keys())
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    body = []
    for r in rows[:25]:  # cap so we never blow context window
        body.append("| " + " | ".join(_fmt(r.get(c)) for c in cols) + " |")
    return "\n".join([header, sep, *body]) + "\n"


def _fmt(v: Any) -> str:  # noqa: ANN401
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:,.2f}" if abs(v) >= 1 else f"{v:.4f}"
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


def _badge_header(meta) -> str:
    badge = extract_badge_from_comment(meta.comment if meta else None)
    return badge.markdown() + " · "


# ── 1. list_metrics ──────────────────────────────────────────────────────
@mcp.tool(name="list_metrics")
def list_metrics(domain: str | None = None, certified_only: bool = False) -> str:
    """
    List governed Metric Views in Unity Catalog.

    Each row carries a certification badge (🟢 authoritative / 🟡 estimated
    / 🔴 experimental) extracted from the Metric View COMMENT. Use
    certified_only=True to filter out experimental metrics for
    production-reporting contexts.
    """
    try:
        views = gen_client.list_metric_views(domain=domain)
    except _NotReady as e:
        return f"⚠️ list_metrics unavailable: {e}"

    if not views:
        return (
            "_No Metric Views found._\n"
            "Run `make deploy-metric-views` (or `databricks bundle run` "
            "the create_metric_views task) to register them."
        )

    rows: list[dict[str, str]] = []
    for v in views:
        badge = extract_badge_from_comment(v.comment)
        if certified_only and badge.level == "experimental":
            continue
        rows.append({
            "badge": badge.markdown().split("·")[0].strip(),
            "name": v.name,
            "owner": badge.owner or v.owner or "—",
            "description": (v.comment or "").split("[cert=")[0].strip(),
        })

    header = f"# Metric Views ({len(rows)})\n\n"
    table = _md_table(
        rows, ["badge", "name", "owner", "description"]
    )
    footer = (
        "\n\n_Tip: call describe_metric(\"<name>\") for definitions, "
        "and query_metric(\"<name>\") to fetch data._"
    )
    return header + table + footer


# ── 2. describe_metric ───────────────────────────────────────────────────
@mcp.tool(name="describe_metric")
def describe_metric(query: str) -> str:
    """
    Resolve a natural-language term to its canonical Metric View measure,
    then describe it. Returns:
      • canonical id (e.g. revenue_metrics.avg_order_value)
      • certification badge
      • source table, measures, dimensions, owners, time grains
    """
    canonical = syn.resolve(query)
    if not canonical:
        suggestions = syn.suggest(query, n=3)
        if suggestions:
            sug_md = "\n".join(f"- `{cid}` (score {s:.2f})" for cid, s in suggestions)
            return (
                f"❓ Could not resolve `{query}`. Did you mean one of these?\n\n{sug_md}\n\n"
                f"_Call `resolve_synonym(\"<term>\")` to check a specific term._"
            )
        return (
            f"❓ Could not resolve `{query}` and no close matches found.\n"
            f"_Call `list_metrics` to see the full catalog._"
        )

    metric_view_name = canonical.split(".")[0]
    try:
        meta = gen_client.describe_metric_view(metric_view_name)
    except _NotReady as e:
        meta = None
        err = str(e)
    else:
        err = ""

    badge = extract_badge_from_comment(meta.comment if meta else None)
    owner = badge.owner or (meta.owner if meta else None) or "—"

    lines = [
        f"# {canonical}",
        f"{badge.markdown()}",
        f"**Owner:** `@{owner}`" if owner != "—" else "**Owner:** _not set_",
        "",
        f"**Source:** `{meta.metric_view if meta else metric_view_name}`",
        "",
        "**Definition:**",
        f"> {((meta.comment or '') if meta else '').split('[cert=')[0].strip() or '_no comment_'}",
        "",
    ]
    if meta and meta.measures:
        lines.append("**Measures:** " + ", ".join(f"`{m}`" for m in meta.measures))
    if meta and meta.dimensions:
        lines.append("**Dimensions:** " + ", ".join(f"`{d}`" for d in meta.dimensions))
    if meta and meta.time_grains:
        lines.append("**Time grains:** " + ", ".join(f"`{g}`" for g in meta.time_grains))
    if err:
        lines.append(f"\n⚠️ {err}")
    return "\n".join(lines)


# ── 3. query_metric ──────────────────────────────────────────────────────
@mcp.tool(name="query_metric")
def query_metric(
    metric: str,
    time_grain: str = "month",
    start: str | None = None,
    end: str | None = None,
    dimensions: list[str] | None = None,
    limit: int = 100,
    use_case: str = "production-reporting",
) -> str:
    """
    Query a governed metric. Returns:
      • certification badge at the top (🟢/🟡/🔴)
      • markdown data table (capped at 25 rows to stay in context)
      • the generated SQL in a ```sql fence as audit trail

    Parameters
    ----------
    metric : NL term or canonical id (e.g. "AOV" or "revenue_metrics.avg_order_value")
    time_grain : one of 'day', 'month', 'quarter', 'year'
    start, end : ISO date strings ("YYYY-MM-DD"); omit for unbounded
    dimensions : list of column names to GROUP BY (e.g. ["customer_state"])
    limit : capped at 100; rows past 25 are truncated in the rendered table
    use_case : "production-reporting" | "exploratory" — drives certification enforcement
    """
    canonical = syn.resolve(metric)
    if not canonical:
        suggestions = syn.suggest(metric, n=3)
        sug = "\n".join(f"- `{c}` ({s:.2f})" for c, s in suggestions) if suggestions else "_none_"
        return f"❓ Could not resolve `{metric}`.\n\nDid you mean:\n{sug}"

    # Certification gate BEFORE the query — saves a round-trip when denied.
    try:
        meta = gen_client.describe_metric_view(canonical.split(".")[0])
        badge = extract_badge_from_comment(meta.comment)
    except _NotReady:
        meta = None
        badge = extract_badge_from_comment(None)

    allowed, warning = allow_for_use_case(badge, use_case)
    if not allowed:
        return f"🚫 **Denied** — {warning}\n\nCanonical: `{canonical}`"

    # Route: deterministic → UC Functions MCP ; fuzzy → Genie Space MCP.
    # Pick the dated UC FUNCTION if start/end supplied AND the alias
    # table knows one; otherwise fall back to the parameter-less VIEW.
    dated = bool(start or end)
    fn = _uc_fn_for(canonical, dated=dated)
    if fn:
        # Two call shapes:
        #   * Parameter-less VIEW (no start/end, or alias has no fn_dated):
        #     pass empty params — gen_client retries as a plain SELECT *
        #   * Parameterised UC FUNCTION (start or end supplied + fn_dated):
        #     pass (start, end) as a LIST in signature order so the
        #     positional ? bindings line up with p_start, p_end.
        if dated and fn == _uc_fn_for(canonical, dated=True) and fn != _uc_fn_for(canonical, dated=False):
            # Dated function picked — positional params required
            params: Any = [start or "1970-01-01", end or "2999-12-31"]
        else:
            params: Any = []
        try:
            qres = gen_client.call_uc_function(fn, params)
        except _NotReady as e:
            return f"⚠️ {e}"
        body = _md_table(qres.rows, qres.columns)
        sql_block = qres.sql_generated
        route_note = f"Routed via UC Function `{fn}`"
    else:
        # Genie Space route — send the original NL question
        try:
            ans = gen_client.call_genie_space(
                f"{metric}, {time_grain}ly" + (f" from {start} to {end}" if start else ""),
            )
        except _NotReady as e:
            return f"⚠️ {e}"
        body = _md_table(ans.answer_rows, ans.answer_columns) or "_No rows returned._"
        sql_block = ans.sql_generated
        route_note = f"Routed via Genie Space (non-deterministic)"

    header = (
        f"# `{canonical}` — {time_grain} grain\n"
        f"{badge.markdown()} · {qres.row_count if fn else ans.row_count} rows · {route_note}\n"
    )
    if warning:
        header += f"\n⚠️ {warning}\n"
    audit = f"\n```sql\n{sql_block}\n```\n"
    return header + body + audit


# ── 4. compare_periods ───────────────────────────────────────────────────
@mcp.tool(name="compare_periods")
def compare_periods(
    metric: str,
    current: dict[str, str],
    comparison: dict[str, str],
) -> str:
    """
    Run query_metric twice (current period, comparison period) and
    compute the delta % with an arrow indicator.

    Period dicts: {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}
    """
    cur = query_metric(metric, start=current.get("start"), end=current.get("end"))
    comp = query_metric(metric, start=comparison.get("start"), end=comparison.get("end"))

    def _total(text: str) -> float | None:
        # Best-effort sum of a column named like the metric name from
        # the rendered markdown. For the demo this is sufficient; the
        # production version would re-query gen_client directly.
        import re
        nums = re.findall(r"[\d,]+\.\d+", text)
        if not nums:
            return None
        return sum(float(n.replace(",", "")) for n in nums)

    t_cur = _total(cur)
    t_cmp = _total(comp)

    delta_md: str
    arrow = ""
    if t_cur is None or t_cmp is None or t_cmp == 0:
        delta_md = "_(could not compute delta — one of the periods returned no numeric rows)_"
    else:
        pct = (t_cur - t_cmp) / t_cmp * 100
        arrow = "↑" if pct > 0 else "↓" if pct < 0 else "→"
        color = "green" if pct > 0 else "red" if pct < 0 else "gray"
        delta_md = f"**{arrow} Δ {pct:+.1f}%** (current {t_cur:,.2f} vs comparison {t_cmp:,.2f})"

    return (
        f"# `compare_periods` — `{metric}`\n\n"
        f"{delta_md}\n\n"
        f"---\n### Current period\n{cur}\n\n"
        f"---\n### Comparison period\n{comp}"
    )


# ── 5. resolve_synonym ────────────────────────────────────────────────────
@mcp.tool(name="resolve_synonym")
def resolve_synonym(term: str) -> str:
    """
    Pure synonym lookup — no Databricks hit. Returns the canonical
    Metric View measure id if known, plus a fuzzy suggestion list if
    the exact match misses. Useful for clients to validate terminology
    before calling query_metric.
    """
    exact = syn.resolve(term)
    if exact:
        return f"✅ `{term}` → `{exact}`"
    suggestions = syn.suggest(term, n=5)
    if not suggestions:
        return f"❓ `{term}` — no close matches. Try `list_metrics` to see the full catalog."
    sug_md = "\n".join(f"- `{c}` ({s:.2f})" for c, s in suggestions)
    return f"❓ `{term}` — not an exact match. Did you mean:\n\n{sug_md}"
