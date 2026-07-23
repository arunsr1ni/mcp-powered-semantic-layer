"""
Golden test — hand-computed expected revenue totals from the Olist CSVs
against the Metric View output. This is the highest-confidence test in
the suite: if total_revenue changes by more than a small rounding
tolerance from the frozen expected value, someone altered the silver/gold
pipeline.

The CSV-computed reference value is the sum of `price` across all
order_items belonging to delivered orders. The metric-side value is
SUM(total_revenue) from gold_revenue. These should match within
floating-point tolerance (~0.05 BRL, since both aggregates round
double-precision floats independently).
"""

import os
import pandas as pd
import pytest

from src import gen_client

pytestmark = pytest.mark.skipif(
    not os.getenv("DATABRICKS_TOKEN"),
    reason="DATABRICKS_TOKEN not set — needs live UC",
)

DATA_DIR = os.path.join(os.path.dirname(__file__), "../../data/olist")


def _compute_expected_total_revenue() -> float:
    """Hand-computed reference from the raw Olist CSVs."""
    orders = pd.read_csv(f"{DATA_DIR}/olist_orders_dataset.csv")
    items = pd.read_csv(f"{DATA_DIR}/olist_order_items_dataset.csv")
    delivered_order_ids = set(orders[orders.order_status == "delivered"]["order_id"])
    delivered_items = items[items.order_id.isin(delivered_order_ids)]
    return float(delivered_items["price"].sum())


def test_revenue_gold_matches_csv():
    """
    Golden test — gold_revenue total_revenue sum must match CSV-computed
    total within 0.05 BRL (floating-point aggregate tolerance).
    """
    result = gen_client.call_uc_function("fn_revenue_by_state", None)
    actual = sum(r["total_revenue"] for r in result.rows)
    expected = _compute_expected_total_revenue()
    # Tolerance accounts for:
    #   - Double-precision aggregation order in the DB vs in pandas
    #   - Any multi-line review CSV parsing that could shift item rows
    assert abs(actual - expected) < 0.05, (
        f"Revenue mismatch: gold={actual:.2f} vs CSV={expected:.2f} "
        f"(diff {actual - expected:.2f})"
    )


def test_order_count_gold_matches_csv():
    """Distinct delivered order count must match between gold and CSV."""
    result = gen_client.call_uc_function("fn_revenue_by_state", None)
    actual_orders = sum(r["order_count"] for r in result.rows)
    orders = pd.read_csv(f"{DATA_DIR}/olist_orders_dataset.csv")
    expected_orders = int((orders.order_status == "delivered").sum())
    assert actual_orders == expected_orders, (
        f"Order count mismatch: gold={actual_orders} vs CSV={expected_orders}"
    )


def test_parameterised_revenue_in_range_is_less_than_total():
    """
    A date-filtered total (via the parameterised UC function) must be
    strictly less than the all-time total — sanity check that the WHERE
    clause actually filters rather than silently passing through.
    """
    all_time = gen_client.call_uc_function("fn_revenue_by_state", None)
    q1_2018 = gen_client.call_uc_function(
        "fn_revenue_by_date_range", ["2018-01-01", "2018-03-31"]
    )
    t_all = sum(r["total_revenue"] for r in all_time.rows)
    t_q1 = sum(r["total_revenue"] for r in q1_2018.rows)
    assert 0 < t_q1 < t_all, (
        f"Expected 0 < Q1 ({t_q1}) < all-time ({t_all})"
    )
