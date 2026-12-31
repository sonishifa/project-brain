"""Finds setup problems and says how to fix each one. It only reads."""

import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import httpx2 as httpx
from pydantic import BaseModel

from project_brain.helper.client import Refused
from project_brain.helper.config import (
    ConfigError,
    ProjectConfig,
    find_project,
    get_token,
    is_this_computer,
)
from project_brain.helper.queue import Queue
from project_brain.models import Context
from project_brain.setup.files import apply_setup

# What macOS gives an app that is opened from its icon.
APP_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


class Check(BaseModel):
    name: str
    status: Literal["ok", "info", "warning", "problem"]
    fix: str | None = None


def run_doctor(start: Path, environ: Mapping[str, str]) -> list[Check]:
    checks = check_command(environ)
    try:
        found = find_project(start)
    except ConfigError as e:
        return [*checks, problem("project", f"{e} Restore the file from Git.")]
    if found is None:
        fix = "This folder isn't connected. Run brain init to start a project, or clone a "
        return [*checks, problem("project", fix + "teammate's project and run brain join in it.")]
    root, config = found
    return [
        *checks,
        ok("project"),
        check_files(root, config),
        *check_shared(root),
        *check_server(config),
        *check_queue(config),
        check_claude(root),
        check_codex(root, environ),
    ]


def ok(name: str) -> Check:
    return Check(name=name, status="ok")


def problem(name: str, fix: str) -> Check:
    return Check(name=name, status="problem", fix=fix)


def warning(name: str, fix: str) -> Check:
    return Check(name=name, status="warning", fix=fix)


# --- This laptop ----------------------------------------------------------


def check_command(environ: Mapping[str, str]) -> list[Check]:
    path = shutil.which("brain", path=environ.get("PATH", ""))
    if path is None:
        fix = "Agents can't find brain. Run uv tool update-shell, then open a new terminal."
        return [problem("command", fix)]
    checks = [ok("command")]
    if os.name == "posix" and shutil.which("brain", path=APP_PATH) is None:
        fix = (
            "Only if brain is missing when you open an agent from its app icon: open the agent "
            "from a terminal instead. For Claude Code you can also run this in the project "
            f"folder, which changes only your own settings:\n"
            f'claude mcp add --scope local brain -- "{path}" mcp'
        )
        checks.append(Check(name="app icons", status="info", fix=fix))
    return checks


def check_files(root: Path, config: ProjectConfig) -> Check:
    changes = [c for c in apply_setup(root, config, dry_run=True) if c.action != "unchanged"]
    if not changes:
        return ok("files")
    lines = []
    if repair := [c.file for c in changes if c.action != "manual"]:
        lines.append(f"Missing or out of date: {', '.join(repair)}. Run brain init to repair them.")
    for change in changes:
        if change.action == "manual":
            lines.append(f"Add this to {change.file} yourself:\n{change.snippet}")
    return problem("files", "\n".join(lines))


def check_shared(root: Path) -> list[Check]:
    if git_status(root, "rev-parse", "--git-dir") != 0:
        return []  # not using Git
    if git_status(root, "ls-files", "--error-unmatch", ".brain/project.json") == 0:
        return [ok("shared with the team")]
    fix = "The setup files aren't in Git yet. Commit them, or teammates can't join."
    return [warning("shared with the team", fix)]


def git_status(root: Path, *args: str) -> int | None:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=5).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def check_queue(config: ProjectConfig) -> list[Check]:
    queue = Queue(config.folder)
    checks = [ok("waiting saves")]
    if count := len(queue.files()):
        fix = (
            f"Waiting on this laptop, not shared yet: {count}. They are sent when the server can "
            "be reached and an agent is open in this project."
        )
        checks = [warning("waiting saves", fix)]
    if rejected := sorted(queue.rejected.glob("*.json")):
        reasons = {rejection_reason(file) for file in rejected}
        fix = (
            f"The server refused {len(rejected)}: {' '.join(sorted(reasons))} Read them in "
            f"{queue.rejected}, save again what still matters, then delete those files."
        )
        checks.append(problem("rejected saves", fix))
    return checks


def rejection_reason(file: Path) -> str:
    try:
        return str(json.loads(file.read_bytes())["message"])
    except (OSError, ValueError, KeyError, TypeError):
        return "The reason can't be read."


# --- The server -----------------------------------------------------------


def check_server(config: ProjectConfig) -> list[Check]:
    from project_brain.setup.commands import call

    local = is_this_computer(config.server)
    try:
        with httpx.Client(trust_env=not local, timeout=10) as http:
            healthy = http.get(f"{config.server}/health").json()["ok"] is True
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        healthy = False
    if not healthy:
        fix = f"No brain server answers at {config.server}. " + (
            "Start it with: brain serve"
            if local
            else "Check your internet, then ask whoever runs the server."
        )
        return [problem("server", fix)]
    try:
        token = get_token(config)
        if token is None:
            fix = "This laptop hasn't joined. Ask for an invite and run brain join."
            return [ok("server"), problem("access", fix)]
        call(config.server, "GET", "/v1/context", Context, token)
    except Refused as e:
        return [ok("server"), problem("access", e.message)]
    except Exception as e:  # damaged credentials, or the server just stopped
        return [ok("server"), problem("access", str(e))]
    return [ok("server"), ok("access")]


# --- Approvals. Only the person may give these, so we just look. ------------


def check_claude(root: Path) -> Check:
    name = "Claude Code approval"
    try:
        settings = json.loads((root / ".claude" / "settings.local.json").read_bytes())
        if "brain" in settings.get("disabledMcpjsonServers", []):
            fix = "You turned brain off here. In Claude Code, type /mcp and turn it on."
            return problem(name, fix)
        if "brain" in settings.get("enabledMcpjsonServers", []):
            return ok(name)
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    fix = "Can't tell, so check this yourself: open claude here, type /mcp and approve brain."
    return warning(name, fix)


def check_codex(root: Path, environ: Mapping[str, str]) -> Check:
    name = "Codex trust"
    home = Path(environ.get("CODEX_HOME") or Path.home() / ".codex")
    level: Any = None
    try:
        projects = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))["projects"]
        level = next(
            (p.get("trust_level") for path, p in projects.items() if Path(path).resolve() == root),
            None,
        )
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    if level == "trusted":
        return ok(name)
    if level == "untrusted":
        fix = (
            "You chose not to trust this folder, so Codex ignores brain here. If you change your "
            f"mind, edit its entry in {home / 'config.toml'}."
        )
        return problem(name, fix)
    fix = (
        "Can't tell, so check this yourself: open codex here and type /mcp. If brain is missing, "
        "Codex doesn't trust this folder yet. Trust lets a project start programs on your laptop."
    )
    return warning(name, fix)
