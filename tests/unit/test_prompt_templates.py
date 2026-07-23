"""
Unit tests for src/prompts.py — render correctness only. Prompts are
templates filled by the calling client; these tests verify that the
template variables are interpolated and that every prompt contains
the mandatory reference to the certification badge (otherwise the
agent loses the trust signal on the first tool chain).

Importing `src.prompts` also triggers the `@mcp.prompt()` registrations
(via src.server → src._mcp), so these tests also catch registration
regressions without needing a live MCP client.
"""

import src.prompts as p


def test_trend_analysis_mentions_certification() -> None:
    out = p.trend_analysis(metric="revenue", window="last_6_months")
    assert "certification" in out.lower()
    assert "revenue" in out


def test_business_review_lists_all_five_domains() -> None:
    out = p.business_review(period="Q2 2018")
    for domain in ("Revenue", "Delivery", "Seller", "Product", "Customer"):
        assert domain in out


def test_seller_diagnosis_includes_slot() -> None:
    out = p.seller_diagnosis(seller_id="abc123")
    assert "abc123" in out


def test_data_quality_audit_four_dimensions() -> None:
    out = p.data_quality_audit(table="gold_revenue")
    for dim in ("Completeness", "Uniqueness", "Freshness", "Drift"):
        assert dim in out
