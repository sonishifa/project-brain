"""Reads facts from Git. A project without Git still works."""

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from project_brain.models import DELETED, NOT_CHECKED

TIME_LIMIT = 2  # seconds, for everything one save needs from Git
HASH_LENGTH = 16
FILES_READ = 2000  # changed files looked at in one go
SIZE_LIMIT = 5 * 1024 * 1024

# Likely to hold secrets, so they are never opened.
SECRET_FILES = (
    ".env*",
    "*.pem",
    "*.key",
    "*.p12",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "credentials*",
)
# Made by tools, and only in the way if the project has no .gitignore.
CLUTTER = {"__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".DS_Store"}
# Written by brain init and brain join. They say nothing about unfinished work.
SETUP_FILES = {
    ".brain/project.json",
    ".mcp.json",
    ".codex/config.toml",
    ".agents/mcp_config.json",
    "AGENTS.md",
    "CLAUDE.md",
}


@dataclass
class GitState:
    """What Git says about this copy of the project."""

    top: Path  # the repository's folder, which file names start from
    note: Path  # where the brain keeps its own note about this copy
    branch: str | None
    commit: str | None
    prefix: str = ""  # the project's folder, if it is inside a bigger repository
    files: dict[str, str] = field(default_factory=dict)  # uncommitted: hash, deleted, not checked
    more: int = 0  # changed files that weren't looked at


class GitReader:
    """Remembers hashes, so that checking often costs little."""

    def __init__(self, root: Path):
        self.root = root
        self._hashes: dict[str, tuple[tuple[int, int], str]] = {}

    def read(self, limit: float = TIME_LIMIT) -> GitState | None:
        """None if this isn't a Git project, or Git doesn't answer in time."""
        deadline = time.monotonic() + limit
        where = git(
            self.root, deadline, "rev-parse", "--show-toplevel", "--show-prefix",
            "--git-path", "brain-checkout",
        )  # fmt: skip
        status = where and git(
            self.root, deadline, "status", "--porcelain=v1", "-z", "--untracked-files=all",
            "--no-renames", "--", ".",
        )  # fmt: skip
        if where is None or status is None:
            return None
        top, prefix, note = os.fsdecode(where).split("\n")[:3]
        branch, commit = git_position(self.root, deadline)
        names = []
        for line in filter(None, status.split(b"\0")):
            name = line[3:].decode("utf-8", errors="replace")
            if is_work(name, prefix):
                names.append(name)
        state = GitState(Path(top), self.root / note, branch, commit, prefix)
        state.more = len(names[FILES_READ:])
        state.files = self.hashes(state.top, names[:FILES_READ], deadline)
        # An answer that is only partly there would look like changed files.
        return state if time.monotonic() < deadline else None

    def hashes(self, top: Path, names: list[str], deadline: float) -> dict[str, str]:
        """What each file holds now, without saying what it holds."""
        found, unknown = {}, {}
        for name in names:
            path = top / name
            try:
                if "\ufffd" in name:  # not readable as text, so it can't be found again
                    found[name] = NOT_CHECKED
                    continue
                if not os.path.lexists(path):
                    found[name] = DELETED
                    continue
                facts = path.lstat()
                stamp = (facts.st_mtime_ns, facts.st_size)
                known = self._hashes.get(name)
                if known and known[0] == stamp:
                    found[name] = known[1]
                elif can_open(path, facts.st_size):
                    unknown[name] = stamp
                else:
                    found[name] = NOT_CHECKED
            except (OSError, ValueError):
                found[name] = NOT_CHECKED
        if unknown:
            # Git applies the project's line-ending rules, so a file has the same
            # hash on Windows and Mac. Without -w, nothing is stored.
            listed = "".join(f"{name}\n" for name in unknown).encode()
            answer = git(top, deadline, "hash-object", "--stdin-paths", given=listed)
            lines = answer.decode().split() if answer else []
            if len(lines) == len(unknown):
                for (name, stamp), line in zip(unknown.items(), lines, strict=True):
                    self._hashes[name] = (stamp, line[:HASH_LENGTH])
                    found[name] = line[:HASH_LENGTH]
            else:
                found |= dict.fromkeys(unknown, NOT_CHECKED)
        return found


def is_work(name: str, prefix: str) -> bool:
    inside = name.removeprefix(prefix)
    return (
        name.startswith(prefix)
        and inside not in SETUP_FILES
        and not CLUTTER.intersection(PurePosixPath(inside).parts)
    )


def can_open(path: Path, size: int) -> bool:
    name = PurePosixPath(path.name.lower())
    return (
        size <= SIZE_LIMIT
        and "\n" not in str(path)
        and not any(name.match(pattern) for pattern in SECRET_FILES)
        and not path.is_symlink()
        and path.is_file()
        and os.access(path, os.R_OK)
    )


def committed(top: Path, commit: str | None, names: list[str], deadline: float) -> dict[str, str]:
    """What each file held in that commit. A file that wasn't there counts as deleted."""
    names = [n for n in names if "\n" not in n]
    if not commit or not names:
        return dict.fromkeys(names, DELETED)
    asked = "".join(f"{commit}:{name}\n" for name in names).encode()
    answer = git(top, deadline, "cat-file", "--batch-check=%(objectname)", given=asked)
    lines = answer.decode("utf-8", errors="replace").splitlines() if answer else []
    if len(lines) != len(names):
        return dict.fromkeys(names, NOT_CHECKED)
    return {
        name: DELETED if line.endswith(" missing") else line[:HASH_LENGTH]
        for name, line in zip(names, lines, strict=True)
    }


def committed_here(state: GitState, since: str | None, deadline: float) -> list[str]:
    """Files in commits made after that one and not pushed. Commits that came
    from teammates are on a remote branch, so they are left out."""
    if not state.commit or state.commit == since:
        return []
    start = [f"^{since}"] if since else []
    answer = git(
        state.top, deadline, "log", "--format=", "--name-only", "-z", "--no-renames",
        state.commit, *start, "--not", "--remotes",
    )  # fmt: skip
    names = (answer or b"").decode("utf-8", errors="replace").split("\0")
    names = dict.fromkeys(name.strip("\n") for name in names)
    return [name for name in names if name and is_work(name, state.prefix)]


def has_commit(state: GitState, commit: str, deadline: float) -> bool:
    if not re.fullmatch("[0-9a-f]{7,64}", commit):
        return False  # it came from another laptop, and Git could read it as an option
    return git(state.top, deadline, "cat-file", "-e", f"{commit}^{{commit}}") is not None


def commit_age(state: GitState, commit: str | None, deadline: float) -> str:
    """How far this copy has moved since a note was saved. Empty if it hasn't."""
    if not commit or not state.commit or commit == state.commit:
        return ""
    if not has_commit(state, commit, deadline):
        return "saved at a commit that isn't in this copy"
    if git(state.top, deadline, "merge-base", "--is-ancestor", commit, state.commit) is None:
        return "saved on another branch"
    count = git(state.top, deadline, "rev-list", "--count", f"{commit}..{state.commit}")
    if not count:
        return ""
    number = int(count)
    return f"saved {number} commit{'s' if number > 1 else ''} ago"


def git_position(root: Path, deadline: float | None = None) -> tuple[str | None, str | None]:
    """The current branch and commit. Either can be missing."""
    deadline = deadline or time.monotonic() + TIME_LIMIT
    # symbolic-ref also works before the first commit.
    branch = git(root, deadline, "symbolic-ref", "--quiet", "--short", "HEAD")
    commit = git(root, deadline, "rev-parse", "--quiet", "--verify", "HEAD")
    return tuple(
        text.decode("utf-8", errors="replace").strip() or None if text else None
        for text in (branch, commit)
    )


def git(root: Path, deadline: float, *args: str, given: bytes | None = None) -> bytes | None:
    """What Git printed, or None if it failed or took too long."""
    # The helper's own input carries MCP messages, so Git must never read it.
    source = {"stdin": subprocess.DEVNULL} if given is None else {"input": given}
    try:
        done = subprocess.run(
            # The agent may be using Git too, so never take its locks.
            ["git", "--no-optional-locks", *args],
            cwd=root,
            capture_output=True,
            timeout=max(deadline - time.monotonic(), 0.01),
            **source,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None
