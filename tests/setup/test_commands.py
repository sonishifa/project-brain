"""Starting, joining and managing a project from the terminal."""

import os
import re
import shutil
import sys

import pytest

from project_brain.cli import main
from project_brain.helper.client import BrainClient
from project_brain.helper.config import find_project, get_token
from project_brain.models import NewEntry, new_id


class Person:
    def __init__(self, tmp_path, name, monkeypatch, capsys):
        self.name, self.patch, self.capsys = name, monkeypatch, capsys
        self.home = tmp_path / f"{name}-home"
        self.project = tmp_path / f"{name}-work" / "fest-app"
        self.home.mkdir()
        self.project.mkdir(parents=True)

    def use(self):
        self.patch.setenv("HOME", str(self.home))
        self.patch.setenv("USERPROFILE", str(self.home))
        self.patch.setenv("BRAIN_HOME", str(self.home / ".brain"))
        self.patch.chdir(self.project)

    def brain(self, *args, fails=False):
        """Run a command and return what it printed."""
        self.use()
        self.patch.setattr(sys, "argv", ["brain", *args])
        code = 0
        try:
            main()
        except SystemExit as e:
            code = e.code or 0
        out, err = self.capsys.readouterr()
        assert bool(code) == fails, out + err
        return code if fails else out  # a failure's message is its exit code

    def client(self):
        self.use()
        return BrainClient(find_project(self.project)[1])

    def save(self, kind="progress", topic=None, replaces=None, proposed=False, **body):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        entry = NewEntry(
            id=new_id(kind), kind=kind, topic=topic, body=body, agent="claude-code",
            session_id=self.home.name, created_at=now, sent_at=now, replaces=replaces, proposed=proposed,
        )  # fmt: skip
        result = self.client().save(entry)
        assert result.status == "saved", result
        return result.entry


@pytest.fixture
def person(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BRAIN_SETUP_KEY", raising=False)
    monkeypatch.setattr(sys, "stdin", open(os.devnull, encoding="utf-8"))
    return lambda name: Person(tmp_path, name, monkeypatch, capsys)


@pytest.fixture
def asha(person, brain):
    asha = person("Asha")
    asha.init = ("init", "--server", brain.url, "--setup-key", brain.setup_key, "--me", "Asha")
    asha.output = asha.brain(*asha.init)
    return asha


def invite(owner, *args):
    return re.search("brain_[0-9a-f]{64}", owner.brain("invite", *args))[0]


@pytest.fixture
def ravi(person, asha):
    ravi = person("Ravi")
    shutil.copytree(asha.project, ravi.project, dirs_exist_ok=True)  # as git clone would
    ravi.brain("join", invite(asha, "Ravi"))
    return ravi


def test_init_then_join_works(asha, ravi):
    asha.save(done="Built the form", next="Check duplicates")
    ravi.save(done="Added emails", next="Test them")
    for who in (asha, ravi):
        progress = who.client().context().context.progress
        assert [(e.author, e.body.done) for e in progress] == [
            ("Ravi", "Added emails"),
            ("Asha", "Built the form"),
        ]


def test_init_explains_the_next_steps(asha):
    assert "Claude Code" in asha.output and "Codex" in asha.output
    assert "commit" in asha.output.lower() and "trust" in asha.output.lower()


def test_no_token_in_the_project_folder(asha, ravi, brain):
    for who in (asha, ravi):
        who.use()
        token = get_token(find_project(who.project)[1])
        for file in filter(lambda p: p.is_file(), who.project.rglob("*")):
            text = file.read_text(encoding="utf-8")
            assert token not in text and brain.setup_key not in text


def test_setup_never_touches_personal_agent_settings(asha, ravi):
    for who in (asha, ravi):
        assert [p.name for p in who.home.iterdir()] == [".brain"]


def test_init_refuses_the_home_folder(person, brain):
    """There, .codex/config.toml is the person's own settings."""
    asha = person("Asha")
    asha.project = asha.home
    error = asha.brain("init", "--server", brain.url, "--setup-key", brain.setup_key, fails=True)
    assert "home folder" in error and list(asha.home.iterdir()) == []


def test_init_twice_keeps_the_same_project(asha):
    before = find_project(asha.project)[1]
    (asha.project / ".mcp.json").unlink()
    asha.brain(*asha.init)
    assert find_project(asha.project)[1] == before
    assert (asha.project / ".mcp.json").exists()  # repaired


def test_init_in_a_cloned_project_says_join(person, asha):
    ravi = person("Ravi")
    shutil.copytree(asha.project, ravi.project, dirs_exist_ok=True)
    assert "brain join" in ravi.brain(*asha.init, fails=True)


def test_wrong_setup_key_changes_nothing(person, brain):
    asha = person("Asha")
    error = asha.brain("init", "--server", brain.url, "--setup-key", "wrong", fails=True)
    assert "setup key" in error and list(asha.project.iterdir()) == []


def test_missing_setup_key_says_where_to_find_it(person, brain):
    assert "setup-key" in person("Asha").brain("init", "--server", brain.url, fails=True)


def test_nobody_there_to_type_the_key(person, brain, monkeypatch):
    """On Windows an empty input can look like a keyboard."""
    asha = person("Asha")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda _: input())
    assert "--setup-key" in asha.brain("init", "--server", brain.url, fails=True)


def test_server_not_running_is_explained(person, brain):
    brain.stop()
    error = person("Asha").brain("init", "--server", brain.url, "--setup-key", "x", fails=True)
    assert "brain serve" in error


def test_invite_works_once(asha, ravi, person):
    code = invite(asha, "Meera")
    meera, other = person("Meera"), person("Other")
    for who in (meera, other):
        shutil.copytree(asha.project, who.project, dirs_exist_ok=True)
    assert "Meera" in meera.brain("join", code)
    assert "already used" in other.brain("join", code, fails=True)


def test_joining_again_does_not_use_the_invite(asha, ravi, person):
    code = invite(asha, "Meera")
    assert "already connected" in ravi.brain("join", code)
    meera = person("Meera")
    shutil.copytree(asha.project, meera.project, dirs_exist_ok=True)
    meera.brain("join", code)


def test_join_outside_a_project_is_explained(person):
    assert "project.json" in person("Ravi").brain("join", "brain_x", fails=True)


def test_second_laptop_of_the_same_person(asha, person):
    laptop = person("Asha2")
    shutil.copytree(asha.project, laptop.project, dirs_exist_ok=True)
    assert "Asha" in laptop.brain("join", invite(asha, "--device"))


@pytest.fixture
def new_laptop(asha, person):
    laptop = person("Asha2")
    shutil.copytree(asha.project, laptop.project, dirs_exist_ok=True)
    return laptop


def test_owner_recovers_after_losing_their_only_laptop(asha, ravi, new_laptop, brain):
    note = asha.save(done="zebrakey", next="y")
    output = new_laptop.brain("recover", "--setup-key", brain.setup_key)
    assert "Asha" in output and "ended" in output
    new_laptop.brain("redact", note.id)
    new_laptop.brain("revoke", "Ravi")
    assert "revoked" in asha.brain("invite", "Friend", fails=True)


def test_recover_with_a_wrong_key_changes_nothing(asha, new_laptop):
    assert "setup key" in new_laptop.brain("recover", "--setup-key", "wrong", fails=True)
    assert get_token(find_project(new_laptop.project)[1]) is None
    asha.brain("invite", "Friend")


def test_recover_leaves_a_connected_laptop_alone(asha, ravi, brain):
    """Otherwise a teammate's laptop would start saving notes as the owner."""
    for who in (asha, ravi):
        error = who.brain("recover", "--setup-key", brain.setup_key, fails=True)
        assert "already connected" in error
    asha.brain("invite", "Friend")


def test_recover_says_when_the_server_is_too_old(new_laptop, monkeypatch):
    from project_brain.helper.client import Refused
    from project_brain.setup import commands

    def old_server(*_):
        raise Refused("not_found", "There is nothing at this address.", 404)

    monkeypatch.setattr(commands, "call", old_server)
    assert "upgrade" in new_laptop.brain("recover", "--setup-key", "x" * 16, fails=True).lower()


def test_revoked_person_loses_access_and_can_be_told(asha, ravi):
    asha.brain("revoke", "Ravi")
    assert "revoked" in ravi.brain("invite", "Friend", fails=True)


def test_only_the_owner_can_revoke_or_redact(asha, ravi):
    entry = asha.save(done="x", next="y")
    assert "owner" in ravi.brain("revoke", "Asha", fails=True)
    assert "owner" in ravi.brain("redact", entry.id, fails=True)


def test_redact_removes_the_text_here_too(asha):
    entry = asha.save(done="zebrakey", next="y")
    asha.client().context()  # keeps a copy on this laptop
    assert "change" in asha.brain("redact", entry.id)
    for file in filter(lambda p: p.is_file(), asha.home.rglob("*")):
        assert "zebrakey" not in file.read_text(encoding="utf-8")


def test_export_contains_everything(asha, ravi):
    asha.save("decision", "database", choice="Use a CSV file.", why="Quick.")
    old = asha.client().context().context.decisions[0].id
    body = {"choice": "Use SQLite.", "why": "Safer.", "rejected": "CSV"}
    ravi.save("decision", "database", replaces=old, **body)
    clash = ravi.save("decision", "database", proposed=True, choice="Use MySQL.", why="Known.")
    asha.save(done="Built the form", next="Emails\n# Not a heading", tried="Browser check")
    secret = asha.save(done="zebrakey", next="y")
    asha.brain("redact", secret.id)
    asha.brain("export", "memory.md")

    text = (asha.project / "memory.md").read_text(encoding="utf-8")
    current, history = text.split("## All decisions")
    assert "Use SQLite." in current and "Use a CSV file." not in current
    assert "Use MySQL." not in current
    assert "not in effect" in history.split(f"[{clash.id}]")[1].split("###")[0]
    for expected in ("Use a CSV file.", "Quick.", "Ravi", "Built the form", "Browser check"):
        assert expected in history
    assert "zebrakey" not in text and secret.id in text
    assert "\n# Not a heading" not in text


def test_export_does_not_replace_a_file(asha):
    (asha.project / "notes.md").write_text("mine", encoding="utf-8")
    assert "already exists" in asha.brain("export", "notes.md", fails=True)
    assert (asha.project / "notes.md").read_text(encoding="utf-8") == "mine"


# --- The server's own files -----------------------------------------------


def test_serve_uses_the_same_database_from_any_folder(person, monkeypatch):
    from project_brain.server import app

    opened = []
    monkeypatch.setattr(app, "serve", lambda db, *_: opened.append(db))
    asha = person("Asha")
    asha.brain("serve")
    asha.project = asha.home
    asha.brain("serve")
    assert opened == [asha.home / ".brain" / "server" / "brain.db"] * 2


def local_key(person, key):
    folder = person.home / ".brain" / "server"
    folder.mkdir(parents=True)
    (folder / "brain.db.setup-key").write_text(key + "\n", encoding="utf-8")


def test_init_finds_the_key_of_a_server_on_this_computer(person, brain):
    asha = person("Asha")
    local_key(asha, brain.setup_key)
    assert "Created" in asha.brain("init", "--server", brain.url)


def test_wrong_key_explains_which_one_to_use(person, brain):
    asha = person("Asha")
    local_key(asha, "k" * 48)
    error = asha.brain("init", "--server", brain.url, fails=True)
    assert "setup-key" in error and "--setup-key" in error


def test_local_key_is_never_sent_to_another_computer(person):
    asha = person("Asha")
    local_key(asha, "k" * 48)
    error = asha.brain("init", "--server", "https://brain.invalid", fails=True)
    assert "--setup-key" in error and "reach" not in error


def test_doctor_reports_problems_in_its_exit_code(asha, person, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda *_, **__: "/bin/brain")
    assert "ok       server" in asha.brain("doctor")
    assert person("Ravi").brain("doctor", fails=True) == 1


def test_backup_and_restore_commands(asha, brain, tmp_path):
    entry = asha.save(done="x", next="y")
    copy = str(tmp_path / "copy.db")
    assert "copy.db" in asha.brain("backup", copy, "--db", str(brain.db_path))
    brain.stop()
    assert "kept" in asha.brain("restore", copy, "--db", str(brain.db_path))
    brain.start()
    assert asha.client().entry(entry.id)
