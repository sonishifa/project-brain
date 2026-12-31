"""The helper must start in the agent's folder and know which agent started it."""

import json
import sys

import anyio
import pytest
from mcp import Client, Implementation, StdioServerParameters


async def call_where_am_i(folder, mode):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from project_brain.cli import main; main()", "mcp"],
        cwd=folder,
    )
    client_info = Implementation(name="test-client", version="1.0")
    with anyio.fail_after(20):
        async with Client(server, mode=mode, client_info=client_info) as client:
            tools = (await client.list_tools()).tools
            result = await client.call_tool("where_am_i", {})
    return json.loads(result.content[0].text), tools


# Agents use either the newer "discover" start or the older "initialize" one.
@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_helper_reports_folder_and_agent(tmp_path, mode):
    folder = tmp_path / "project" / "subfolder"
    folder.mkdir(parents=True)

    result, tools = anyio.run(call_where_am_i, folder, mode)

    assert result["cwd"] == str(folder.resolve())
    assert result["agent"] == "test-client"
    # Without this label Codex asks a person to approve every call.
    assert tools[0].annotations.read_only_hint is True
