"""
Databricks SQL Connector client.

Supports Unity Catalog 3-level namespace:  catalog.schema.table
All Bronze/Silver/Gold tables are Delta format registered in UC.
"""

import os
from contextlib import contextmanager
from typing import Generator

from databricks import sql
from databricks.sql.client import Connection
from dotenv import load_dotenv

load_dotenv()


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def get_connection() -> Connection:
    """Create a new Databricks SQL connection using .env credentials."""
    host = os.getenv("DATABRICKS_HOST")
    http_path = os.getenv("DATABRICKS_HTTP_PATH")
    token = os.getenv("DATABRICKS_TOKEN")

    if not all([host, http_path, token]):
        raise RuntimeError(
            "Missing Databricks credentials.\n"
            "Set DATABRICKS_HOST, DATABRICKS_HTTP_PATH, and DATABRICKS_TOKEN in .env\n"
            "See .env.example for details."
        )

    return sql.connect(
        server_hostname=host,
        http_path=http_path,
        access_token=token,
    )


@contextmanager
def managed_connection() -> Generator[Connection, None, None]:
    """Context manager that auto-closes the Databricks connection."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def execute_sql(conn: Connection, statement: str) -> None:
    """Execute a single SQL statement (DDL / DML)."""
    cursor = conn.cursor()
    try:
        cursor.execute(statement)
    finally:
        cursor.close()


def execute_sql_fetchall(conn: Connection, statement: str) -> list:
    """Execute a SQL statement and return all rows."""
    cursor = conn.cursor()
    try:
        cursor.execute(statement)
        return cursor.fetchall()
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Unity Catalog namespace helpers
# ---------------------------------------------------------------------------

def get_catalog() -> str:
    """Return the Unity Catalog name from env (default: main)."""
    return os.getenv("DATABRICKS_CATALOG", "main")


def get_schema() -> str:
    """Return the schema name from env (default: olist_ecommerce)."""
    return os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")


def full_table(table_name: str) -> str:
    """
    Build a 3-level Unity Catalog reference: catalog.schema.table

    Used everywhere in DDL and DML to ensure tables are registered
    in Unity Catalog (required for Genie Space, UC Functions, Vector Search,
    and the Semantic Layer governance features).
    """
    return f"`{get_catalog()}`.`{get_schema()}`.`{table_name}`"


def uc_namespace() -> str:
    """Return catalog.schema (without table) for USE CATALOG / USE SCHEMA."""
    return f"`{get_catalog()}`.`{get_schema()}`"


def ensure_schema(conn: Connection) -> None:
    """
    Create the Unity Catalog schema if it doesn't exist.

    Equivalent to:
        CREATE SCHEMA IF NOT EXISTS <catalog>.<schema>
    """
    catalog = get_catalog()
    schema = get_schema()

    cursor = conn.cursor()
    try:
        cursor.execute(f"USE CATALOG `{catalog}`")
        cursor.execute(f"CREATE SCHEMA IF NOT EXISTS `{schema}`")
        print(f"  ✅ Unity Catalog namespace: `{catalog}`.`{schema}`")
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Storage / Delta helpers
# ---------------------------------------------------------------------------

def get_storage_location() -> str | None:
    """Return optional external storage path (DBFS/S3/ADLS). None = managed."""
    return os.getenv("DATABRICKS_STORAGE_LOCATION") or None


def delta_location_clause(table_name: str) -> str:
    """
    Build a LOCATION clause for Delta table DDL.

    Returns an empty string for managed tables (no LOCATION).
    """
    base = get_storage_location()
    if base:
        base = base.rstrip("/")
        return f"LOCATION '{base}/{table_name}'"
    return ""


# ---------------------------------------------------------------------------
# Governance / UC metadata helpers
# ---------------------------------------------------------------------------

def get_table_comment(table_name: str, description: str) -> str:
    """
    Build a COMMENT clause for Delta table DDL.

    Comments surface in Unity Catalog metadata, Genie Space descriptions,
    and the Semantic Layer synonym resolver.
    """
    prefix = os.getenv("TABLE_COMMENT_PREFIX", "Olist E-Commerce")
    full_comment = f"{prefix} — {description}"
    return f"COMMENT '{full_comment}'"


def tag_table(conn: Connection, table_name: str, tags: dict[str, str]) -> None:
    """
    Add Unity Catalog tags to a table.

    Tags are used by:
    - Certification Engine  (certified=true / data_quality=high)
    - Metric Catalog        (metric_type=revenue / domain=ecommerce)
    - RLS Policy Injection  (access_level=public / restricted)
    - Genie Space discovery (domain=ecommerce / layer=gold)
    """
    ft = full_table(table_name)
    cursor = conn.cursor()
    try:
        for key, value in tags.items():
            cursor.execute(f"ALTER TABLE {ft} SET TAGS ('{key}' = '{value}')")
    except Exception as e:
        # Tags may not be supported on all UC tiers — log but don't fail
        print(f"    ⚠️  Could not set tags on {table_name}: {e}")
    finally:
        cursor.close()


def is_certification_enabled() -> bool:
    return os.getenv("ENABLE_CERTIFICATION", "true").lower() in ("true", "1", "yes")
