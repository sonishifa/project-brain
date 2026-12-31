"""The tools may gain fields, but must keep working for agents that know today's."""

import json
from pathlib import Path

import anyio
import pytest
from mcp import Client

from project_brain.helper.mcp_server import Session, build_server

SAVED = json.loads(Path(__file__).with_name("tools_v1.json").read_text(encoding="utf-8"))
LABELS = ("read_only_hint", "destructive_hint", "open_world_hint")


async def read_tools(folder):
    async with Client(build_server(Session(folder))) as client:
        return (await client.list_tools()).tools


def describe(tool):
    """Only what callers depend on. Descriptions may be reworded."""
    fields = tool.input_schema["properties"]
    return {
        "labels": {name: getattr(tool.annotations, name) for name in LABELS},
        "required": sorted(tool.input_schema.get("required", [])),
        "fields": {
            name: sorted(part["type"] for part in field.get("anyOf", [field]))
            for name, field in fields.items()
        },
    }


@pytest.fixture(scope="module")
def tools(tmp_path_factory):
    found = anyio.run(read_tools, tmp_path_factory.mktemp("empty"))
    return {tool.name: describe(tool) for tool in found}


def test_no_tool_was_added_or_removed(tools):
    assert set(tools) == set(SAVED)


@pytest.mark.parametrize("name", SAVED)
def test_tool_still_works_for_older_agents(tools, name):
    saved, now = SAVED[name], tools[name]
    assert now["labels"] == saved["labels"]
    assert set(now["required"]) <= set(saved["required"]), "a new field can't be required"
    for field, types in saved["fields"].items():
        assert set(now["fields"].get(field, [])) >= set(types), f"{field} is missing or changed"
