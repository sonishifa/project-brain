"""Notices changed files, so that work an agent never saved isn't lost from view.

A note about this copy is kept inside .git: what the files looked like at the
last progress note. Whatever differs from that has no note to explain it. The
server is told about uncommitted files, so agents on other laptops know too.
"""

import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from project_brain.helper.config import write_private
from project_brain.helper.git import GitReader, GitState, committed, committed_here
from project_brain.models import DELETED, FILE_NAME_LIMIT, FILES_SENT, NOT_CHECKED, Report

log = logging.getLogger("project_brain")

CHECK_EVERY = 5  # seconds
RETRY_AFTER = 15  # seconds, when the server can't be reached
QUICK = 1  # second: the longest a tool call waits for Git
NAMES_SENT = 12_000  # characters, for all file names in a report


@dataclass
class Note:
    """This copy's own memory. It is not part of the project's history."""

    id: str = field(default_factory=lambda: secrets.token_hex(8))
    top: str = ""  # a folder that is copied or moved gets a new note
    branch: str | None = None
    commit: str | None = None
    files: dict[str, str] = field(default_factory=dict)
    entry_id: str | None = None  # the progress note this describes
    session_id: str | None = None  # the session that used the brain last


@dataclass
class Look:
    """The state of this copy at one moment."""

    git: GitState
    note: Note
    changed: list[str]  # since the last progress note
    not_checked: list[str]


class Watcher:
    def __init__(
        self,
        root: Path,
        session_id: str,
        send: Callable[[str, Report], bool],
        every: float = CHECK_EVERY,
    ):
        self._reader = GitReader(root)
        self._session_id = session_id
        self._send = send
        self._every = every
        self._agent = "unknown"
        self._active: float | None = None  # the last tool call or file change
        self._last: Look | None = None
        self._sent: tuple | None = None
        self._busy = threading.Lock()
        self._wake = threading.Event()
        self._closed = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._keep_checking, daemon=True).start()

    # --- For the tools ----------------------------------------------------

    def used(self, agent: str) -> Look | None:
        """An agent is calling a tool. Returns the newest state that is ready in time."""
        self._agent, self._active = agent, time.monotonic()
        look = self.look(QUICK)
        if look and look.note.session_id != self._session_id:
            look.note.session_id = self._session_id
            self._write(look)
        self._wake.set()
        return look

    def saved(self, look: Look | None, entry_id: str) -> None:
        """A progress note now explains the files as they were at that moment."""
        if look is None:
            return
        state = look.git
        look.note = Note(
            look.note.id, str(state.top), state.branch, state.commit, dict(state.files), entry_id,
            self._session_id,
        )  # fmt: skip
        self._write(look)
        self._wake.set()

    def look(self, limit: float) -> Look | None:
        """Compare the files with the last progress note."""
        deadline = time.monotonic() + limit
        if not self._busy.acquire(timeout=limit):
            return self._last
        try:
            state = self._reader.read(limit)
            if state is None:
                return self._last
            note = read_note(state)
            changed, not_checked = compare(state, note, deadline)
            self._last = Look(state, note, changed, not_checked)
            return self._last
        finally:
            self._busy.release()

    def close(self) -> None:
        """The agent has gone. Check one last time, and tell the others."""
        if self._closed.is_set():
            return
        self._closed.set()
        self._wake.set()
        if self._active is not None:
            self._check(QUICK, ended=True)

    # --- In the background ------------------------------------------------

    def _keep_checking(self) -> None:
        while not self._closed.is_set():
            started = time.monotonic()
            try:
                sent = self._check(QUICK * 10)
            except Exception:
                log.exception("checking files failed")
                sent = False
            took = time.monotonic() - started
            # In a huge project, Git is slow. Don't keep the computer busy.
            self._wake.wait(max(self._every if sent else RETRY_AFTER, took * 20))
            self._wake.clear()

    def _check(self, limit: float, ended: bool = False) -> bool:
        """Returns False if the server should have been told but wasn't."""
        before, look = self._last, self.look(limit)
        if look is None:
            return True
        if before and before.git.files != look.git.files and not ended:
            self._active = time.monotonic()
        if self._active is None or look.note.session_id != self._session_id:
            # Nobody has used this session yet, or another one here has been
            # used since. Then the changes aren't this session's to report.
            return True
        report = make_report(look, self._session_id, self._agent, self._active, ended)
        facts = (report.model_dump(exclude={"idle_seconds"}), self._active)
        if facts != self._sent:
            if not self._send(look.note.id, report):
                return False
            self._sent = facts
        return True

    def _write(self, look: Look) -> None:
        try:
            write_private(look.git.note, json.dumps(vars(look.note)))
        except OSError:
            log.warning("can't write the note about this copy in .git")


def read_note(state: GitState) -> Note:
    """A new copy starts with what is committed, so all else counts as changed."""
    try:
        note = Note(**json.loads(state.note.read_bytes()))
        if note.top == str(state.top) and isinstance(note.files, dict):
            return note
    except (OSError, ValueError, TypeError):
        pass
    note = Note(top=str(state.top), branch=state.branch, commit=state.commit)
    try:
        write_private(state.note, json.dumps(vars(note)))
    except OSError:
        pass
    return note


def compare(state: GitState, note: Note, deadline: float) -> tuple[list[str], list[str]]:
    """Files that changed since the note, and files that can't be compared."""
    names = [*state.files, *note.files]
    if state.branch == note.branch:
        # After switching branches, commits say nothing about recent work.
        names += committed_here(state, note.commit, deadline)
    names = list(dict.fromkeys(names))
    before = note.files | committed(
        state.top, note.commit, [n for n in names if n not in note.files], deadline
    )
    now = state.files | committed(
        state.top, state.commit, [n for n in names if n not in state.files], deadline
    )
    not_checked = [n for n in names if NOT_CHECKED in (before.get(n), now.get(n, NOT_CHECKED))]
    changed = [n for n in names if n not in not_checked and before.get(n, DELETED) != now[n]]
    return changed, not_checked


def make_report(look: Look, session_id: str, agent: str, active: float, ended: bool) -> Report:
    unexplained = set(look.changed)
    files, size = {}, 0
    # Files without a note come first, in case there are too many to send.
    for name in sorted(look.git.files, key=lambda n: n not in unexplained):
        size += len(name.encode())
        if len(files) < FILES_SENT and size <= NAMES_SENT and len(name) <= FILE_NAME_LIMIT:
            files[name] = look.git.files[name]
    return Report(
        session_id=session_id,
        agent=agent,
        branch=look.git.branch and look.git.branch[:300],
        commit=look.git.commit,
        files=files,
        more_files=len(look.git.files) - len(files) + look.git.more,
        unexplained=[n for n in files if n in unexplained],
        idle_seconds=max(time.monotonic() - active, 0),
        ended=ended,
    )
