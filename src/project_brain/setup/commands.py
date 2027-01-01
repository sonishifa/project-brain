"""The commands people type to start, join and manage a project."""

import getpass
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx2 as httpx
from pydantic import ValidationError

from project_brain.helper.brief import AGENTS
from project_brain.helper.client import Refused, read_reply
from project_brain.helper.config import (
    ConfigError,
    ProjectConfig,
    check_server,
    default_database,
    find_project,
    get_token,
    is_this_computer,
    read_tokens,
    save_token,
)
from project_brain.helper.queue import Cache
from project_brain.models import NAME_LIMIT, Context, Entry
from project_brain.server.backup import BackupError
from project_brain.setup.files import SetupChange, apply_setup

SETUP_KEY_VARIABLE = "BRAIN_SETUP_KEY"
NOT_A_PROJECT = (
    "There is no .brain/project.json here or in a folder above. Go to the project's folder first. "
    "If it is missing after cloning, ask the owner to commit and push it."
)

WRONG_KEY = (
    "The server refused this setup key. brain serve prints which database it is using. The right "
    "key is in the file beside it that ends in .setup-key; pass it with --setup-key. On a host, it "
    f"is the {SETUP_KEY_VARIABLE} variable."
)


class CommandError(Exception):
    """Shown to the person as it is."""


# --- Starting and joining -------------------------------------------------


def init(
    server: str,
    name: str | None,
    me: str | None,
    device: str | None,
    setup_key: str | None,
    antigravity: bool,
) -> None:
    found = find_project(Path.cwd())
    if found:
        root, config = found
        refuse_home(root)
        if get_token(config) is None:
            raise CommandError(
                f"{config.name} already uses Project Brain. Ask its owner for an invite and run "
                "brain join."
            )
        print(f"{config.name} is already connected. Checking its files.")
        report(apply_setup(root, config, antigravity))
        return

    root = Path(git("rev-parse", "--show-toplevel") or Path.cwd()).resolve()
    refuse_home(root)
    try:
        server = check_server(server)
    except ValueError as e:
        raise CommandError(str(e)) from None
    read_tokens()  # stop now if the token couldn't be saved later
    key = find_setup_key(setup_key, server)
    name = name or root.name[:NAME_LIMIT]
    me = me or (git("config", "user.name") or getpass.getuser())[:NAME_LIMIT]
    about = {"name": name, "owner": me, "device": device or this_device()}
    try:
        made = call(server, "POST", "/v1/projects", dict[str, str], key, about)
    except Refused as e:
        if e.status != 401:
            raise
        raise CommandError(WRONG_KEY) from None
    config = ProjectConfig(server=server, project_id=made["project_id"], name=name)
    save_token(config, made["token"])
    print(f"Created {name}. You are its owner, {me}.")
    report(apply_setup(root, config, antigravity))
    print_agent_steps()
    print("\nCommit these files so that teammates get them. They contain no secrets.")


def join(code: str, device: str | None) -> None:
    root, config = this_project()
    refuse_home(root)
    if has_access(config):
        print(f"This laptop is already connected to {config.name}. The invite wasn't used.")
        return
    joined = call(
        config.server,
        "POST",
        "/v1/join",
        dict[str, str],
        None,
        {
            "project_id": config.project_id,
            "code": code.strip(),
            "device": device or this_device(),
        },
    )
    save_token(config, joined["token"])
    print(f"Connected to {config.name} as {joined['name']}.")
    report(apply_setup(root, config))
    print_agent_steps()


def recover(setup_key: str | None, device: str | None) -> None:
    """For an owner who has lost every laptop that could manage the project."""
    root, config = this_project()
    refuse_home(root)
    if has_access(config):
        raise CommandError(
            f"This laptop is already connected to {config.name}, so nothing was changed. "
            "Recovery is for a laptop without access."
        )
    key = find_setup_key(setup_key, config.server)
    about = {"project_id": config.project_id, "device": device or this_device()}
    try:
        made = call(config.server, "POST", "/v1/recover", dict[str, str], key, about)
    except Refused as e:
        if e.status == 401:
            raise CommandError(WRONG_KEY) from None
        if e.code == "not_found":
            raise CommandError("This server is too old to do this. Upgrade it first.") from None
        raise
    save_token(config, made["token"])
    print(
        f"This is now the laptop of {made['name']}, who owns {config.name}.\n"
        "Access from the owner's other laptops has ended, and invites the owner sent that weren't "
        "used no longer work."
    )
    report(apply_setup(root, config))
    print_agent_steps()


def has_access(config: ProjectConfig) -> bool:
    """Whether this laptop's token still works. A revoked laptop may connect again."""
    token = get_token(config)
    if token is None:
        return False
    try:
        call(config.server, "GET", "/v1/context", Context, token)
    except Refused as e:
        if e.status != 401:
            raise
        return False
    return True


def refuse_home(root: Path) -> None:
    if root.resolve() == Path.home().resolve():
        raise CommandError(
            "This is your home folder, where agents keep your personal settings. "
            "Go to a project's own folder first."
        )


def find_setup_key(given: str | None, server: str) -> str:
    return given or os.environ.get(SETUP_KEY_VARIABLE) or local_key(server) or ask_setup_key()


def local_key(server: str) -> str | None:
    """On your own computer the key is already here. It is never sent anywhere else."""
    if not is_this_computer(server):
        return None
    database = default_database()
    try:
        return database.with_name(f"{database.name}.setup-key").read_text("utf-8").strip() or None
    except OSError:
        return None


def ask_setup_key() -> str:
    where = (
        "It is in the file ending in .setup-key, beside the server's database. "
        f"On a host, it is the {SETUP_KEY_VARIABLE} variable."
    )
    missing = CommandError(f"Give the server's setup key with --setup-key. {where}")
    if not sys.stdin.isatty():
        raise missing
    print(where)
    try:
        return getpass.getpass("Setup key (hidden while you type): ").strip()
    except EOFError:  # on Windows an empty input can look like a keyboard
        raise missing from None


def this_device() -> str:
    """A name for this laptop, so that its access can be ended on its own."""
    return socket.gethostname().split(".")[0][:NAME_LIMIT] or "laptop"


def report(changes: list[SetupChange]) -> None:
    for change in changes:
        if change.action != "manual":
            print(f"  {change.action:<10}{change.file}")
    for change in changes:
        if change.action == "manual":
            print(f"\n{change.file} was left alone because it couldn't be edited safely.")
            print(f"Please add this to it yourself:\n\n{change.snippet}")


def print_agent_steps() -> None:
    print(
        "\nNow open your agent in this folder. If it was already open, close it first.\n"
        "  Claude Code asks whether to use the project's brain server. Approve it.\n"
        "  Codex asks whether you trust this folder. brain works only if you do, but trusting it "
        "lets the project start programs on your laptop, so decide for yourself."
    )


# --- Managing people and notes --------------------------------------------


def invite(name: str | None, own_device: bool) -> None:
    _, config = this_project()
    body = {"own_device": True} if own_device else {"name": name}
    code = ask(config, "POST", "/v1/invites", dict[str, str], body)["code"]
    who = "your other laptop" if own_device else name
    print(f"Invite for {who}. It works once and expires in 7 days. Send it privately.\n")
    print("After installing Project Brain, run this in a copy of the project:\n")
    print(f"  brain join {code}")
    if is_this_computer(config.server):
        print("\nThis project's server runs on this computer only, so other laptops can't reach it.")


def revoke(name: str, device: str | None) -> None:
    _, config = this_project()
    ask(config, "POST", "/v1/revoke", dict, {"name": name, "device": device})
    print(f"{name}'s access from {device} has ended." if device else f"{name}'s access has ended.")


def redact(entry_id: str) -> None:
    _, config = this_project()
    ask(config, "POST", "/v1/redact", dict, {"id": entry_id})
    Cache(config.folder).clear()
    print(
        f"The text of {entry_id} is gone from the server and this laptop.\n"
        "If it was a password or key, change it now. Older backups, exports and laptops that are "
        "offline may still have it."
    )


def export(file: Path) -> None:
    _, config = this_project()
    entries = ask(config, "GET", "/v1/export", list[Entry])
    try:
        with file.open("x", encoding="utf-8") as f:
            f.write(to_markdown(config.name, entries))
    except FileExistsError:
        raise CommandError(f"{file} already exists. Choose another name.") from None
    print(f"Wrote {len(entries)} entries to {file}. It is for reading and can't be imported.")


def doctor() -> None:
    from project_brain.setup.doctor import run_doctor

    checks = run_doctor(Path.cwd(), os.environ)
    labels = {"ok": "ok", "info": "note", "warning": "check", "problem": "PROBLEM"}
    for check in checks:
        print(f"{labels[check.status]:<9}{check.name}")
        if check.fix:
            print("         " + check.fix.replace("\n", "\n         "))
    if any(c.status == "problem" for c in checks):
        sys.exit(1)


def backup(file: Path, db: Path) -> None:
    from project_brain.server import backup as copies

    copies.backup(db, file)
    print(f"Copied {db} to {file}. Keep a copy on another computer too.")


def restore(file: Path, db: Path) -> None:
    from project_brain.server import backup as copies

    kept = copies.restore(file, db)
    print(f"{db} now has the contents of {file}. Start the server with brain serve.")
    if kept:
        print(f"The old database was kept at {kept}.")
    print("Notes redacted after the backup was made are readable again. Redact them again.")


def to_markdown(name: str, entries: list[Entry]) -> str:
    """`entries` are oldest first."""
    decisions = [e for e in entries if e.kind == "decision"]
    # An older server gives no status. There, a later decision replaces an earlier one.
    current = {e.topic: e for e in decisions if e.status in ("current", None)}
    sections = [
        ("Current decisions", [current[topic] for topic in sorted(current)]),
        ("All decisions, oldest first", decisions),
        ("All progress, oldest first", [e for e in entries if e.kind == "progress"]),
    ]
    lines = [f"# {name}: project memory"]
    for title, found in sections:
        lines += ["", f"## {title}"]
        for entry in found:
            lines += ["", *entry_to_markdown(entry)]
        if not found:
            lines += ["", "None."]
    return "\n".join(lines) + "\n"


def entry_to_markdown(entry: Entry) -> list[str]:
    when = f"{entry.created_at:%Y-%m-%d %H:%M} UTC"
    source = [entry.author, AGENTS.get(entry.agent, entry.agent), when]
    if entry.branch:
        source.append(f"branch {entry.branch}")
    if entry.status in ("clash", "settled"):
        source.append("made offline and clashed, so not in effect")
    lines = [f"### {entry.topic or 'Progress'} [{entry.id}]", ", ".join(source)]
    if entry.redacted:
        return [*lines, "", "(removed by the project owner)"]
    for field, text in entry.body:
        if text:
            # Indented, so that a note's own text can't become a heading.
            lines += ["", f"- **{field.capitalize()}:** " + "\n    ".join(text.splitlines())]
    return lines


# --- Asking the server ----------------------------------------------------


def this_project() -> tuple[Path, ProjectConfig]:
    found = find_project(Path.cwd())
    if found is None:
        raise CommandError(NOT_A_PROJECT)
    return found


def ask(config: ProjectConfig, method: str, path: str, shape: Any, body: dict | None = None) -> Any:
    token = get_token(config)
    if token is None:
        raise CommandError("This laptop isn't connected yet. Ask for an invite and run brain join.")
    return call(config.server, method, path, shape, token, body)


def call(
    server: str, method: str, path: str, shape: Any, token: str | None, body: dict | None = None
) -> Any:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(trust_env=not is_this_computer(server), timeout=30) as http:
            reply = http.request(method, server + path, headers=headers, json=body)
        return read_reply(reply, shape)
    except (httpx.HTTPError, ValidationError):
        hint = " Start it with: brain serve" if is_this_computer(server) else ""
        raise CommandError(f"Can't reach a brain server at {server}.{hint}") from None


def git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = done.stdout.decode("utf-8", errors="replace").strip()
    return text or None if done.returncode == 0 else None


def run(args: Any) -> None:
    """Run the chosen command, and explain a failure without a traceback."""
    try:
        match args.command:
            case "init":
                init(
                    args.server, args.name, args.me, args.device_name, args.setup_key,
                    args.antigravity,
                )  # fmt: skip
            case "join":
                join(args.invite, args.device_name)
            case "recover":
                recover(args.setup_key, args.device_name)
            case "invite":
                invite(args.name, args.device)
            case "revoke":
                revoke(args.name, args.device)
            case "redact":
                redact(args.id)
            case "export":
                export(args.file)
            case "doctor":
                doctor()
            case "backup":
                backup(args.file, args.db or default_database())
            case "restore":
                restore(args.file, args.db or default_database())
    except Refused as e:
        sys.exit(f"brain: {e.message}")
    except (CommandError, ConfigError, BackupError, OSError) as e:
        sys.exit(f"brain: {e}")
