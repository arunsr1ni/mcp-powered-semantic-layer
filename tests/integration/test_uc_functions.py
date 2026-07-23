"""
Integration test — asserts every UC function registered by notebook 05
is callable with the expected signature. Covers both the parameter-less
VIEWS and the date-parameterised UC SQL FUNCTIONS.
"""

import os
import pytest
from databricks import sql

CATALOG = os.getenv("DATABRICKS_CATALOG", "main")
SCHEMA = os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")

pytestmark = pytest.mark.skipif(
    not os.getenv("DATABRICKS_TOKEN"),
    reason="DATABRICKS_TOKEN not set — needs live UC",
)


@pytest.fixture
def conn():
    c = sql.connect(
        server_hostname=os.environ["DATABRICKS_HOST"],
        http_path=os.environ["DATABRICKS_HTTP_PATH"],
        access_token=os.environ["DATABRICKS_TOKEN"],
    )
    yield c
    c.close()


# Parameter-less: these are UC VIEWS, called like SELECT * FROM schema.name
VIEW_OBJECTS = [
    "fn_total_revenue",
    "fn_average_order_value",
    "fn_avg_delivery_days",
    "fn_on_time_delivery_rate",
    "fn_avg_review_score",
    "fn_positive_review_rate",
    "fn_revenue_by_state",
    "fn_revenue_by_month",
    "fn_revenue_by_category",
    "fn_delivery_days_by_state",
    "fn_satisfaction_by_state",
    "fn_top_sellers",
    "fn_top_products",
]


# Date-parameterised: UC SQL FUNCTIONS, called like
#   SELECT * FROM schema.name('start', 'end')
DATED_FUNCTIONS = [
    "fn_revenue_by_date_range",
    "fn_orders_by_date_range",
]


@pytest.mark.parametrize("name", VIEW_OBJECTS)
def test_view_object_exists_and_queryable(conn, name):
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM `{CATALOG}`.`{SCHEMA}`.`{name}` LIMIT 1")
    rows = cur.fetchall()
    assert len(rows) >= 1, f"{name} returned zero rows"


@pytest.mark.parametrize("name", DATED_FUNCTIONS)
def test_dated_function_callable(conn, name):
    """Call the parameterised function with a real Q1-2018 range."""
    cur = conn.cursor()
    cur.execute(
        f"SELECT * FROM `{CATALOG}`.`{SCHEMA}`.`{name}`('2018-01-01', '2018-03-31') "
        f"LIMIT 1"
    )
    rows = cur.fetchall()
    assert len(rows) >= 1, (
        f"{name}('2018-01-01','2018-03-31') returned zero rows — "
        f"the function may be registered but the WHERE clause didn't match"
    )
