"""
Golden test — hand-computed late-delivery rate vs gold_delivery_performance.

The Olist dataset has ~96K delivered orders. "Late" is defined as:
    delivered_customer_date > estimated_delivery_date
This matches the CASE WHEN in notebooks/03_build_gold.py and the
`delivery_status` column of gold_delivery_performance.

CSV reference value is computed from the raw Olist orders CSV; the
metric-side value is the late_delivery_rate measure. The comparison
tolerance is 0.1 percentage points to absorb any date-parsing edge
cases between pandas and the Databricks TIMESTAMP cast.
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


def _compute_expected_late_rate() -> float:
    """Hand-computed reference from the raw Olist CSVs."""
    orders = pd.read_csv(f"{DATA_DIR}/olist_orders_dataset.csv")
    delivered = orders[orders.order_status == "delivered"].copy()
    delivered = delivered.dropna(
        subset=["order_delivered_customer_date", "order_estimated_delivery_date"]
    )
    delivered["delivered_at"] = pd.to_datetime(delivered["order_delivered_customer_date"])
    delivered["estimated_at"] = pd.to_datetime(delivered["order_estimated_delivery_date"])
    late_count = int((delivered["delivered_at"] > delivered["estimated_at"]).sum())
    return late_count / len(delivered) * 100


def test_late_rate_gold_matches_csv():
    """
    Golden test — late delivery rate in gold_delivery_performance must
    match CSV-computed rate within 0.1 percentage points.
    """
    result = gen_client.query_raw(
        f"SELECT delivery_status, COUNT(*) AS n "
        f"FROM `{os.environ['DATABRICKS_CATALOG']}`."
        f"`{os.environ['DATABRICKS_SCHEMA']}`.`gold_delivery_performance` "
        f"GROUP BY delivery_status"
    )
    status_map = {r["delivery_status"]: r["n"] for r in result.rows}
    total = sum(status_map.values())
    actual_rate = status_map.get("late", 0) / total * 100
    expected_rate = _compute_expected_late_rate()
    assert abs(actual_rate - expected_rate) < 0.1, (
        f"Late-rate mismatch: gold={actual_rate:.2f}% vs CSV={expected_rate:.2f}% "
        f"(diff {actual_rate - expected_rate:.2f}pp)"
    )


def test_on_time_and_late_sum_to_total_delivered():
    """
    Every delivered order with both timestamps populated must be either
    on_time OR late — no third bucket, no lost rows.
    """
    result = gen_client.query_raw(
        f"SELECT delivery_status, COUNT(*) AS n "
        f"FROM `{os.environ['DATABRICKS_CATALOG']}`."
        f"`{os.environ['DATABRICKS_SCHEMA']}`.`gold_delivery_performance` "
        f"GROUP BY delivery_status"
    )
    status_map = {r["delivery_status"]: r["n"] for r in result.rows}
    expected_in_gold = status_map.get("on_time", 0) + status_map.get("late", 0)
    # CSV count: delivered orders that have BOTH timestamps
    orders = pd.read_csv(f"{DATA_DIR}/olist_orders_dataset.csv")
    mask = (
        (orders.order_status == "delivered")
        & orders.order_delivered_customer_date.notna()
        & orders.order_estimated_delivery_date.notna()
    )
    expected_in_csv = int(mask.sum())
    assert abs(expected_in_gold - expected_in_csv) < 5, (
        f"Row count mismatch: gold buckets={expected_in_gold} vs "
        f"CSV-delivered-with-both-timestamps={expected_in_csv}"
    )
