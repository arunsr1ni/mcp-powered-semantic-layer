"""
Generic client — thin wrapper over Databricks' managed MCP servers (UC
Functions, Genie Space, Databricks SQL, Vector Search). The MCP server
in src/tools.py never talks to Databricks directly; every query path
runs through here so the Unity AI Gateway sees every call and the
policies in src/policies.py can be unit-tested in isolation.

Routing logic:
  · Deterministic parameterised metrics  → UC Functions MCP
  · Natural-language fuzzy questions     → Genie Space MCP
  · Raw SQL escape-hatch               → Databricks SQL MCP
  · Semantic search over metadata      → Vector Search MCP

Two runtime modes, switched by env:
  LOCAL   (DATABRICKS_GEN_CLIENT_MODE=local, default in tests/dev)
      calls databricks-sql-connector directly against UC so the unit
      + integration tests don't need managed MCP infrastructure up.
  REMOTE  (DATABRICKS_GEN_CLIENT_MODE=remote — set by Databricks App)
      opens an MCP sub-client to each managed server endpoint under
      the app's OAuth identity. Currently a pseudocode stub; the real
      implementation is one short follow-up once we have access to the
      managed endpoints in the target workspace.

All public methods return plain dataclasses — no SDK types leak — so
callers (tools.py, resources.py, tests) don't depend on any particular
SDK version.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

# Local-mode deps are optional — imported lazily in _connect().
from databricks import sql as dbsql  # type: ignore[import-not-found]


# ── Public data shapes ────────────────────────────────────────────────────
@dataclass
class MetricViewMeta:
    name: str
    metric_view: str  # "{catalog}.{schema}.{name}"
    comment: str
    owner: str | None = None
    dimensions: list[str] = field(default_factory=list)
    measures: list[str] = field(default_factory=list)
    time_grains: list[str] = field(default_factory=list)


@dataclass
class QueryResult:
    rows: list[dict]
    columns: list[str]
    sql_generated: str
    row_count: int = 0

    def __post_init__(self) -> None:
        if not self.row_count:
            self.row_count = len(self.rows)


@dataclass
class ConceptAnswer:
    question: str
    answer_rows: list[dict]
    answer_columns: list[str]
    sql_generated: str
    sources: list[str] = field(default_factory=list)
    row_count: int = 0

    def __post_init__(self) -> None:
        if not self.row_count:
            self.row_count = len(self.answer_rows)


# ── Configuration ─────────────────────────────────────────────────────────
def _mode() -> str:
    return os.getenv("DATABRICKS_GEN_CLIENT_MODE", "local").lower()


def _catalog() -> str:
    return os.getenv("DATABRICKS_CATALOG", "main")


def _schema() -> str:
    return os.getenv("DATABRICKS_SCHEMA", "olist_ecommerce")


def _fq(name: str) -> str:
    """Fully-qualified identifier: <catalog>.<schema>.<name>."""
    return f"`{_catalog()}`.`{_schema()}`.`{name}`"


# ── Connection management (local mode) ───────────────────────────────────
_conn = None


class _NotConfigured(RuntimeError):
    """
    Raised by _connect() when the environment lacks Databricks credentials.
    Tools treat this as 'not available right now' (same as remote-mode
    NotImplementedError) and render a friendly placeholder rather than
    crashing the MCP handler.
    """


def _connect():  # noqa: ANN202
    global _conn
    if _mode() != "local":
        raise _NotConfigured("gen_client: local connection not used in remote mode")
    if _conn is None:
        host = os.getenv("DATABRICKS_HOST")
        http_path = os.getenv("DATABRICKS_HTTP_PATH")
        token = os.getenv("DATABRICKS_TOKEN")
        if not (host and http_path and token):
            raise _NotConfigured(
                "databricks-gen-client (local mode) needs DATABRICKS_HOST, "
                "DATABRICKS_HTTP_PATH, and DATABRICKS_TOKEN in the environment"
            )
        _conn = dbsql.connect(
            server_hostname=host, http_path=http_path, access_token=token
        )
    return _conn


# ── Metric-view discovery ────────────────────────────────────────────────
def list_metric_views(domain: str | None = None) -> list[MetricViewMeta]:
    """
    Return every Metric View in the configured catalog+schema. Pseudocode
    in remote mode:

        payload = {"tool": "list_metric_views",
                   "args": {"catalog": CATALOG, "schema": SCHEMA}}
        return mcp_client_call("uc_functions", payload)

    Local mode: falls back to DESCRIBE-based discovery of Metric Views.
    """
    if _mode() == "remote":
        return _stub("list_metric_views")  # type: ignore[return-value]

    conn = _connect()
    cur = conn.cursor()
    # SHOW METRIC VIEWS was added with Metric Views GA (early 2026).
    # Some clusters still treat them as tables/views; try the native
    # form first, fall back to information_schema if unsupported.
    try:
        cur.execute(f"SHOW METRIC VIEWS IN `{_catalog()}`.`{_schema()}`")
        rows = cur.fetchall()
        cols = [d[0] for d in (cur.description or [])]
    except Exception:
        cur.close()
        fallback = _fallback_list_metric_views()
        if domain is None:
            return fallback
        return [
            m for m in fallback
            if m.metric_view and domain.lower() in m.metric_view.lower()
        ]
    cur.close()

    result: list[MetricViewMeta] = []
    name_idx = cols.index("metric_view_name") if "metric_view_name" in cols else 0
    for r in rows:
        name = r[name_idx]
        meta = describe_metric_view(name)
        if domain is None or (meta.metric_view and domain.lower() in meta.metric_view.lower()):
            result.append(meta)
    return result


def _fallback_list_metric_views() -> list[MetricViewMeta]:
    """
    Discover metric views by naming convention. On workspaces where real
    UC Metric Views can be created (DBR 17+ with the feature enabled),
    they'd be named like revenue_metrics/delivery_metrics. But notebook
    04's CREATE METRIC VIEW DDL fails on Serverless Starter Warehouses
    (unsupported), so notebook 05 registers plain UC VIEWS named
    `fn_*` instead — the actual, always-available fallback. Search for
    BOTH naming conventions so this function works whichever exists.

    UC information_schema tables live at <catalog>.information_schema.tables
    (3-level), not at <catalog>.<schema>.information_schema.tables.
    """
    conn = _connect()
    cur = conn.cursor()
    cur.execute(
        f"SELECT table_name, COALESCE(comment, '') AS comment "
        f"FROM `{_catalog()}`.`information_schema`.`tables` "
        f"WHERE table_schema = '{_schema()}' "
        f"AND (table_name LIKE '%\\_metrics' OR table_name LIKE 'fn\\_%') "
        f"ORDER BY table_name"
    )
    rows = cur.fetchall()
    cur.close()
    return [
        MetricViewMeta(
            name=r[0],
            metric_view=f"`{_catalog()}`.`{_schema()}`.`{r[0]}`",
            comment=r[1] or "",
        )
        for r in rows
    ]


def describe_metric_view(name: str) -> MetricViewMeta:
    """
    DESCRIBE METRIC VIEW EXTENDED <name> (pseudocode in remote mode).
    In local mode, fall back to information_schema for environments
    where the cluster's DBR doesn't support DESCRIBE METRIC VIEW.
    """
    if _mode() == "remote":
        return _stub("describe_metric_view", name=name)  # type: ignore[return-value]

    conn = _connect()
    cur = conn.cursor()
    try:
        cur.execute(f"DESCRIBE METRIC VIEW EXTENDED {_fq(name)}")
        rows = cur.fetchall()
    except Exception:
        cur.close()
        comment = _probe_comment_via_tables(conn, name)
        if not comment:
            comment = _probe_comment_via_function(conn, name)
        return MetricViewMeta(name=name, metric_view=_fq(name), comment=comment)
    cur.close()

    # The DESCRIBE returns key/value-like rows; shape varies across DBR
    # versions. Defensive parsing — any parse failure yields empty fields.
    comment = ""
    measures: list[str] = []
    dimensions: list[str] = []
    for r in rows:
        if len(r) < 2:
            continue
        k, v = str(r[0]).lower(), str(r[1]) if r[1] is not None else ""
        if k == "comment":
            comment = v
        elif "measure" in k:
            measures.append(v)
        elif "dimension" in k:
            dimensions.append(v)
    return MetricViewMeta(
        name=name,
        metric_view=_fq(name),
        comment=comment,
        measures=measures,
        dimensions=dimensions,
    )


# ── Internal: comment-probe helpers (describe_metric_view fallbacks) ────────
def _probe_comment_via_tables(conn, name: str) -> str:
    """Pull the COMMENT from information_schema.tables (covers VIEWs)."""
    cur = conn.cursor()
    try:
        cur.execute(
            f"SELECT comment FROM `{_catalog()}`.`information_schema`.`tables` "
            f"WHERE table_schema = '{_schema()}' AND table_name = ?",
            [name],
        )
        row = cur.fetchone()
        return (row[0] or "") if row else ""
    finally:
        cur.close()


def _probe_comment_via_function(conn, name: str) -> str:
    """
    Pull the COMMENT from DESCRIBE FUNCTION EXTENDED (covers UC SQL
    FUNCTIONS, which don't appear in information_schema.tables on
    some workspaces).
    """
    cur = conn.cursor()
    try:
        cur.execute(f"DESCRIBE FUNCTION EXTENDED {_fq(name)}")
        rows = cur.fetchall()
        # DESCRIBE FUNCTION EXTENDED returns a 'func_desc' column of
        # multi-line strings; one line starts with 'Comment:'.
        for r in rows:
            text = str(r[0]) if r else ""
            for line in text.splitlines():
                if line.strip().startswith("Comment:"):
                    return line.split("Comment:", 1)[1].strip()
        return ""
    except Exception:
        return ""
    finally:
        cur.close()


# ── Query execution — the two main routes ─────────────────────────────────────────
def call_uc_function(
    fn_name: str,
    params: dict[str, Any] | None = None,
) -> QueryResult:
    """
    Invoke a UC SQL function registered by notebook 05. Local mode
    builds an equivalent SELECT from the underlying metric view (UC
    SQL functions are deterministic so the translation is mechanical).
    Pseudocode in remote mode:

        payload = {"tool": "run_uc_function",
                   "args": {"name": f"{catalog}.{schema}.{fn_name}",
                            "params": params}}
        return mcp_client_call("uc_functions", payload)
    """
    if _mode() == "remote":
        return _stub("call_uc_function", fn_name=fn_name, params=params)  # type: ignore[return-value]

    # Local-mode fallback: UC SQL FUNCTIONS are invoked with positional
    # arguments after the fully-qualified name; UC VIEWS need no arguments.
    # Try both shapes and fall back if one fails.
    fq_target = _fq(fn_name)

    # Build ordered positional parameter list
    param_values: list[Any] = []
    if isinstance(params, dict):
        param_values = list(params.values())
    elif isinstance(params, (list, tuple)):
        param_values = list(params)
    placeholders = ",".join(["?"] * len(param_values))
    call_args = f"({placeholders})" if placeholders else "()"

    # Three candidate SQL shapes (Databricks SQL Connector quirk: table-valued
    # UC functions are best called via the fully-qualified path without a
    # TABLE() wrapper, but views need no arguments):
    #   1. SELECT * FROM `catalog`.`schema`.`fn`(args)     — UC FUNCTION case
    #   2. SELECT * FROM TABLE(`catalog`.`schema`.`fn`(args))  — alt UC FUNCTION syntax
    #   3. SELECT * FROM `catalog`.`schema`.`view`            — UC VIEW     case
    sql_fq_args = f"SELECT * FROM {fq_target}{call_args}"
    sql_table = f"SELECT * FROM TABLE({fq_target}{call_args})"
    sql_view = f"SELECT * FROM {fq_target}"

    if param_values:
        # Args supplied — try the parameterised shapes first
        for stmt in (sql_fq_args, sql_table):
            try:
                return _exec_sql(stmt, param_values)
            except Exception:
                continue
        # Both parameterised shapes failed — surface the original error
        # by retrying the most-likely one without a broad try/except.
        return _exec_sql(sql_fq_args, param_values)

    # No args — most likely a VIEW, try that first
    try:
        return _exec_sql(sql_view)
    except Exception as view_err:
        # Could be a no-args UC FUNCTION (unlikely but possible)
        try:
            return _exec_sql(sql_fq_args, [])
        except Exception:
            raise view_err from None


_workspace_client = None  # lazy singleton, mirrors _conn for SQL


def _get_workspace_client():  # noqa: ANN202
    """
    Lazily construct a databricks-sdk WorkspaceClient for Genie calls.
    Genie's SDK surface (GenieAPI.start_conversation_and_wait /
    get_message_query_result_by_attachment) has no SQL-connector
    equivalent, so this is a parallel connection path to _connect().
    """
    global _workspace_client
    if _workspace_client is None:
        host = os.getenv("DATABRICKS_HOST")
        token = os.getenv("DATABRICKS_TOKEN")
        if not (host and token):
            raise _NotConfigured(
                "gen_client (Genie): needs DATABRICKS_HOST and DATABRICKS_TOKEN"
            )
        from databricks.sdk import WorkspaceClient  # local import: optional dep

        _workspace_client = WorkspaceClient(host=f"https://{host}", token=token)
    return _workspace_client


def call_genie_space(
    natural_language_question: str,
    genie_space_id: str | None = None,
) -> ConceptAnswer:
    """
    Ask the Olist Genie Space a natural-language question and return its
    answer as a ConceptAnswer (rows + columns + the generated SQL for
    audit trail).

    Local mode calls the Databricks SDK's GenieAPI directly:
        1. start_conversation_and_wait(space_id, content=question) —
           blocks until Genie finishes composing a response (SQL +
           natural-language summary + suggested follow-ups).
        2. If the response includes a query attachment, fetch the
           tabular result via get_message_query_result_by_attachment.

    Remote mode (Databricks App/managed MCP) is a pseudocode stub — in
    production the Genie Space MCP endpoint
    (https://{workspace}/api/2.0/mcp/genie/{space_id}) is called through
    the managed-MCP sub-client instead of the raw SDK, so the Unity AI
    Gateway sees the call.

    Missing GENIE_SPACE_ID or DB creds → defensive "not configured"
    response (sql_generated has no SELECT keyword, so callers/tests can
    distinguish it from a real answer).
    """
    space_id = genie_space_id or os.getenv("GENIE_SPACE_ID")
    if not space_id:
        return ConceptAnswer(
            question=natural_language_question,
            answer_rows=[],
            answer_columns=[],
            sql_generated="-- Genie Space not configured (GENIE_SPACE_ID missing)",
        )
    if _mode() == "remote":
        return _stub("call_genie_space", q=natural_language_question, id=space_id)  # type: ignore[return-value]

    try:
        w = _get_workspace_client()
    except _NotConfigured:
        return ConceptAnswer(
            question=natural_language_question,
            answer_rows=[],
            answer_columns=[],
            sql_generated=f"-- configure GENIE_SPACE_ID={space_id} and run in remote mode",
        )

    msg = w.genie.start_conversation_and_wait(
        space_id=space_id, content=natural_language_question
    )

    sql_generated = ""
    text_summary = ""
    rows: list[dict] = []
    columns: list[str] = []

    for att in msg.attachments or []:
        if att.query:
            sql_generated = att.query.query or ""
            try:
                result = w.genie.get_message_query_result_by_attachment(
                    space_id=space_id,
                    conversation_id=msg.conversation_id,
                    message_id=msg.id,
                    attachment_id=att.attachment_id,
                )
                stmt = result.statement_response
                if stmt and stmt.manifest and stmt.result:
                    columns = [c.name for c in stmt.manifest.schema.columns]
                    data = stmt.result.data_array or []
                    rows = [dict(zip(columns, row)) for row in data]
            except Exception:
                # Row fetch failed but we still have the SQL — degrade
                # gracefully rather than losing the whole answer.
                pass
        if att.text:
            text_summary = att.text.content or text_summary

    # If Genie answered in prose only (no SQL attachment), surface that
    # text as the "generated SQL" field's fallback so callers still get
    # something auditable, but keep it distinguishable (no SELECT).
    if not sql_generated and text_summary:
        sql_generated = f"-- Genie text answer (no SQL attachment): {text_summary}"

    return ConceptAnswer(
        question=natural_language_question,
        answer_rows=rows,
        answer_columns=columns,
        sql_generated=sql_generated,
        sources=[space_id],
    )


# ── Generic helpers ───────────────────────────────────────────────────────
def list_gold_tables() -> list[dict[str, str]]:
    """Catalog discovery for resources.schema_overview()."""
    if _mode() == "remote":
        return _stub("list_gold_tables")  # type: ignore[return-value]
    conn = _connect()
    cur = conn.cursor()
    cur.execute(
        f"SELECT table_name, COALESCE(comment, '') AS comment "
        f"FROM `{_catalog()}`.`information_schema`.`tables` "
        f"WHERE table_schema = '{_schema()}' AND table_name LIKE 'gold\\_%'"
    )
    rows = cur.fetchall()
    cur.close()
    return [{"name": r[0], "comment": r[1] or ""} for r in rows]


def query_raw(sql: str, params: list[Any] | None = None) -> QueryResult:
    """Escape-hatch: direct SQL via Databricks SQL MCP (or local JDBC)."""
    return _exec_sql(sql, params)


def vector_search(query_text: str, top_k: int = 5) -> list[dict]:
    """Vector Search MCP → semantic search over documentation/metadata."""
    # Stub: Vector Search wiring is a separate follow-up (needs VS endpoint +
    # embedding model). The resource layer falls back to SQL LIKE when this
    # returns empty.
    return _stub("vector_search", q=query_text, k=top_k)  # type: ignore[return-value]


# ── Internal: SQL execution in local mode ─────────────────────────────────
def _exec_sql(
    sql_stmt: str, params: list[Any] | tuple[Any, ...] | dict[str, Any] | None = None
) -> QueryResult:
    conn = _connect()
    cur = conn.cursor()
    # Databricks SQL connector accepts positional `?` params as a list/tuple,
    # or no params at all. Debug-print the statement so a live-Databricks
    # failure is easier to diagnose from the app logs.
    try:
        if params:
            cur.execute(sql_stmt, params)
        else:
            cur.execute(sql_stmt)
    except Exception as e:
        print(
            f"[gen_client·_exec_sql] FAILED\n"
            f"  sql:    {sql_stmt}\n"
            f"  params: {params!r}\n"
            f"  err:    {e.__class__.__name__}: {e}",
            flush=True,
        )
        raise
    cols = [d[0] for d in (cur.description or [])]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    cur.close()
    return QueryResult(rows=rows, columns=cols, sql_generated=sql_stmt)


# ── Internal: remote-mode stub (until managed endpoints are reachable) ────
def _stub(what: str, **kwargs: Any) -> Any:  # noqa: ANN401
    return NotImplementedError(
        f"gen_client.{what}(): remote managed-MCP call not yet implemented. "
        f"Args={kwargs}. Configure DATABRICKS_GEN_CLIENT_MODE=local for a "
        f"working fallback, or implement the managed-MCP sub-client call."
    )
