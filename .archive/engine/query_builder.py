"""
Query Builder — composes user intent into governed Databricks SQL.

Orchestrates SynonymResolver + MetricRegistry + GovernanceEngine to produce
a final SQL query with RLS filters applied.
"""

import os
from typing import Any

from engine.config_loader import load_semantic_layer
from engine.governance import GovernanceEngine
from engine.metric_registry import MetricRegistry
from engine.synonym_resolver import SynonymResolver


class QueryBuilder:
    """
    End-to-end query construction with governance.

    Usage:
        qb = QueryBuilder()
        sql, meta = qb.build("total revenue in São Paulo last month", username="analyst_sp")
    """

    def __init__(self, semantic: dict | None = None):
        if semantic is None:
            semantic = load_semantic_layer()

        self._semantic = semantic
        self._catalog = os.getenv("DATABRICKS_CATALOG", "main")
        self._schema = os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")

        self.synonyms = SynonymResolver(semantic)
        self.metrics = MetricRegistry(
            semantic.get("metrics", {}),
            catalog=self._catalog,
            schema=self._schema,
        )
        self.governance = GovernanceEngine(semantic.get("governance", {}))

    # ── Public API ────────────────────────────────────────

    def build(self, query: str, username: str = "admin") -> tuple[str, dict]:
        """
        Resolve a natural-language query into governed SQL.

        Returns (sql, metadata) where metadata includes resolved tables,
        columns, applied filters, and any governance warnings.
        """
        resolution = self.synonyms.describe(query)
        meta: dict[str, Any] = {
            "original_query": query,
            "username": username,
            "resolution": resolution,
        }

        # ── Concept hit (pre-built query) ─────────────────
        if resolution.get("type") == "concept":
            sql = resolution["query_sql"]
            # Replace placeholders — the YAML already wraps them in backticks
            sql = sql.replace("`{catalog}`", f"`{self._catalog}`").replace(
                "`{schema}`", f"`{self._schema}`"
            )
            meta["query_type"] = "concept"
            meta["description"] = resolution.get("description", "")
            return sql, meta

        # ── Ad-hoc resolution ─────────────────────────────
        tables = resolution.get("tables", [])
        columns = resolution.get("columns", [])
        # value_subs is now a list of {column, value, raw_term}
        value_subs = resolution.get("value_substitutions", [])

        # Convert column-aware value subs into {column: value} filters
        value_filters: dict[str, Any] = {}
        for vs in value_subs:
            col = vs["column"]
            val = vs["value"]
            if col in value_filters:
                existing = value_filters[col]
                if isinstance(existing, list):
                    existing.append(val)
                else:
                    value_filters[col] = [existing, val]
            else:
                value_filters[col] = val

        # Check if any metric synonym matches
        metric_ids = []
        for col in columns:
            if col.get("is_measure"):
                for mid in self.metrics.find_by_synonym(col["column"]):
                    if mid not in metric_ids:
                        metric_ids.append(mid)

        # Also check the raw query against metric synonyms.
        # Handle multi-word synonyms like "avg_delivery_days" by splitting
        # on underscores and checking if all words appear in the query.
        query_lower = query.lower()
        for mid, mdef in self._semantic.get("metrics", {}).items():
            for syn in mdef.get("synonyms", []):
                syn_lower = syn.lower()
                # Exact substring match
                if syn_lower in query_lower:
                    if mid not in metric_ids:
                        metric_ids.append(mid)
                    break
                # Multi-word synonym: all words must appear in the query
                if "_" in syn_lower:
                    words = syn_lower.split("_")
                    if all(w in query_lower for w in words):
                        if mid not in metric_ids:
                            metric_ids.append(mid)
                        break

        meta["matched_metrics"] = metric_ids
        meta["matched_tables"] = tables

        # ── Disambiguate: if multiple metrics matched, prefer grouped ──
        import re as _re
        by_match = _re.findall(r'\bby\s+(\w+)', query_lower)
        if len(metric_ids) > 1 and by_match:
            # Prefer metrics whose group_by columns contain the "by" term
            by_col = by_match[0]  # e.g. "state", "category", "month"
            scored = []
            for mid in metric_ids:
                mdef = self.metrics.get(mid)
                gb = mdef.get("group_by", []) if mdef else []
                score = sum(1 for g in gb if by_col in g.lower())
                scored.append((score, mid))
            scored.sort(key=lambda x: x[0], reverse=True)
            if scored[0][0] > 0:
                metric_ids = [scored[0][1]]
                meta["disambiguation"] = f"preferred '{metric_ids[0]}' because query contains 'by {by_col}'"

        # ── If we found a (single) metric, use its SQL ─────────────
        if len(metric_ids) == 1:
            metric_id = metric_ids[0]
            mdef = self.metrics.get(metric_id)

            # Governance check
            allowed, warning = self.governance.check_metric_access(metric_id, mdef, username)
            if not allowed:
                meta["error"] = warning
                raise PermissionError(warning)
            if warning:
                meta["warning"] = warning

            # Build extra filters from value substitutions + RLS
            extra_filters: dict[str, Any] = dict(value_filters)
            rls_filters = self._build_rls_filters(username, tables)
            for k, v in rls_filters.items():
                extra_filters.setdefault(k, v)

            sql = self.metrics.to_sql(metric_id, extra_filters or None)
            meta["query_type"] = "metric"
            meta["metric_id"] = metric_id
            meta["filters_applied"] = extra_filters
            return sql, meta

        # ── Fallback: construct ad-hoc query ──────────────
        sql = self._build_adhoc(tables, columns, value_filters, username)
        meta["query_type"] = "ad_hoc"
        return sql, meta

    # ── Internal helpers ──────────────────────────────────

    def _build_rls_filters(self, username: str, tables: list[str]) -> dict[str, Any]:
        """Get RLS filters as a dict suitable for extra_filters."""
        all_cols = []
        for c in self._semantic.get("all_columns", []):
            all_cols.append(c["column"])

        clauses = self.governance.get_rls_filters(username, all_cols)
        # Parse simple single-column IN filters into dict
        filters = {}
        import re
        for clause in clauses:
            m = re.match(r"`(\w+)`\s+IN\s+\((.+)\)", clause)
            if m:
                col = m.group(1)
                vals = [v.strip().strip("'") for v in m.group(2).split(",")]
                filters[col] = vals
        return filters

    def _build_adhoc(
        self,
        tables: list[str],
        columns: list[dict],
        value_filters: dict[str, Any],
        username: str,
    ) -> str:
        """Build a basic ad-hoc SQL when no specific metric matched."""
        if not tables:
            tables = ["gold_revenue"]

        table_ref = f"`{self._catalog}`.`{self._schema}`.`{tables[0]}`"

        # Select columns that belong to the target table
        select_cols = []
        group_by_cols = []
        measure_cols = []

        for col in columns:
            if col.get("table") != tables[0]:
                continue
            if col.get("is_measure"):
                measure_cols.append(f"SUM(`{col['column']}`)")
            elif col.get("is_dimension"):
                group_by_cols.append(f"`{col['column']}`")
                select_cols.append(f"`{col['column']}`")
            else:
                select_cols.append(f"`{col['column']}`")

        if not select_cols and not measure_cols:
            select_cols = ["*"]

        all_select = select_cols + measure_cols
        select_clause = ", ".join(all_select) if all_select else "*"

        # WHERE: column-aware value filters (no guessing needed)
        where_parts = []
        for col, val in value_filters.items():
            if isinstance(val, list):
                vals = ", ".join(f"'{v}'" for v in val)
                where_parts.append(f"`{col}` IN ({vals})")
            else:
                where_parts.append(f"`{col}` = '{val}'")

        # RLS
        rls_filters = self.governance.get_rls_filters(
            username, [c["column"] for c in self._semantic.get("all_columns", [])]
        )
        where_parts.extend(rls_filters)

        where_clause = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
        group_clause = f" GROUP BY {', '.join(group_by_cols)}" if group_by_cols else ""

        return f"SELECT {select_clause} FROM {table_ref}{where_clause}{group_clause} LIMIT 1000"

    # ── Convenience ───────────────────────────────────────

    def list_models(self) -> list[dict]:
        """List all semantic models."""
        return [
            {
                "name": mid,
                "table": mdef["uc_table"],
                "description": mdef["description"],
                "layer": mdef["layer"],
                "column_count": len(mdef.get("columns", {})),
            }
            for mid, mdef in self._semantic.get("models", {}).items()
        ]

    def list_metrics(self, certified_only: bool = False) -> list[dict]:
        """List all metrics, optionally filtered to certified only."""
        all_metrics = self.metrics.list_all()
        if certified_only:
            return [m for m in all_metrics if m["certified"]]
        return all_metrics

    def user_governance(self, username: str) -> dict:
        """Return governance info for a user."""
        return self.governance.user_info(username)
