"""
Shared FastMCP instance for the mcp-olist server.

Why a separate module? tools.py, resources.py, and prompts.py all
register handlers on the same `mcp` object, and server.py runs the
event loop. If server.py held the instance and re-imported those
modules (to trigger registration), Python's import order would have
them import back into server.py before `mcp` was defined — circular
ImportError.

Keeping the instance in a leaf module with no intra-package imports
breaks the cycle cleanly. Every file in src/ can `from src._mcp
import mcp` without depending on server.py's execution state.
"""

# FastMCP is bundled inside the `mcp` SDK (v1.28+). Do NOT install a
# separate `fastmcp` package — that name was retired when Anthropic
# merged the high-level API back into the core SDK.
from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]


mcp = FastMCP(
    name="mcp-olist",
    stateless_http=True,
    instructions=(
        "Olist Brazilian E-Commerce governed semantic layer on Databricks. "
        "Use list_metrics to discover metrics, describe_metric to read "
        "their definition + certification badge, and query_metric to "
        "fetch data. compare_periods runs two queries + delta %. "
        "resolve_synonym is a pure diagnostic with no DB hit."
    ),
)
