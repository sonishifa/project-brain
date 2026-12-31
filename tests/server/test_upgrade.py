"""Opening a database that version 1 made."""

import shutil
import sqlite3
from pathlib import Path

from project_brain.server.store import Store

V1 = Path(__file__).parents[1] / "fixtures" / "v1.db"


def test_v1_data_upgrades_fully(tmp_path):
    path = tmp_path / "brain.db"
    shutil.copy(V1, path)
    old = sqlite3.connect(V1.as_uri() + "?immutable=1", uri=True)
    before = old.execute("SELECT id, body FROM entries ORDER BY seq").fetchall()
    project = old.execute("SELECT id FROM projects").fetchone()[0]
    old.close()

    store = Store(path)
    entries = store.all_entries(project)
    after = store._db.execute("SELECT id, body FROM entries ORDER BY seq").fetchall()
    context = store.context(project)
    store.close()

    assert [tuple(row) for row in after] == before and len(entries) == 8
    database = [e for e in entries if e.topic == "database"]
    assert [e.version for e in database] == [1, 2, 3, 4]
    assert [e.status for e in database] == ["replaced"] * 3 + ["current"]
    assert database[-1].body.choice == "Use SQLite, one file for everything."
    assert {d.topic for d in context.decisions if d.status == "current"} == {
        "goal", "database", "receipts",
    }  # fmt: skip
    assert all(e.version is None and e.status is None for e in context.progress)
    assert context.clashes == []

    copy = sqlite3.connect(path.with_name("brain.db.before-2"))
    assert copy.execute("SELECT count(*) FROM entries").fetchone()[0] == 8
    assert "version" not in [row[1] for row in copy.execute("PRAGMA table_info(entries)")]
    copy.close()
