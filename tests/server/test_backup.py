"""Copies of the database must be complete, private and safe to put back."""

import sqlite3
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

import pytest

from project_brain.server.backup import (
    BackupError,
    back_up_today,
    backup,
    prune_backups,
    restore,
    running,
)
from project_brain.server.store import Store


def is_private(path):
    return sys.platform == "win32" or path.stat().st_mode & 0o777 == 0o600


def notes(path):
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return {row[0] for row in db.execute("SELECT id FROM entries")}
    finally:
        db.close()


def test_backup_during_writes_restores_cleanly(store, owner, progress, db_path, tmp_path):
    before = {store.add_entry(owner, progress()).id for _ in range(50)}
    stop = threading.Event()

    def keep_writing():
        while not stop.is_set():
            store.add_entry(owner, progress())

    writer = threading.Thread(target=keep_writing)
    writer.start()
    try:
        backup(db_path, tmp_path / "copy.db")
    finally:
        stop.set()
        writer.join()

    restored = tmp_path / "new" / "brain.db"
    restore(tmp_path / "copy.db", restored)
    assert notes(restored) >= before
    again = Store(restored)
    again.add_entry(owner, progress())  # and it can be used
    again.close()


def test_backup_is_private_and_never_replaces_a_file(store, db_path, tmp_path):
    out = tmp_path / "copy.db"
    backup(db_path, out)
    assert is_private(out)
    with pytest.raises(BackupError, match="already exists"):
        backup(db_path, out)
    assert [p.name for p in tmp_path.iterdir() if "copy" in p.name] == ["copy.db"]


def test_backup_of_a_missing_database_creates_nothing(tmp_path):
    with pytest.raises(BackupError, match="no database"):
        backup(tmp_path / "brain.db", tmp_path / "copy.db")
    assert list(tmp_path.iterdir()) == []


def test_restore_keeps_the_old_file(db_path, tmp_path):
    """Even the saves a killed server hadn't moved out of the -wal file yet."""
    script = """
import os, pathlib, sys
from datetime import datetime, timezone
from project_brain.models import NewEntry
from project_brain.server.backup import backup
from project_brain.server.store import Store

db = pathlib.Path(sys.argv[1])
store = Store(db)
caller = store.caller(store.create_project("fest-app", "Asha", "mac")[1])
for id in ("p_0000000001", "p_0000000002"):
    now = datetime.now(timezone.utc)
    store.add_entry(caller, NewEntry(id=id, kind="progress", body={"done": "x", "next": "y"},
        agent="a", session_id="s", created_at=now, sent_at=now))
    if id.endswith("1"):
        backup(db, pathlib.Path(sys.argv[2]))
os._exit(9)
"""
    copy = tmp_path / "copy.db"
    done = subprocess.run([sys.executable, "-c", script, str(db_path), str(copy)])
    assert done.returncode == 9
    assert db_path.with_name("brain.db-wal").stat().st_size > 0

    kept = restore(copy, db_path)
    assert notes(db_path) == {"p_0000000001"}
    assert notes(kept) == {"p_0000000001", "p_0000000002"}


def test_restore_refuses_while_server_runs(store, db_path, tmp_path):
    backup(db_path, tmp_path / "copy.db")
    before = db_path.read_bytes()
    with running(db_path):
        with pytest.raises(BackupError, match="running"):
            restore(tmp_path / "copy.db", db_path)
    assert db_path.read_bytes() == before
    store.close()  # Windows can't move a file that is open
    restore(tmp_path / "copy.db", db_path)


@pytest.mark.parametrize("blocked", ["brain.db", "brain.db-shm", "ready"])
def test_blocked_restore_puts_everything_back(tmp_path, monkeypatch, blocked):
    """Windows refuses to move a file that another program has open."""
    from project_brain.server import backup as module

    db = tmp_path / "brain.db"
    Store(db).close()
    backup(db, tmp_path / "copy.db")
    for ending in ("-wal", "-shm"):
        (tmp_path / f"brain.db{ending}").write_bytes(b"newest saves")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    real = module.os.replace

    def replace(old, new):
        name = Path(old).name
        if name == blocked or (blocked == "ready" and Path(new) == db and ".tmp-" in name):
            raise PermissionError("in use")
        real(old, new)

    monkeypatch.setattr(module.os, "replace", replace)
    with pytest.raises(BackupError, match="another program"):
        restore(tmp_path / "copy.db", db)
    after = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.suffix != ".lock"}
    assert after == before


def test_two_servers_cannot_share_a_database(db_path):
    with running(db_path), pytest.raises(BackupError, match="running"):
        with running(db_path):
            pass


def test_a_server_that_was_killed_does_not_block_the_next(db_path):
    code = (
        "import os, sys, pathlib\n"
        "from project_brain.server.backup import running\n"
        "with running(pathlib.Path(sys.argv[1])): os._exit(9)"
    )
    done = subprocess.run([sys.executable, "-c", code, str(db_path)])
    assert done.returncode == 9
    with running(db_path):
        pass


@pytest.mark.parametrize("kind", ["text", "empty", "other database", "missing", "damaged"])
def test_restore_refuses_other_files(store, owner, progress, db_path, tmp_path, kind):
    bad = tmp_path / "bad.db"
    if kind == "text":
        bad.write_text("hello " * 1000, encoding="utf-8")
    elif kind == "empty":
        bad.touch()
    elif kind == "other database":
        sqlite3.connect(bad).execute("CREATE TABLE cats (name)").connection.close()
    elif kind == "damaged":
        for _ in range(200):
            store.add_entry(owner, progress(done="word " * 100))
        backup(db_path, bad)
        data = bytearray(bad.read_bytes())
        data[len(data) // 2 : len(data) // 2 + 8192] = b"x" * 8192
        bad.write_bytes(data)
    entries = notes(db_path)
    with pytest.raises(BackupError):
        restore(bad, db_path)
    assert notes(db_path) == entries
    assert not list(tmp_path.glob("*replaced*")) and not list(tmp_path.glob("*.tmp*"))


def test_restore_refuses_a_newer_database(store, db_path, tmp_path):
    backup(db_path, tmp_path / "copy.db")
    db = sqlite3.connect(tmp_path / "copy.db")
    db.execute("INSERT INTO migrations VALUES (999, 'x')")
    db.commit()
    db.close()
    with pytest.raises(BackupError, match="newer"):
        restore(tmp_path / "copy.db", db_path)


def test_only_seven_daily_backups_are_kept(tmp_path):
    for day in range(1, 11):
        (tmp_path / f"brain-2027-01-{day:02}.db").touch()
    (tmp_path / "brain-mine.db").touch()
    (tmp_path / "notes.txt").touch()
    prune_backups(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        *(f"brain-2027-01-{day:02}.db" for day in range(4, 11)), "brain-mine.db", "notes.txt",
    ]  # fmt: skip


def test_daily_backup_is_made_once_a_day(store, owner, progress, db_path):
    saved = store.add_entry(owner, progress()).id
    copy = back_up_today(db_path, date(2027, 1, 1))
    assert copy == db_path.parent / "backups" / "brain-2027-01-01.db" and notes(copy) == {saved}
    assert back_up_today(db_path, date(2027, 1, 1)) is None
    assert back_up_today(db_path, date(2027, 1, 2)) is not None


def test_copy_made_before_an_upgrade_is_private(db_path):
    from project_brain.server.db import Migration, load_migrations, open_db

    open_db(db_path).close()
    open_db(db_path, [*load_migrations(), Migration(999, "CREATE TABLE x (y);")]).close()
    [copy] = db_path.parent.glob("*.before-*")
    assert is_private(copy)
