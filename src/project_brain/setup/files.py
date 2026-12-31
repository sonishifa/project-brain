"""Connects a project folder to the brain by editing its files with care.

Only our own entry or marked block is changed. If a file can't be edited
safely, it is left alone and the person is told what to add.
"""

import json
import os
import re
import shutil
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from project_brain.helper.config import PROJECT_FILE, ProjectConfig
from project_brain.helper.mcp_server import INSTRUCTIONS

START = "<!-- project-brain:start -->"
END = "<!-- project-brain:end -->"
BLOCK = f"{START}\n{INSTRUCTIONS}\n{END}"

ENTRY = {"command": "brain", "args": ["mcp"]}
JSON_SNIPPET = json.dumps({"mcpServers": {"brain": ENTRY}}, indent=2)
TOML_SNIPPET = '[mcp_servers.brain]\ncommand = "brain"\nargs = ["mcp"]'


class SetupChange(BaseModel):
    file: str
    action: Literal["created", "updated", "unchanged", "manual"]
    snippet: str | None = None  # for "manual": what the person should add


class CannotEdit(Exception):
    """This file can't be changed without a risk of damaging it."""


def apply_setup(
    root: Path, config: ProjectConfig, antigravity: bool = False, dry_run: bool = False
) -> list[SetupChange]:
    """With dry_run, only report what would change."""
    settings = config.model_dump_json(indent=2)
    changes = [
        edit(root, PROJECT_FILE.as_posix(), lambda _: settings + "\n", settings, dry_run),
        edit(root, ".mcp.json", add_to_json, JSON_SNIPPET, dry_run),
        edit(root, ".codex/config.toml", add_to_toml, TOML_SNIPPET, dry_run),
        edit(root, "AGENTS.md", add_block, BLOCK, dry_run),
        edit(root, "CLAUDE.md", add_block_for_claude, BLOCK, dry_run),
    ]
    if antigravity:
        changes.append(edit(root, ".agents/mcp_config.json", add_to_json, JSON_SNIPPET, dry_run))
    return changes


def edit(
    root: Path, name: str, change: Callable[[str | None], str], snippet: str, dry_run: bool
) -> SetupChange:
    """`change` gets the file's text, or None if there is no file."""
    try:
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()):
            raise CannotEdit  # a link to somewhere else, perhaps personal settings
        before = path.read_bytes().decode() if path.exists() else None
        windows = before is not None and "\r\n" in before
        text = before.replace("\r\n", "\n") if windows else before
        after = change(text)
        if after == text:
            return SetupChange(file=name, action="unchanged")
        if windows:
            if re.search(r"(?<!\r)\n", before):
                raise CannotEdit  # mixed line endings can't be put back
            after = after.replace("\n", "\r\n")
        if not dry_run:
            write(path, after)
    except (CannotEdit, OSError, UnicodeDecodeError):
        return SetupChange(file=name, action="manual", snippet=snippet)
    return SetupChange(file=name, action="created" if before is None else "updated")


def write(path: Path, text: str) -> None:
    """Replace a file in one step, so a crash can't leave half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".brain-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(text.encode())
        if path.exists():
            shutil.copymode(path, temporary)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


# --- Settings -------------------------------------------------------------


def is_ours(entry: Any) -> bool:
    """A full path or extra options are fine, as long as it runs `brain mcp`."""
    return (
        isinstance(entry, dict)
        and Path(str(entry.get("command"))).stem == "brain"
        and entry.get("args") == ["mcp"]
    )


def has_our_entry(servers: Any) -> bool:
    if not isinstance(servers, dict):
        raise CannotEdit
    if "brain" not in servers:
        return False
    if not is_ours(servers["brain"]):
        raise CannotEdit  # another tool uses this name
    return True


def without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise CannotEdit  # writing it back would lose one of them
    return dict(pairs)


def add_to_json(text: str | None) -> str:
    if text is None:
        return JSON_SNIPPET + "\n"
    try:
        data = json.loads(text, object_pairs_hook=without_repeats)
    except ValueError:
        raise CannotEdit from None
    if not isinstance(data, dict):
        raise CannotEdit
    if has_our_entry(data.setdefault("mcpServers", {})):
        return text
    data["mcpServers"]["brain"] = ENTRY
    indent = re.search(r"\n([ \t]+)", text)
    ending = "\n" if text.endswith("\n") else ""
    return json.dumps(data, indent=indent[1] if indent else 2, ensure_ascii=False) + ending


def add_to_toml(text: str | None) -> str:
    """Python can read TOML but not write it, so add our lines at the end."""
    if text is None:
        return TOML_SNIPPET + "\n"
    try:
        data = tomllib.loads(text)
        if has_our_entry(data.setdefault("mcp_servers", {})):
            return text
        after = append(text, TOML_SNIPPET)
        data["mcp_servers"]["brain"] = ENTRY
        if tomllib.loads(after) != data:
            raise CannotEdit
    except tomllib.TOMLDecodeError:
        raise CannotEdit from None
    return after


# --- Instructions ---------------------------------------------------------


def add_block(text: str | None) -> str:
    if text is None:
        return BLOCK + "\n"
    if START not in text and END not in text:
        return append(text, BLOCK)
    start, end = text.find(START), text.find(END)
    if text.count(START) != 1 or text.count(END) != 1 or end < start:
        raise CannotEdit
    return text[:start] + BLOCK + text[end + len(END) :]


def add_block_for_claude(text: str | None) -> str:
    # Claude Code includes files named like this, so it already sees the block.
    if text and START not in text and re.search(r"^@(\./)?AGENTS\.md\s*$", text, re.MULTILINE):
        return text
    return add_block(text)


def append(text: str, addition: str) -> str:
    gap = "" if not text or text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n"
    return f"{text}{gap}{addition}\n"
