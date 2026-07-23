"""
Unit tests for src/certification.py — pure functions, no Databricks.
Badge parsing must be robust because a typo in a Metric View COMMENT
should degrade gracefully to 'estimated', never crash the server.
"""

from src.certification import Badge, extract_badge_from_comment, allow_for_use_case


def test_authoritative_badge() -> None:
    comment = "Revenue [cert=authoritative|owner=@finance]"
    badge = extract_badge_from_comment(comment)
    assert badge.level == "authoritative"
    assert badge.owner == "finance"


def test_missing_tag_defaults_to_estimated() -> None:
    assert extract_badge_from_comment("plain comment").level == "estimated"
    assert extract_badge_from_comment("").level == "estimated"
    assert extract_badge_from_comment(None).level == "estimated"


def test_experimental_blocks_production_reporting() -> None:
    badge = Badge(level="experimental", owner=None, last_certified=None)
    allowed, warning = allow_for_use_case(badge, "production-reporting")
    assert allowed is False
    assert "experimental" in warning.lower()


def test_authoritative_always_allows() -> None:
    badge = Badge(level="authoritative", owner="finance", last_certified=None)
    allowed, warning = allow_for_use_case(badge, "production-reporting")
    assert allowed is True


def test_markdown_renders_icon() -> None:
    assert "🟢" in Badge("authoritative", None, None).markdown()
    assert "🟡" in Badge("estimated", None, None).markdown()
    assert "🔴" in Badge("experimental", None, None).markdown()
