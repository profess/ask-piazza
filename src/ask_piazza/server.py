from importlib.metadata import version

from fastmcp import FastMCP

from ask_piazza.mcp_prompts import (
    SERVER_INSTRUCTIONS,
    register_piazza_prompts,
)
from ask_piazza.mcp_tools import register_piazza_tools
from ask_piazza.services.piazza import get_piazza_service


mcp = FastMCP(
    "ask-piazza",
    version=version("ask-piazza"),
    instructions=SERVER_INSTRUCTIONS,
    strict_input_validation=True,
    mask_error_details=True,
)
register_piazza_tools(mcp, lambda: get_piazza_service())
register_piazza_prompts(mcp)


async def main():
    """Run the MCP server over standard input and output streams."""
    # Disabling the banner also skips FastMCP's PyPI update check.
    await mcp.run_async(transport="stdio", show_banner=False)
