"""Doctor names each problem and how to fix it, and changes nothing."""

import json
import os
import sys

import pytest

from project_brain.helper.client import BrainClient
from project_brain.helper.config import ProjectConfig, save_token
from project_brain.setup.doctor import run_doctor
from project_brain.setup.files import apply_setup


class Setup:
    def __init__(self, tmp_path, monkeypatch, url, project_id, token):
        self.home, self.root, self.bin = (tmp_path / n for n in ("home", "fest-app", "bin"))
        for folder in (self.home, self.root, self.bin):
            folder.mkdir()
        command = self.bin / ("brain.exe" if sys.platform == "win32" else "brain")
        command.write_text("#!/bin/sh\n", encoding="utf-8")
        command.chmod(0o755)
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("USERPROFILE", str(self.home))
        monkeypatch.setenv("BRAIN_HOME", str(self.home / ".brain"))
        self.environ = {"PATH": str(self.bin)}
        self.config = ProjectConfig(server=url, project_id=project_id, name="fest-app")
        apply_setup(self.root, self.config)
        save_token(self.config, token)

    def doctor(self):
        checks = {c.name: c for c in run_doctor(self.root, self.environ)}
        for check in checks.values():
            assert check.status == "ok" or check.fix, check
        return checks

    def client(self):
        return BrainClient(self.config, timeout=1, first_timeout=1)


@pytest.fixture
def setup(tmp_path, monkeypatch, brain):
    db = brain.database()
    project_id, token = db.create_project("fest-app", owner="Asha", device="mac")
    yield Setup(tmp_path, monkeypatch, brain.url, project_id, token)
    db.close()


def progress():
    from datetime import datetime, timezone

    from project_brain.models import NewEntry, new_id

    now = datetime.now(timezone.utc)
    return NewEntry(
        id=new_id("progress"), kind="progress", body={"done": "x", "next": "y"}, agent="a",
        session_id="s", created_at=now, sent_at=now,
    )  # fmt: skip


def test_healthy_project(setup):
    checks = setup.doctor()
    for name in ("command", "project", "files", "server", "access", "waiting saves"):
        assert checks[name].status == "ok", checks[name]


def test_doctor_changes_nothing(setup):
    (setup.root / "AGENTS.md").unlink()

    def files():
        return {p: p.read_bytes() for p in setup.root.parent.rglob("*") if p.is_file()}

    before = {p: b for p, b in files().items() if "server" not in p.parts}
    setup.doctor()
    assert {p: b for p, b in files().items() if "server" not in p.parts} == before


def test_no_project(setup, tmp_path):
    checks = {c.name: c for c in run_doctor(tmp_path / "bin", setup.environ)}
    assert checks["project"].status == "problem"
    assert "brain init" in checks["project"].fix and "brain join" in checks["project"].fix


def test_broken_project_file(setup):
    (setup.root / ".brain" / "project.json").write_text("{oops", encoding="utf-8")
    assert setup.doctor()["project"].status == "problem"


def test_missing_agent_file(setup):
    (setup.root / ".mcp.json").unlink()
    check = setup.doctor()["files"]
    assert check.status == "problem"
    assert ".mcp.json" in check.fix and "brain init" in check.fix


def test_file_that_needs_a_manual_edit(setup):
    (setup.root / ".mcp.json").write_text("{oops", encoding="utf-8")
    assert '"mcpServers"' in setup.doctor()["files"].fix


def test_server_down(setup, brain):
    brain.stop()
    check = setup.doctor()["server"]
    assert check.status == "problem" and "brain serve" in check.fix


def test_not_joined(setup):
    (setup.home / ".brain" / "credentials.json").unlink()
    check = setup.doctor()["access"]
    assert check.status == "problem" and "brain join" in check.fix


def test_wrong_token(setup):
    save_token(setup.config, "wrong")
    check = setup.doctor()["access"]
    assert check.status == "problem" and "brain join" in check.fix


def test_waiting_and_rejected_saves(setup):
    client = setup.client()
    client.queue.add(progress())
    client.queue.add(progress())
    assert setup.doctor()["waiting saves"].status == "warning"
    assert "2" in setup.doctor()["waiting saves"].fix
    client.queue.reject(client.queue.files()[0], "invalid", "Because.")
    check = setup.doctor()["rejected saves"]
    assert check.status == "problem"
    assert "Because." in check.fix and str(client.queue.rejected) in check.fix
    client.close()


def test_brain_missing_from_path(setup):
    setup.environ = {"PATH": "/nowhere"}
    check = setup.doctor()["command"]
    assert check.status == "problem" and "uv tool update-shell" in check.fix


@pytest.mark.skipif(sys.platform == "win32", reason="about macOS and Linux app icons")
def test_brain_missing_for_app_icons(setup):
    check = setup.doctor()["app icons"]
    assert check.status == "info"  # it only matters to some people
    assert str(setup.bin / "brain") in check.fix
    assert str(setup.bin) not in (setup.root / ".mcp.json").read_text(encoding="utf-8")


def test_approvals_are_explained(setup):
    checks = setup.doctor()
    for name in ("Claude Code approval", "Codex trust"):
        assert checks[name].status == "warning" and "check this yourself" in checks[name].fix


@pytest.mark.parametrize("list_name, status", [("enabled", "ok"), ("disabled", "problem")])
def test_claude_approval_is_read(setup, list_name, status):
    folder = setup.root / ".claude"
    folder.mkdir()
    settings = {f"{list_name}McpjsonServers": ["brain"]}
    (folder / "settings.local.json").write_text(json.dumps(settings), encoding="utf-8")
    assert setup.doctor()["Claude Code approval"].status == status


@pytest.mark.parametrize("level, status", [("trusted", "ok"), ("untrusted", "problem")])
def test_codex_trust_is_read(setup, level, status):
    folder = setup.home / ".codex"
    folder.mkdir()
    root = str(setup.root.resolve()).replace(os.sep, "/")
    (folder / "config.toml").write_text(f'[projects."{root}"]\ntrust_level = "{level}"\n', encoding="utf-8")
    assert setup.doctor()["Codex trust"].status == status


def test_unreadable_agent_settings_are_not_ok(setup):
    (setup.home / ".codex").mkdir()
    (setup.home / ".codex" / "config.toml").write_text("= oops", encoding="utf-8")
    assert "check this yourself" in setup.doctor()["Codex trust"].fix
