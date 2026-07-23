"""
Metric Registry — lookup, validate, and build SQL for business metrics.

Bridges semantic/metrics/*.yml definitions with Databricks UC Functions/views.
"""

from typing import Any


class MetricRegistry:
    """
    Index of all registered metrics with SQL-generation helpers.
    """

    def __init__(self, metrics: dict[str, dict], catalog: str, schema: str):
        self._metrics = metrics
        self._catalog = catalog
        self._schema = schema
        self._by_synonym: dict[str, str] = {}
        self._by_category: dict[str, list[str]] = {}

        self._build_indexes()

    def _build_indexes(self):
        """Pre-compute synonym and category lookup tables."""
        for metric_id, mdef in self._metrics.items():
            # Synonym index
            for syn in mdef.get("synonyms", []):
                self._by_synonym[syn.lower()] = metric_id
            self._by_synonym[metric_id.lower()] = metric_id

            # Category index
            cat = mdef.get("category", "uncategorized")
            self._by_category.setdefault(cat, []).append(metric_id)

    # ── Lookup ────────────────────────────────────────────

    def get(self, metric_id: str) -> dict | None:
        """Get metric definition by exact ID."""
        return self._metrics.get(metric_id)

    def find_by_synonym(self, term: str) -> list[str]:
        """Find metric IDs matching a natural-language synonym."""
        term_lower = term.lower().strip()
        matches = []
        if term_lower in self._by_synonym:
            matches.append(self._by_synonym[term_lower])
        # Partial match
        for syn, mid in self._by_synonym.items():
            if term_lower in syn and mid not in matches:
                matches.append(mid)
        return matches

    def list_all(self) -> list[dict]:
        """List all metrics with id + label + description + certified."""
        result = []
        for mid, mdef in self._metrics.items():
            result.append({
                "id": mid,
                "label": mdef.get("label", mid),
                "description": mdef.get("description", ""),
                "certified": mdef.get("certified", False),
                "category": mdef.get("category", ""),
                "unit": mdef.get("unit", ""),
                "source_table": mdef.get("source_table", ""),
            })
        return result

    def list_by_category(self, category: str) -> list[dict]:
        """List metrics in a specific category."""
        ids = self._by_category.get(category, [])
        return [
            {
                "id": mid,
                **{k: v for k, v in self._metrics[mid].items() if k != "expression"}
            }
            for mid in ids
        ]

    def categories(self) -> list[str]:
        """List all metric categories."""
        return sorted(self._by_category.keys())

    # ── SQL Generation ────────────────────────────────────

    def to_sql(self, metric_id: str, extra_filters: dict[str, Any] | None = None) -> str:
        """
        Generate the SQL query for a metric.

        For simple metrics, builds SELECT ... FROM table [WHERE ...] [GROUP BY ...]
        For derived/rank metrics, returns the pre-built expression.
        """
        mdef = self.get(metric_id)
        if not mdef:
            raise ValueError(f"Unknown metric: {metric_id}")

        metric_type = mdef.get("type", "sum")
        catalog = self._catalog
        schema = self._schema

        # Derived and rank metrics have raw SQL
        if metric_type in ("derived", "rank"):
            raw = mdef.get("expression", "")
            raw = raw.replace("{catalog}", f"`{catalog}`").replace("{schema}", f"`{schema}`")
            return raw.strip()

        # Simple metrics: build from parts
        table = f"`{catalog}`.`{schema}`.`{mdef['source_table']}`"
        expression = mdef["expression"]
        group_by = mdef.get("group_by", [])

        # WHERE
        where_parts = []
        for f in mdef.get("filters", []):
            where_parts.append(f"`{f['column']}` {f['operator']} {f['value']}")
        if extra_filters:
            for col, val in extra_filters.items():
                if isinstance(val, list):
                    vals = ", ".join(f"'{v}'" for v in val)
                    where_parts.append(f"`{col}` IN ({vals})")
                else:
                    where_parts.append(f"`{col}` = '{val}'")

        where_clause = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""

        # GROUP BY
        if group_by:
            gb = ", ".join(f"`{c}`" for c in group_by)
            select_cols = gb + ", "
            group_clause = f" GROUP BY {gb} ORDER BY metric_value DESC"
        else:
            select_cols = ""
            group_clause = ""

        return f"SELECT {select_cols}{expression} AS metric_value FROM {table}{where_clause}{group_clause}"

    # ── UC Function name ─────────────────────────────────

    def uc_function_name(self, metric_id: str) -> str:
        """Return the Unity Catalog function/view name for this metric."""
        return f"`{self._catalog}`.`{self._schema}`.`fn_{metric_id}`"
