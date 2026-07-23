"""
Integration tests for the *date-parameterised* UC SQL Functions — the
ones that make compare_periods show a real delta instead of +0%.

These functions are created by notebooks/05_register_uc_functions.py in
their parameterised form (CREATE OR REPLACE FUNCTION fn_xxx(p_start DATE,
p_end DATE) RETURNS TABLE (...) AS SELECT ... WHERE order_month BETWEEN
p_start AND p_end).

Two checks per function:
  1. Shape: the result has the columns we expect
  2. Range: a narrow date window returns LESS data than the unfiltered
     view (proving the parameters actually filter rows, rather than
     being silently ignored)

This matters because the compare_periods tool demo falls flat if both
halves show the same number — the hiring-manager "wow" is precisely
"here's Q1 vs Q2 2018 revenue with a live delta %".
"""

import os
import pytest

from src import gen_client

pytestmark = pytest.mark.skipif(
    not os.getenv("DATABRICKS_TOKEN"),
    reason="DATABRICKS_TOKEN not set — needs live UC",
)


def _q1_2018() -> list:
    return ["2018-01-01", "2018-03-31"]


def _q2_2018() -> list:
    return ["2018-04-01", "2018-06-30"]


# ── Shape checks ──────────────────────────────────────────────────────────
def test_fn_revenue_by_date_range_has_expected_columns():
    result = gen_client.call_uc_function("fn_revenue_by_date_range", _q1_2018())
    needed = {"customer_state", "total_revenue"}
    assert needed.issubset(set(result.columns)), (
        f"fn_revenue_by_date_range missing columns — got {result.columns}"
    )


def test_fn_orders_by_date_range_has_expected_columns():
    result = gen_client.call_uc_function("fn_orders_by_date_range", _q1_2018())
    needed = {"order_month", "order_count"}
    assert needed.issubset(set(result.columns)), (
        f"fn_orders_by_date_range missing columns — got {result.columns}"
    )


# ── Range checks — prove the WHERE filter actually fires ──────────────────
def test_revenue_narrow_window_is_less_than_wide_window():
    """Q1 alone must be a strict subset of all-time revenue."""
    q1 = gen_client.call_uc_function("fn_revenue_by_date_range", _q1_2018())
    all_time = gen_client.call_uc_function("fn_revenue_by_state", None)

    q1_total = sum(r["total_revenue"] for r in q1.rows)
    all_total = sum(r["total_revenue"] for r in all_time.rows)

    assert 0 < q1_total < all_total, (
        f"q1={q1_total} should be strictly less than all-time={all_total}"
    )


def test_revenue_q1_and_q2_differ():
    """
    The headline demo: Q1 vs Q2 2018 must produce different totals,
    otherwise compare_periods will render 'Δ +0.0%' which looks broken.
    """
    q1 = gen_client.call_uc_function("fn_revenue_by_date_range", _q1_2018())
    q2 = gen_client.call_uc_function("fn_revenue_by_date_range", _q2_2018())

    t1 = sum(r["total_revenue"] for r in q1.rows)
    t2 = sum(r["total_revenue"] for r in q2.rows)

    assert t1 != t2, (
        f"Q1 and Q2 totals must differ for compare_periods to be meaningful; "
        f"got Q1={t1}, Q2={t2} (parameters probably ignored)"
    )


# ── Order count sanity ────────────────────────────────────────────────────
def test_orders_count_decreases_with_narrower_window():
    q1 = gen_client.call_uc_function("fn_orders_by_date_range", _q1_2018())
    q1_q2 = gen_client.call_uc_function(
        "fn_orders_by_date_range",
        ["2018-01-01", "2018-06-30"],
    )
    n_q1 = sum(r["order_count"] for r in q1.rows)
    n_q12 = sum(r["order_count"] for r in q1_q2.rows)
    assert 0 < n_q1 < n_q12
