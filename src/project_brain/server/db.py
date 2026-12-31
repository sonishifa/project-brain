"""Opens the database file and brings it up to date."""

import os
import re
import sqlite3
import tempfile
from collections.abc import Iterator, Sequence
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import NamedTuple


class Migration(NamedTuple):
    number: int
    sql: str


def load_migrations() -> list[Migration]:
    files = resources.files("project_brain.server.migrations").iterdir()
    found = [
        Migration(int(match[1]), file.read_text(encoding="utf-8"))
        for file in files
        if (match := re.match(r"(\d+)_.*\.sql$", file.name))
    ]
    return sorted(found)


def connect(path: Path) -> sqlite3.Connection:
    # isolation_level=None: we write BEGIN and COMMIT ourselves.
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 5000")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = FULL")  # a confirmed save survives a power cut
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA secure_delete = ON")  # wipe redacted text, don't just unlink it
    return db


def open_db(path: Path, migrations: Sequence[Migration] | None = None) -> sqlite3.Connection:
    migrations = load_migrations() if migrations is None else migrations
    # Create the file ourselves so that only this user can read it.
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = connect(path)
    try:
        latest = migrations[-1].number
        if current_version(db) > latest:
            raise RuntimeError(
                "This database was made by a newer version of Project Brain. "
                "Upgrade the server; opening it with this one could damage it."
            )
        is_new = current_version(db) == 0  # nothing to lose, so nothing to copy
        for migration in migrations:
            if migration.number > current_version(db):
                if not is_new:
                    copy_database(db, unused_name(path, migration.number))
                apply(db, migration)
    except BaseException:
        db.close()
        raise
    return db


def current_version(db: sqlite3.Connection) -> int:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'migrations'").fetchone():
        return 0
    return db.execute("SELECT coalesce(max(number), 0) FROM migrations").fetchone()[0]


def apply(db: sqlite3.Connection, migration: Migration) -> None:
    db.execute("BEGIN IMMEDIATE")
    try:
        # Another process may have upgraded while we waited for the lock.
        if current_version(db) < migration.number:
            for statement in statements(migration.sql):
                db.execute(statement)
            db.execute(
                "INSERT INTO migrations (number, applied_at) VALUES (?, ?)",
                (migration.number, datetime.now(timezone.utc).isoformat()),
            )
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def copy_database(db: sqlite3.Connection, out: Path) -> None:
    """Write a complete copy to a new file that only this user can read."""
    # SQLite makes the file readable by everyone, so make it in a private folder.
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".brain-copy-") as folder:
        copy = Path(folder) / "copy.db"
        db.execute("VACUUM INTO ?", (str(copy),))
        copy.chmod(0o600)
        with copy.open("r+b") as file:
            os.fsync(file.fileno())
        copy.rename(out)


def unused_name(path: Path, number: int) -> Path:
    """Never overwrite the copy kept from an earlier attempt."""
    copy = path.with_name(f"{path.name}.before-{number}")
    attempt = 2
    while copy.exists():
        copy = path.with_name(f"{path.name}.before-{number}.{attempt}")
        attempt += 1
    return copy


def statements(sql: str) -> Iterator[str]:
    """Split a script. (executescript would commit halfway through.)"""
    pending = ""
    for part in re.split(r"(?<=;)", sql):
        pending += part
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        yield pending
