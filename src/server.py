"""
FastMCP entrypoint for the thin custom MCP server that sits in front of
Databricks' managed MCP servers (UC Functions, Genie Space, Databricks SQL,
Vector Search).

This server exists only to fill the three gaps Databricks does not ship
natively:
  1. synonym resolution before the call (src/synonym_resolver.py)
  2. certification badges on every response (src/certification.py)
  3. reusable prompt templates for governed analytical workflows
     (src/prompts.py)

Transport: Streamable HTTP (NOT stdio) because this runs as a Databricks
App with OAuth passthrough. Stateless per the spec.

The actual tools, resources, and prompts are each in their own module
(src/tools.py, src/resources.py, src/prompts.py) and self-register on
import. We trigger those imports here to make sure they run once before
the server loop starts.
"""

from src._mcp import mcp  # noqa: F401  — re-exported for convenience

# Import the handler modules. Each module runs `@mcp.tool()` /
# `@mcp.resource()` / `@mcp.prompt()` decorators at import time, which
# registers the handler on the shared mcp instance defined in src._mcp.
import src.tools       # noqa: F401
import src.resources  # noqa: F401
import src.prompts    # noqa: F401


def main() -> None:
    """
    Streamable HTTP — required transport for Databricks App. The
    stateless_http=True flag is set on the FastMCP constructor in
    src/_mcp.py (the `run()` signature in mcp 1.28 doesn't take it).
    """
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
