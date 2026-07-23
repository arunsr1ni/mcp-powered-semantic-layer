"""
Integration test — asks the live Genie Space each of the 8 canonical
sample questions and asserts a real, non-empty answer comes back (not
the "not configured" placeholder ConceptAnswer).

These questions are the acceptance criteria for the Olist Genie Space
(created via the probe script / notebook 06) and for the
call_genie_space route in src/gen_client.py, which calls the Databricks
SDK's GenieAPI.start_conversation_and_wait directly in local mode.

Requires GENIE_SPACE_ID (captured after the space is created) and
DATABRICKS_TOKEN. Skips cleanly when either is absent so CI without a
live workspace doesn't fail.
"""

import os
import pytest
from src import gen_client

pytestmark = pytest.mark.skipif(
    not (os.getenv("DATABRICKS_TOKEN") and os.getenv("GENIE_SPACE_ID")),
    reason="Requires DATABRICKS_TOKEN + GENIE_SPACE_ID",
)


SAMPLE_QUESTIONS = [
    "What was total revenue last quarter by state?",
    "Which seller had the most revenue in 2018?",
    "What is the late delivery rate in São Paulo?",
    "Average review score by product category",
    "Compare revenue Q1 vs Q2 2018",
    "Which states have the worst average delivery time?",
    "Top 10 product categories by revenue",
    "How many unique customers purchased in 2017?",
]


@pytest.mark.parametrize("question", SAMPLE_QUESTIONS)
def test_genie_answers_sample_question(question):
    result = gen_client.call_genie_space(question, os.environ["GENIE_SPACE_ID"])

    assert result is not None, "Genie returned None — ontology may be missing a definition"
    assert result.question == question

    # Genie must have produced *something* useful: either tabular rows
    # (a SQL-backed answer) or a generated SQL statement containing an
    # actual SELECT — NOT the defensive placeholder comment, which is
    # also a non-empty string but contains no SELECT keyword.
    has_rows = len(result.answer_rows) > 0
    has_real_sql = "SELECT" in result.sql_generated.upper()
    assert has_rows or has_real_sql, (
        f"Genie returned neither rows nor real SQL for: {question!r} — "
        f"got sql_generated={result.sql_generated!r} (this catches the "
        f"'not configured' / 'run in remote mode' placeholder paths too)"
    )


def test_genie_total_revenue_matches_golden_value():
    """
    Cross-check: the same total_revenue value verified by
    tests/golden/test_revenue_totals.py must be what Genie reports when
    asked in plain English. This is the strongest possible proof that
    the NL→SQL translation is grounded in the real gold table, not
    hallucinated.
    """
    result = gen_client.call_genie_space(
        "What was the total revenue?", os.environ["GENIE_SPACE_ID"]
    )
    assert result.answer_rows, "Expected at least one row with the total"
    # Genie's SQL result comes back as strings; parse defensively.
    row = result.answer_rows[0]
    value_field = next(iter(row.values()))
    actual = float(value_field)
    # Golden value from tests/golden/test_revenue_totals.py
    assert abs(actual - 13_221_498.11) < 1.0, (
        f"Genie's total_revenue ({actual}) doesn't match the golden CSV-verified "
        f"value (~13,221,498.11) — NL→SQL may be querying the wrong table"
    )


def test_genie_conversation_returns_generated_sql():
    """Every SQL-backed Genie answer must expose its SQL for audit trail."""
    result = gen_client.call_genie_space(
        "Top 5 sellers by revenue", os.environ["GENIE_SPACE_ID"]
    )
    assert "SELECT" in result.sql_generated.upper()
    assert "gold_seller_performance" in result.sql_generated.lower() or \
           "seller" in result.sql_generated.lower()
