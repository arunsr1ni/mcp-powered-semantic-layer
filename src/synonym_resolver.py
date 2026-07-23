"""
Synonym Resolver — the first of the three custom gaps (Section 2 / 8).

Natural-language terms must resolve to the same canonical Metric View
measure regardless of how a user phrases them: "AOV", "average basket",
"avg order value" → revenue_metrics.avg_order_value. This module does
that resolution as pure Python, no Databricks dependency, so it can be
unit-tested in CI without a live warehouse.

The synonym dictionary lives in semantic/synonyms.yml (the `metrics:`
section maps canonical IDs to lists of NL aliases). Metric Views
themselves are defined natively in Unity Catalog via notebook 04 — only
the *alias mapping* is local.

Two-level API:
  Module-level:
    resolve(term) → canonical_id | None     # "AOV" → "revenue_metrics.avg_order_value"
    suggest(term, n=3) → list[canonical_id] # fuzzy fallback for "did you mean...?"
  Class-level (Resolver):
    Resolver(yaml_path).resolve(...)
    Resolver(yaml_path).suggest(...)
    Resolver(yaml_path).describe(query)     # full ad-hoc resolution:
                                              tables + columns + values + concept

The Resolver is loaded once at server startup and cached. The module-
level functions back onto a lazy singleton so the MCP tools stay terse.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml


# ── Data container for a resolved synonym ─────────────────────────────────
@dataclass(frozen=True)
class SynonymHit:
    """A successful synonym match."""

    canonical_id: str  # e.g. "revenue_metrics.avg_order_value"
    metric_view: str  # e.g. "revenue_metrics"
    measure: str  # e.g. "avg_order_value"
    matched_alias: str  # the raw alias that triggered the match
    kind: Literal["exact", "normalize"] = "exact"

    def __str__(self) -> str:
        return self.canonical_id


# ── Resolver class ───────────────────────────────────────────────────────
class Resolver:
    """
    Holds the synonym dictionary and provides the resolution methods.
    Thread-safe after construction (indexes are immutable).
    """

    def __init__(self, yaml_path: str | Path | None = None):
        if yaml_path is None:
            # Default: <project_root>/semantic/synonyms.yml
            yaml_path = (
                Path(__file__).resolve().parent.parent / "semantic" / "synonyms.yml"
            )
        self.yaml_path = Path(yaml_path)
        self._raw: dict[str, Any] = {}
        if self.yaml_path.exists():
            with open(self.yaml_path) as f:
                self._raw = yaml.safe_load(f) or {}

        # Build indexes — three matching layers (see resolve())
        self._exact: dict[str, SynonymHit] = {}  # lowercased alias → hit
        self._norm: dict[str, SynonymHit] = {}  # normalized alias → hit
        self._snake: dict[str, SynonymHit] = {}  # underscore-separated alias → hit
        self._table_synonyms: dict[str, str] = self._raw.get("tables", {})
        self._value_synonyms: dict[str, dict[str, str]] = self._raw.get("values", {})  # lowercased → {value, column}
        self._concepts: dict[str, dict[str, str]] = self._raw.get("concepts", {})

        self._build_metric_index()

    # ── Indexing ──────────────────────────────────────────────────────────
    def _build_metric_index(self) -> None:
        """Build exact + normalized lookup tables from the metrics section."""
        metrics = self._raw.get("metrics", {})
        for canonical_id, aliases in metrics.items():
            if not isinstance(aliases, list):
                continue
            if "." not in canonical_id:
                continue  # malformed: must be "<metric_view>.<measure>"
            metric_view, measure = canonical_id.split(".", 1)
            for alias in aliases:
                if not isinstance(alias, str):
                    continue
                hit = SynonymHit(
                    canonical_id=canonical_id,
                    metric_view=metric_view,
                    measure=measure,
                    matched_alias=alias,
                )
                # Exact (case-insensitive): "AOV" → "aov" → hit
                exact_key = alias.strip().lower()
                if exact_key and exact_key not in self._exact:
                    self._exact[exact_key] = hit
                # Normalized: "avg order value" → "avgordervalue" → hit
                norm_key = re.sub(r"\W+", "", alias.lower())
                if norm_key and norm_key not in self._norm:
                    self._norm[norm_key] = hit
                # Snake-case: "avg order value" → "avg_order_value" → hit
                # Lets users pass canonical measure IDs (total_revenue) directly
                snake_key = "_".join(alias.lower().split())
                if snake_key and snake_key not in self._snake:
                    self._snake[snake_key] = hit

    # ── Metric resolution ─────────────────────────────────────────────────
    def resolve(self, term: str) -> str | None:
        """
        Resolve a term to its canonical Metric View measure ID.

        Tries, in order:
          1. Exact case-insensitive match against every alias
          2. Snake-case match (spaces ↔ underscores) — lets callers pass
             canonical measure ids like "total_revenue" directly
          3. Normalized match (strip non-alphanumerics from both sides)

        Returns the canonical id (e.g. "revenue_metrics.total_revenue") or None.
        """
        if not term or not isinstance(term, str):
            return None

        lowered = term.strip().lower()

        # 1. Exact case-insensitive
        hit = self._exact.get(lowered)
        if hit:
            return hit.canonical_id

        # 2. Snake-case (spaces ↔ underscores)
        snake = "_".join(lowered.split())
        hit = self._snake.get(snake)
        if hit:
            return hit.canonical_id

        # 3. Normalized (drop all non-alphanumerics)
        norm = re.sub(r"\W+", "", lowered)
        if norm:
            hit = self._norm.get(norm)
            if hit:
                return hit.canonical_id

        return None

    def suggest(
        self, term: str, n: int = 3
    ) -> list[tuple[str, float]]:
        """
        Fuzzy-match a term against all metric aliases and return the top-n
        most similar canonical IDs with a similarity score in [0, 1].

        Algorithm: token overlap on lowercased words, normalized for
        length. Good enough for "did you mean...?" — no ML dependency.
        """
        if not term:
            return []
        q_tokens = set(re.findall(r"\w+", term.lower()))
        if not q_tokens:
            return []

        scored: dict[str, float] = {}
        # For each alias, compute token Jaccard against the query
        for alias_key, hit in self._exact.items():
            alias_tokens = set(alias_key.split())
            if not alias_tokens:
                continue
            # Token overlap
            overlap = len(q_tokens & alias_tokens)
            if overlap == 0:
                # Substring fallback (handles "AOV" vs "avg order value")
                if alias_key in term.lower() or term.lower() in alias_key:
                    overlap = 1
            if overlap == 0:
                # Character n-gram overlap (catches typos)
                q_bigrams = {term.lower()[i : i + 2] for i in range(len(term) - 1)}
                a_bigrams = {alias_key[i : i + 2] for i in range(len(alias_key) - 1)}
                overlap = len(q_bigrams & a_bigrams)
                denom = max(len(q_bigrams), len(a_bigrams), 1)
                score = 0.4 * overlap / denom  # weight down — substring is weaker
            else:
                denom = max(len(q_tokens | alias_tokens), 1)
                score = overlap / denom
            if score > 0:
                prev = scored.get(hit.canonical_id, 0.0)
                scored[hit.canonical_id] = max(prev, score)

        # Also score against metric IDs themselves (e.g. user typed "total_revenue")
        for alias_key, hit in self._exact.items():
            # Already handled above
            pass

        ranked = sorted(scored.items(), key=lambda x: x[1], reverse=True)
        return ranked[:n]

    # ── Ad-hoc resolution (tables, values, concepts) ──────────────────────
    def resolve_tables(self, query: str) -> list[str]:
        """Find matching gold/silver table names from the table synonyms."""
        matches: list[str] = []
        q = query.lower()
        for pattern, target in self._table_synonyms.items():
            for term in pattern.split("|"):
                term = term.strip().lower()
                if term and re.search(rf"\b{re.escape(term)}\b", q):
                    if target not in matches:
                        matches.append(target)
                    break
        return matches

    def resolve_values(self, query: str) -> list[dict[str, str]]:
        """
        Find column-aware value substitutions.
        Returns [{"column": str, "value": str, "raw_term": str}, ...]
        """
        out: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        q = query.lower()
        for pattern, target in self._value_synonyms.items():
            if not isinstance(target, dict):
                continue
            for term in pattern.split("|"):
                term = term.strip().lower()
                if not term:
                    continue
                m = re.search(rf"\b{re.escape(term)}\b", q)
                if m:
                    key = (target["column"], target["value"])
                    if key not in seen:
                        seen.add(key)
                        out.append({
                            "column": target["column"],
                            "value": target["value"],
                            "raw_term": m.group(),
                        })
                    break
        return out

    def resolve_concept(self, query: str) -> dict[str, str] | None:
        """Check if the query matches a pre-built concept query."""
        q = query.lower()
        for pattern, concept in self._concepts.items():
            for term in pattern.split("|"):
                term = term.strip().lower()
                if term and re.search(rf"\b{re.escape(term)}\b", q):
                    return concept
        return None

    def describe(self, query: str) -> dict[str, Any]:
        """
        Full resolution summary: concept or tables + values + metric.
        Used by tools.py to decide whether to route to Genie Space
        (concept/ad_hoc) or to query_metric (metric hit).

        The metric pass looks for any metric alias as a substring inside
        the query, preferring longer aliases first (so 'average delivery
        days' beats 'delivery').
        """
        concept = self.resolve_concept(query)
        metric_id = self._extract_metric(query) if not concept else None
        tables = self.resolve_tables(query)
        values = self.resolve_values(query)
        return {
            "type": "concept" if concept else ("metric" if metric_id else "ad_hoc"),
            "metric": metric_id,
            "concept": concept,
            "tables": tables,
            "values": values,
        }

    def _extract_metric(self, query: str) -> str | None:
        """
        Scan the query for any metric alias as a phrase substring.
        Sort matches by alias length descending so 'average delivery days'
        wins over 'delivery' when both appear.
        """
        if not query:
            return None
        q_lower = query.lower()
        # Sort exact aliases by length, longest first — greedy longest-match
        candidates = sorted(self._exact.keys(), key=len, reverse=True)
        for alias in candidates:
            if not alias:
                continue
            pattern = rf"(?<![\w]){re.escape(alias)}(?![\w])"
            if re.search(pattern, q_lower):
                return self._exact[alias].canonical_id
        # Fallback: direct resolve on the whole string (handles snake_case)
        return self.resolve(query)

    # ── Introspection (for tests + debug) ─────────────────────────────────
    def list_canonical_ids(self) -> list[str]:
        """All unique canonical metric IDs in insertion order."""
        seen: dict[str, None] = {}
        for hit in self._exact.values():
            seen[hit.canonical_id] = None
        return list(seen.keys())

    def __repr__(self) -> str:
        return (
            f"Resolver(yaml={self.yaml_path.name}, "
            f"exact_aliases={len(self._exact)}, "
            f"canonical_ids={len(self.list_canonical_ids())})"
        )


# ── Module-level singleton + convenience functions ────────────────────────
_resolver: Resolver | None = None


def _get() -> Resolver:
    """Lazy singleton — created on first call, cached for process lifetime."""
    global _resolver
    if _resolver is None:
        _resolver = Resolver()
    return _resolver


def resolve(term: str) -> str | None:
    """Resolve a term to its canonical Metric View measure ID. See Resolver.resolve."""
    return _get().resolve(term)


def suggest(term: str, n: int = 3) -> list[tuple[str, float]]:
    """Fuzzy-match a term against all metric aliases. See Resolver.suggest."""
    return _get().suggest(term, n)


def describe(query: str) -> dict[str, Any]:
    """Full ad-hoc resolution summary. See Resolver.describe."""
    return _get().describe(query)


def resolver() -> Resolver:
    """Return the module singleton for direct class-level access."""
    return _get()
