"""Reads facts from Git. A project without Git still works."""

import subprocess
import time
from pathlib import Path

TIME_LIMIT = 2  # seconds, for everything one save needs from Git


def git_position(root: Path) -> tuple[str | None, str | None]:
    """The current branch and commit. Either can be missing."""
    deadline = time.monotonic() + TIME_LIMIT
    # symbolic-ref also works before the first commit.
    branch = run_git(root, deadline, "symbolic-ref", "--quiet", "--short", "HEAD")
    commit = run_git(root, deadline, "rev-parse", "--quiet", "--verify", "HEAD")
    return branch, commit


def run_git(root: Path, deadline: float, *args: str) -> str | None:
    try:
        done = subprocess.run(
            # The agent may be using Git too, so never take its locks.
            ["git", "--no-optional-locks", *args],
            cwd=root,
            stdin=subprocess.DEVNULL,  # the helper's own input carries MCP messages
            capture_output=True,
            timeout=max(deadline - time.monotonic(), 0.01),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = done.stdout.decode("utf-8", errors="replace").strip()
    return text if done.returncode == 0 and text else None
