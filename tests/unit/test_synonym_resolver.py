"""
Unit tests for src/synonym_resolver.py — pure functions, no Databricks.
These catch regressions in the canonical-name mapping that would
silently route a user query to the wrong metric via the MCP server.
"""

import pytest
from src.synonym_resolver import resolve, suggest, describe, Resolver, SynonymHit


# ── Module-level convenience functions ────────────────────────────────────
def test_exact_match_revenue() -> None:
    assert resolve("total_revenue") == "revenue_metrics.total_revenue"


def test_exact_match_delivery() -> None:
    assert resolve("avg_delivery_days") == "delivery_metrics.avg_delivery_days"


def test_alias_aov_all_collide() -> None:
    """All four AOV aliases must resolve to the same canonical id."""
    aliases = ("AOV", "average basket", "avg order value", "basket size")
    results = {resolve(a) for a in aliases}
    assert results == {"revenue_metrics.avg_order_value"}


def test_alias_delivery_rate_collide() -> None:
    assert resolve("late delivery rate") == resolve("late rate")
    assert resolve("late delivery rate") == "delivery_metrics.late_delivery_rate"


def test_miss_returns_none() -> None:
    assert resolve("xyz_unknown_metric_xyz") is None
    assert resolve("") is None
    assert resolve(None) is None  # type: ignore[arg-type]


def test_case_insensitive() -> None:
    assert resolve("TOTAL REVENUE") == resolve("total_revenue")
    assert resolve("Late Delivery Rate") == resolve("late delivery rate")


def test_normalization_strips_punctuation() -> None:
    """Dashes, underscores, commas should not break matching."""
    assert resolve("avg-order-value") == resolve("avg order value")
    assert resolve("aov") == resolve("AOV")


def test_suggest_returns_top_k() -> None:
    results = suggest("revnu", n=3)  # typo for "revenue"
    assert isinstance(results, list)
    assert 0 < len(results) <= 3
    # Scores should be in [0, 1] and descending
    for _, score in results:
        assert 0.0 <= score <= 1.0
    if len(results) > 1:
        assert results[0][1] >= results[1][1]


def test_suggest_empty_returns_empty() -> None:
    assert suggest("") == []
    # Gibberish may still return something via substring fallback — that's OK,
    # but must always be capped at n.
    assert len(suggest("zzzzzzzzzzzzzz", n=2)) <= 2


def test_suggest_ranks_relevance() -> None:
    """'revenue' should rank revenue-related metrics above seller/delivery."""
    ranked = [cid for cid, _ in suggest("revenue", n=10)]
    # At least one of the top-3 should be from revenue_metrics
    assert any(cid.startswith("revenue_metrics.") for cid in ranked[:3])


# ── Resolver class (direct) ──────────────────────────────────────────────
def test_resolver_class_standalone() -> None:
    r = Resolver()  # default yaml path
    assert r.resolve("AOV") == "revenue_metrics.avg_order_value"
    assert r.resolve("nonsense") is None


def test_resolver_list_canonical_ids() -> None:
    r = Resolver()
    ids = r.list_canonical_ids()
    assert "revenue_metrics.total_revenue" in ids
    assert "delivery_metrics.avg_delivery_days" in ids
    assert "seller_metrics.seller_revenue" in ids


def test_resolver_describe_metric_hit() -> None:
    r = Resolver()
    d = r.describe("what is the total revenue?")
    assert d["type"] == "metric"
    assert d["metric"] == "revenue_metrics.total_revenue"


def test_resolver_describe_value_substitution() -> None:
    r = Resolver()
    d = r.describe("revenue in São Paulo")
    # "são paulo" maps to {value: SP, column: customer_state}
    sp_cols = {v["column"]: v["value"] for v in d["values"]}
    assert sp_cols.get("customer_state") == "SP"


def test_resolver_describe_concept() -> None:
    r = Resolver()
    d = r.describe("show me the best sellers")
    assert d["type"] == "concept"
    assert d["concept"] is not None
    assert "query" in d["concept"]


def test_resolver_describe_ad_hoc() -> None:
    r = Resolver()
    d = r.describe("completely unrelated rambling text xyz")
    assert d["type"] == "ad_hoc"
    assert d["metric"] is None
    assert d["concept"] is None


def test_synonym_hit_frozen() -> None:
    hit = SynonymHit(
        canonical_id="revenue_metrics.total_revenue",
        metric_view="revenue_metrics",
        measure="total_revenue",
        matched_alias="revenue",
    )
    with pytest.raises(AttributeError):
        hit.canonical_id = "x"  # type: ignore[misc]
    assert str(hit) == "revenue_metrics.total_revenue"
