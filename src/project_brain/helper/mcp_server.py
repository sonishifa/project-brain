"""The local helper that coding agents start and talk to over MCP.

Stdout carries MCP messages, so nothing here may print to it.
"""

import json
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

# Labels tell agents what a tool can do. Codex asks a person to approve every
# call to a tool that isn't labelled.
READ_ONLY = ToolAnnotations(read_only_hint=True)


def agent_name(ctx: Context) -> str:
    """The name the connected agent gave itself, such as "claude-code"."""
    params = ctx.session.client_params
    return params.client_info.name if params else "unknown"


def run_mcp(start: Path) -> None:
    """Serve one agent until it disconnects. `start` is where it was opened."""
    server = MCPServer("project-brain")

    @server.tool(annotations=READ_ONLY)
    def where_am_i(ctx: Context) -> str:
        """Report the folder the helper started in and the agent using it."""
        return json.dumps({"cwd": str(start.resolve()), "agent": agent_name(ctx)})

    server.run("stdio")
