"""Opening and upgrading the database file."""

import os
import sqlite3
import sys

import pytest

from project_brain.server.db import Migration, load_migrations, open_db

NEXT = load_migrations()[-1].number + 1


def test_newer_database_is_refused(db_path):
    db = open_db(db_path)
    db.execute("INSERT INTO migrations (number, applied_at) VALUES (999, 'later')")
    db.close()

    with pytest.raises(RuntimeError, match="newer"):
        open_db(db_path)


def test_upgrade_keeps_a_copy_of_the_old_file(db_path):
    open_db(db_path).close()
    upgrade = Migration(NEXT, "CREATE TABLE extra (x); INSERT INTO extra VALUES ('a;b');")

    db = open_db(db_path, [*load_migrations(), upgrade])

    assert db.execute("SELECT x FROM extra").fetchone()[0] == "a;b"
    copy = sqlite3.connect(db_path.with_name(f"brain.db.before-{NEXT}"))
    tables = {row[0] for row in copy.execute("SELECT name FROM sqlite_master")}
    assert "entries" in tables and "extra" not in tables


def test_new_database_makes_no_copy(db_path):
    open_db(db_path).close()
    assert not list(db_path.parent.glob("*.before-*"))


def test_failed_upgrade_changes_nothing(db_path):
    open_db(db_path).close()
    broken = Migration(NEXT, "CREATE TABLE half (x); INSERT INTO missing VALUES (1);")

    with pytest.raises(sqlite3.OperationalError):
        open_db(db_path, [*load_migrations(), broken])

    db = open_db(db_path)  # still opens with the old version
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'half'").fetchone()


def test_database_is_set_up_for_safety(db_path):
    db = open_db(db_path)
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_only_the_server_user_can_read_the_file(db_path):
    open_db(db_path).close()
    assert os.stat(db_path).st_mode & 0o077 == 0
