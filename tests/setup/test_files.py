"""Setup adds its own lines and damages nothing else."""

import json
import os
import sys
import tomllib

import pytest

from project_brain.helper.config import ProjectConfig
from project_brain.setup.files import END, START, apply_setup

CONFIG = ProjectConfig(server="https://brain.example.com", project_id="0123456789", name="fest-app")
OURS = {"command": "brain", "args": ["mcp"]}


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return folder


def put(root, name, content):
    path = root / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def everything(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def setup(root, **options):
    return {c.file: c for c in apply_setup(root, CONFIG, **options)}


def test_new_project_gets_every_file(root):
    changes = setup(root)
    assert set(changes) == {
        ".brain/project.json", ".mcp.json", ".codex/config.toml", "AGENTS.md", "CLAUDE.md",
    }  # fmt: skip
    assert {c.action for c in changes.values()} == {"created"}
    assert json.loads((root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["brain"] == OURS
    codex = tomllib.loads((root / ".codex/config.toml").read_text(encoding="utf-8"))
    assert codex["mcp_servers"]["brain"] == OURS
    for name in ("AGENTS.md", "CLAUDE.md"):
        assert "call get_context" in (root / name).read_text(encoding="utf-8")


def test_antigravity_is_optional(root):
    setup(root, antigravity=True)
    file = root / ".agents" / "mcp_config.json"
    assert json.loads(file.read_text(encoding="utf-8"))["mcpServers"]["brain"] == OURS


@pytest.mark.parametrize(
    "before",
    [b"# Rules\r\n\r\nUse tabs.\r\n", "# नियम\n\nUse tabs.".encode(), b"One line\n", b"\n\n"],
)
def test_existing_text_is_untouched(root, before):
    file = put(root, "AGENTS.md", before)
    setup(root)
    after = file.read_bytes()
    assert after.startswith(before) and START.encode() in after
    if b"\r\n" in before:
        assert after.count(b"\n") == after.count(b"\r\n")


def test_running_twice_changes_nothing(root):
    put(root, "CLAUDE.md", b"# Mine\r\n")
    put(root, ".mcp.json", '{"mcpServers": {"other": {"command": "x"}}}')
    put(root, ".codex/config.toml", 'model = "x"\n')
    setup(root, antigravity=True)
    before = everything(root)
    changes = setup(root, antigravity=True)
    assert everything(root) == before
    assert {c.action for c in changes.values()} == {"unchanged"}


def test_old_block_is_updated_in_place(root):
    file = put(root, "AGENTS.md", f"Before\n\n{START}\nold words\n{END}\n\nAfter\n")
    assert setup(root)["AGENTS.md"].action == "updated"
    text = file.read_text(encoding="utf-8")
    assert text.startswith(f"Before\n\n{START}\n") and text.endswith(f"\n{END}\n\nAfter\n")
    assert "old words" not in text and text.count(START) == 1


@pytest.mark.parametrize("broken", [START, END, f"{END}\n{START}", f"{START}\n{START}\n{END}"])
def test_broken_markers_are_left_alone(root, broken):
    file = put(root, "AGENTS.md", f"Mine\n{broken}\nAlso mine\n")
    before = file.read_bytes()
    change = setup(root)["AGENTS.md"]
    assert file.read_bytes() == before
    assert change.action == "manual" and "get_context" in change.snippet


def test_other_mcp_servers_are_kept(root):
    put(root, ".mcp.json", '{\n    "mcpServers": {"db": {"command": "é"}},\n    "z": 1\n}\n')
    toml = '# my comment\nmodel = "x"\n\n[mcp_servers.db]\ncommand = "x"'
    put(root, ".codex/config.toml", toml)
    setup(root)
    text = (root / ".mcp.json").read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["mcpServers"] == {"db": {"command": "é"}, "brain": OURS} and data["z"] == 1
    assert "é" in text and '\n    "z"' in text  # same letters, same indentation
    after = (root / ".codex/config.toml").read_text(encoding="utf-8")
    assert after.startswith(toml)
    assert set(tomllib.loads(after)["mcp_servers"]) == {"db", "brain"}


@pytest.mark.parametrize(
    "name, content",
    [
        (".mcp.json", "{oops"),
        (".mcp.json", "[]"),
        (".mcp.json", '{"mcpServers": []}'),
        (".mcp.json", '{"a": 1, "a": 2}'),
        (".mcp.json", ""),
        (".codex/config.toml", "= oops"),
        (".codex/config.toml", 'mcp_servers = {db = {command = "x"}}\n'),
        ("AGENTS.md", b"\xff\xfe\x00"),
    ],
)
def test_file_we_cannot_edit_safely_is_left_alone(root, name, content):
    file = put(root, name, content)
    before = file.read_bytes()
    change = setup(root)[name]
    assert file.read_bytes() == before
    assert change.action == "manual" and change.snippet


def test_different_server_named_brain_is_left_alone(root):
    put(root, ".mcp.json", '{"mcpServers": {"brain": {"command": "other"}}}')
    put(root, ".codex/config.toml", '[mcp_servers.brain]\ncommand = "other"\n')
    before = everything(root)
    changes = setup(root)
    assert everything(root).items() >= before.items()
    assert changes[".mcp.json"].action == changes[".codex/config.toml"].action == "manual"


def test_full_path_to_brain_counts_as_ours(root):
    """Some people need this when the agent can't find the command."""
    entry = {"command": "/opt/bin/brain", "args": ["mcp"], "env": {"A": "b"}}
    put(root, ".mcp.json", json.dumps({"mcpServers": {"brain": entry}}))
    assert setup(root)[".mcp.json"].action == "unchanged"


def test_linked_claude_md_gets_one_block(root):
    put(root, "AGENTS.md", "# Rules\n")
    (root / "CLAUDE.md").symlink_to("AGENTS.md")
    setup(root)
    assert (root / "CLAUDE.md").is_symlink()
    assert (root / "AGENTS.md").read_text(encoding="utf-8").count(START) == 1


def test_claude_md_that_includes_agents_md_needs_no_block(root):
    put(root, "CLAUDE.md", "@AGENTS.md\n")
    setup(root)
    assert (root / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"


def test_links_out_of_the_project_are_not_followed(root, tmp_path):
    """A linked .codex folder could be the person's own settings."""
    personal = tmp_path / "personal"
    personal.mkdir()
    (personal / "config.toml").write_text("mine = 1\n", encoding="utf-8")
    (root / ".codex").symlink_to(personal)
    assert setup(root)[".codex/config.toml"].action == "manual"
    assert (personal / "config.toml").read_text(encoding="utf-8") == "mine = 1\n"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_file_permissions_are_kept(root):
    file = put(root, "AGENTS.md", "x\n")
    os.chmod(file, 0o640)
    setup(root)
    assert file.stat().st_mode & 0o777 == 0o640
