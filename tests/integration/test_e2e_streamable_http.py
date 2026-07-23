"""
End-to-end verification of the Streamable HTTP MCP transport.

Boots the FastMCP server as a Starlette ASGI app under uvicorn on an
ephemeral localhost port, then connects a real MCP client over HTTP
and exercises the full MCP protocol.

The whole module runs inside a single server lifecycle (one uvicorn
start / one teardown) so we don't fight ASGI-app reuse bugs between
tests. All assertions live in one pytest function; the helper methods
below are scenario runners, not test cases.

Run from CI, or manually:

    PYTHONPATH=. pytest tests/integration/test_e2e_streamable_http.py -v
"""

import asyncio
import socket
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

# Import order matters: registering tools must happen before we ask the
# ASGI app for its handler graph.
import src.server  # noqa: F401
from src._mcp import mcp


# ── Uvicorn runner in a background thread ────────────────────────────────
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def _running_server():
    """
    Start uvicorn in a daemon thread with the FastMCP ASGI app.
    Yields the HTTP URL; tears down and joins the thread on exit.
    """
    port = _free_port()
    config = uvicorn.Config(
        mcp.streamable_http_app(),
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait for socket bind + first accept
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                break
        except OSError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=5)
        pytest.fail(f"uvicorn did not come up on port {port} within 15s")

    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


# ── The one e2e test ─────────────────────────────────────────────────────
@pytest.mark.integration
def test_streamable_http_mcp_server_end_to_end() -> None:
    """
    Single server lifecycle; four scenarios share it:

    1. tools/list — all 5 names present
    2. prompts/list + resources/list + resource templates — full inventory
    3. tools/call resolve_synonym('AOV') — real canonical id over the wire
    4. Stateless sessions: two sequential clients on the same URL get
       independent sessions (no state leaks between them)
    """
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def scenario_1_list_tools(url: str) -> list[str]:
        async with streamable_http_client(url) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                return sorted(t.name for t in tools.tools)

    async def scenario_2_inventory(url: str):
        async with streamable_http_client(url) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                prompts = await s.list_prompts()
                resources = await s.list_resources()
                templates = await s.list_resource_templates()
                return (
                    sorted(p.name for p in prompts.prompts),
                    sorted(str(x.uri) for x in resources.resources),
                    sorted(str(x.uriTemplate) for x in templates.resourceTemplates),
                )

    async def scenario_3_call_resolve(url: str, term: str) -> str:
        async with streamable_http_client(url) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool("resolve_synonym", {"term": term})
                return str(res.content[0].text)

    async def scenario_4_two_sessions(url: str) -> tuple[str, str]:
        async def one(term: str) -> str:
            async with streamable_http_client(url) as (r, w, _):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    res = await s.call_tool("resolve_synonym", {"term": term})
                    return str(res.content[0].text)

        return await asyncio.gather(one("AOV"), one("late delivery rate"))

    with _running_server() as url:
        # Scenario 1
        tool_names = asyncio.run(scenario_1_list_tools(url))
        assert tool_names == [
            "compare_periods",
            "describe_metric",
            "list_metrics",
            "query_metric",
            "resolve_synonym",
        ], f"tools: {tool_names}"

        # Scenario 2
        prompts, resources, templates = asyncio.run(scenario_2_inventory(url))
        assert prompts == [
            "business_review",
            "data_quality_audit",
            "seller_diagnosis",
            "trend_analysis",
        ]
        assert "catalog://metrics" in resources and "schema://olist" in resources
        assert templates == ["lineage://{metric_name}"]

        # Scenario 3 — exact canonical id, not a "did you mean..." suggestion
        out_aov = asyncio.run(scenario_3_call_resolve(url, "AOV"))
        assert "✅" in out_aov
        assert "revenue_metrics.avg_order_value" in out_aov

        # Scenario 4 — two fully independent sessions over the wire
        r1, r2 = asyncio.run(scenario_4_two_sessions(url))
        assert "avg_order_value" in r1
        assert "late_delivery_rate" in r2


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s", "-m", "integration"])
