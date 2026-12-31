"""Copies the database, puts a copy back, and keeps a week of daily copies.

A plain file copy isn't safe while the server runs, because recent saves may
still be in the -wal file. SQLite makes the copy instead.
"""

import logging
import os
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from project_brain.server.db import copy_database, current_version, load_migrations

log = logging.getLogger("project_brain")

CHECK_EVERY = 60 * 60  # seconds


class BackupError(Exception):
    """Shown to the person as it is."""


def backup(db: Path, out: Path) -> None:
    """Works while the server is running."""
    if not db.is_file():
        raise BackupError(f"There is no database at {db}.")
    if out.exists():
        raise BackupError(f"{out} already exists. Choose another name.")
    out.parent.mkdir(parents=True, exist_ok=True)
    unfinished = out.with_name(f"{out.name}.tmp-{os.getpid()}")
    try:
        with read_only(db) as source:
            check_is_brain(source, db)
            copy_database(source, unfinished)
        with read_only(unfinished) as copy:
            check_is_brain(copy, db)
        os.replace(unfinished, out)
    finally:
        unfinished.unlink(missing_ok=True)


def restore(source: Path, db: Path) -> Path | None:
    """Put a copy in place. Returns where the old database was kept, if there was one."""
    if not source.is_file():
        raise BackupError(f"There is no file at {source}.")
    if db.exists() and source.samefile(db):
        raise BackupError("That is the database in use, not a backup.")
    db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with running(db):
        ready = db.with_name(f"{db.name}.tmp-{os.getpid()}")
        try:
            backup(source, ready)  # also checks that it is complete and ours
            kept = None
            moves = []
            if db.exists():
                kept = db.with_name(f"{db.name}.replaced-{datetime.now():%Y%m%d-%H%M%S-%f}")
                # The newest saves may be in the -wal file, so keep it with its database.
                parts = [(f"{db}{ending}", f"{kept}{ending}") for ending in ("-wal", "-shm", "")]
                moves = [(old, new) for old, new in parts if os.path.exists(old)]
            move_all([*moves, (str(ready), str(db))])
        finally:
            ready.unlink(missing_ok=True)
    return kept


def move_all(moves: list[tuple[str, str]]) -> None:
    """Move every file, or put back those already moved."""
    done = []
    try:
        for old, new in moves:
            os.replace(old, new)
            done.append((old, new))
    except PermissionError as e:
        for old, new in reversed(done):
            os.replace(new, old)
        raise BackupError(
            f"Nothing was changed, because another program is using the database: {e}."
        ) from None


@contextmanager
def read_only(path: Path) -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        db.execute("PRAGMA busy_timeout = 5000")
        yield db
    except sqlite3.DatabaseError as e:
        raise BackupError(f"{path} can't be read: {e}.") from None
    finally:
        db.close()


def check_is_brain(db: sqlite3.Connection, path: Path) -> None:
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"migrations", "projects", "entries"} <= tables:
        raise BackupError(f"{path} isn't a Project Brain database.")
    if current_version(db) > load_migrations()[-1].number:
        raise BackupError(f"{path} was made by a newer version of Project Brain. Upgrade first.")
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise BackupError(f"{path} is damaged.")


# --- One server at a time -------------------------------------------------


@contextmanager
def running(db: Path) -> Iterator[None]:
    """Mark the database as in use. The system removes the mark if we are killed."""
    with open(f"{db}.lock", "a+b") as file:
        try:
            lock(file.fileno())
        except OSError:
            raise BackupError(
                f"A brain server is running with {db}. Stop it first (press Ctrl+C in its window)."
            ) from None
        yield


if os.name == "nt":
    import msvcrt

    def lock(file: int) -> None:
        msvcrt.locking(file, msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def lock(file: int) -> None:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


# --- Daily copies ---------------------------------------------------------


def back_up_today(db: Path, today: date) -> Path | None:
    """Returns the new copy, or None if today's was already made."""
    folder = db.parent / "backups"
    out = folder / f"brain-{today.isoformat()}.db"
    if out.exists():
        return None
    folder.mkdir(exist_ok=True, mode=0o700)
    backup(db, out)
    prune_backups(folder)  # only after the new one is complete
    return out


def prune_backups(folder: Path, keep: int = 7) -> None:
    """Delete the oldest daily copies, and nothing else."""
    daily = [p for p in folder.iterdir() if re.fullmatch(r"brain-\d{4}-\d\d-\d\d\.db", p.name)]
    for old in sorted(daily)[:-keep]:
        old.unlink(missing_ok=True)


def back_up_daily(db: Path, stop: threading.Event) -> None:
    while True:
        try:
            back_up_today(db, date.today())
        except (BackupError, OSError, sqlite3.Error) as e:
            log.error("today's backup failed and will be tried again in an hour: %s", e)
        if stop.wait(CHECK_EVERY):
            return
