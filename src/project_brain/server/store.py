"""Everything that reads or writes the brain's database.

Entries are only ever added. The one exception is redact(), which blanks the
text of an entry that contains a leaked secret.
"""

import hashlib
import itertools
import json
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from project_brain.models import (
    Caller,
    Checkout,
    Context,
    DecisionBody,
    Entry,
    HEADLINES,
    NewEntry,
    Pointer,
    ProgressBody,
    Report,
    clean_name,
    random_letters,
    without_secrets,
)
from project_brain.server.db import connect, open_db

INVITE_LIFETIME = timedelta(days=7)

# What a fresh agent is sent. More than this wouldn't fit in what it reads.
WHOLE_DECISIONS = 50  # besides the goal and the plan
NAMED_DECISIONS = 100
RELATED_DECISIONS = 5
STEP_WORDS = 60
RECENT_SESSIONS = 10
RECENT_CHECKOUTS = 20
CHECKOUT_LIFETIME = timedelta(days=7)

BLANK = {"progress": ProgressBody(done="", next=""), "decision": DecisionBody(choice="", why="")}

# A decision's status is worked out when it is read, so entries are never edited.
# A clash is settled by a later decision, or by a later clash that builds on it.
ENTRY_COLUMNS = """
    SELECT e.*, m.name AS author, d.label AS device,
        CASE
            WHEN e.kind = 'progress' THEN NULL
            WHEN e.version = (
                SELECT max(version) FROM entries
                WHERE project_id = e.project_id AND topic = e.topic
            ) THEN 'current'
            WHEN e.version IS NOT NULL THEN 'replaced'
            WHEN EXISTS (
                SELECT 1 FROM entries later
                WHERE later.project_id = e.project_id AND later.topic = e.topic
                AND later.seq > e.seq AND (later.version IS NOT NULL OR later.replaces = e.id)
            ) THEN 'settled'
            ELSE 'clash'
        END AS status
    FROM entries e JOIN members m ON m.id = e.member_id JOIN devices d ON d.id = e.device_id
"""


class IdInUse(Exception):
    """A different entry already has this ID."""


class Conflict(Exception):
    """The decision isn't based on the current one, which is None if there is none."""

    def __init__(self, topic: str, current: Entry | None):
        super().__init__(topic)
        self.topic, self.current = topic, current


class NameTaken(Exception):
    """This project already has someone with that name."""


class LastOwnerDevice(Exception):
    """This would leave nobody able to manage the project."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_text(moment: datetime) -> str:
    """Fixed width, so sorting the text sorts the times."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00").rjust(32, "0")


def new_secret() -> str:
    """A token or invite code. The prefix lets the secret filter recognise it."""
    return f"brain_{secrets.token_hex(32)}"


def digest(secret: str) -> str:
    """Tokens are long and random, so a plain hash is enough to protect them."""
    return hashlib.sha256(secret.encode()).hexdigest()


def corrected_time(entry: NewEntry, received_at: datetime) -> datetime:
    """When the entry was really created, even if the laptop's clock is wrong."""
    try:
        created = received_at - (entry.sent_at - entry.created_at)
    except OverflowError:
        return received_at
    return min(created, received_at)


class Store:
    def __init__(self, path: Path, now: Callable[[], datetime] = utc_now):
        self._path = path
        self._now = now
        self._local = threading.local()
        self._lock = threading.Lock()
        self._turn = threading.Lock()  # held by the one thread that is writing
        self._connections = [open_db(path)]
        self._local.db = self._connections[0]

    def close(self) -> None:
        with self._lock:
            for db in self._connections:
                db.close()
            self._connections.clear()

    @property
    def _db(self) -> sqlite3.Connection:
        """One connection per thread."""
        if not hasattr(self._local, "db"):
            self._local.db = connect(self._path)
            with self._lock:
                self._connections.append(self._local.db)
        return self._local.db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """Take the write lock first, so what we check can't change before we save.

        SQLite would let waiting threads retry at random, and an unlucky one
        could fail after 5 seconds. Taking turns here avoids that.
        """
        db = self._db
        with self._turn:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    # --- Projects, people and devices -------------------------------------

    def create_project(self, name: str, owner: str, device: str) -> tuple[str, str]:
        """Returns the project ID and the owner's token."""
        project_id, member_id = random_letters(), random_letters()
        name, owner = clean_name(name), clean_name(owner)
        with self._write() as db:
            now = to_text(self._now())
            db.execute("INSERT INTO projects VALUES (?, ?, ?)", (project_id, name, now))
            self._add_member(db, member_id, project_id, owner, "owner")
            return project_id, self._add_device(db, member_id, device)

    def create_invite(self, caller: Caller, name: str) -> str:
        """Returns a code that lets one new person join."""
        name = clean_name(name)
        key = name.lower()
        with self._write() as db:
            if db.execute(
                "SELECT 1 FROM members WHERE project_id = ? AND name_key = ?",
                (caller.project_id, key),
            ).fetchone():
                raise NameTaken(name)
            db.execute(
                "DELETE FROM invites WHERE project_id = ? AND name_key = ?",
                (caller.project_id, key),
            )
            return self._add_invite(db, caller, name, member_id=None)

    def create_device_invite(self, caller: Caller) -> str:
        """Returns a code that connects another laptop of the caller's own."""
        with self._write() as db:
            return self._add_invite(db, caller, caller.name, member_id=caller.member_id)

    def redeem_invite(self, project_id: str, code: str, device: str) -> str | None:
        """Returns a token, or None if the code is wrong, used or too old."""
        with self._write() as db:
            invite = db.execute(
                "DELETE FROM invites WHERE code_hash = ? AND project_id = ? AND expires_at > ?"
                " RETURNING *",
                (digest(code), project_id, to_text(self._now())),
            ).fetchone()
            if invite is None:
                return None
            member_id = invite["member_id"]
            if member_id is None:
                member_id = random_letters()
                self._add_member(db, member_id, project_id, invite["name"], "member")
            return self._add_device(db, member_id, device)

    def caller(self, token: str) -> Caller | None:
        row = self._db.execute(
            "SELECT m.project_id, m.id AS member_id, m.name, m.role, d.id AS device_id"
            " FROM devices d JOIN members m ON m.id = d.member_id"
            " WHERE d.token_hash = ? AND d.revoked_at IS NULL",
            (digest(token),),
        ).fetchone()
        return Caller(**row) if row else None

    def revoke(self, project_id: str, name: str, device: str | None = None) -> bool:
        """End a person's access, or only one of their devices'."""
        with self._write() as db:
            member = db.execute(
                "SELECT id, role FROM members WHERE project_id = ? AND name_key = ?",
                (project_id, name.strip().lower()),
            ).fetchone()
            if member is None:
                return False
            active = db.execute(
                "SELECT id, label FROM devices WHERE member_id = ? AND revoked_at IS NULL",
                (member["id"],),
            ).fetchall()
            ending = [d["id"] for d in active if device is None or d["label"] == device]
            if member["role"] == "owner" and ending and len(ending) == len(active):
                raise LastOwnerDevice(name)
            db.executemany(
                "UPDATE devices SET revoked_at = ? WHERE id = ?",
                [(to_text(self._now()), device_id) for device_id in ending],
            )
            if device is None:
                # Otherwise they could come back with an invite made earlier.
                db.execute("DELETE FROM invites WHERE created_by = ?", (member["id"],))
            return bool(ending)

    def recover_owner(self, project_id: str, device: str) -> str | None:
        """Give the owner a new laptop and end all their old ones. Returns its token."""
        with self._write() as db:
            owner = db.execute(
                "SELECT id FROM members WHERE project_id = ? AND role = 'owner'", (project_id,)
            ).fetchone()
            if owner is None:
                return None
            db.execute(
                "UPDATE devices SET revoked_at = ? WHERE member_id = ? AND revoked_at IS NULL",
                (to_text(self._now()), owner["id"]),
            )
            # Whoever has the lost laptop may have made these.
            db.execute("DELETE FROM invites WHERE created_by = ?", (owner["id"],))
            return self._add_device(db, owner["id"], device)

    def _add_member(
        self, db: sqlite3.Connection, member_id: str, project_id: str, name: str, role: str
    ) -> None:
        db.execute(
            "INSERT INTO members (id, project_id, name, name_key, role, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (member_id, project_id, name, name.lower(), role, to_text(self._now())),
        )

    def _add_device(self, db: sqlite3.Connection, member_id: str, label: str) -> str:
        token = new_secret()
        db.execute(
            "INSERT INTO devices (id, member_id, label, token_hash, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (random_letters(), member_id, clean_name(label), digest(token), to_text(self._now())),
        )
        return token

    def _add_invite(
        self, db: sqlite3.Connection, caller: Caller, name: str, member_id: str | None
    ) -> str:
        code = new_secret()
        db.execute(
            "INSERT INTO invites (code_hash, project_id, name, name_key, member_id, created_by,"
            " expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                digest(code),
                caller.project_id,
                name,
                name.lower(),
                member_id,
                caller.member_id,
                to_text(self._now() + INVITE_LIFETIME),
            ),
        )
        return code

    # --- Entries ----------------------------------------------------------

    def add_entry(self, caller: Caller, entry: NewEntry) -> Entry:
        """Save an entry. Sending the same one again returns the stored copy."""
        entry, _ = without_secrets(entry)
        with self._write() as db:
            stored = self.entry(caller.project_id, entry.id)
            if stored is not None:
                # A redacted entry can't be compared, and must never come back.
                if stored.redacted or is_same_save(stored, entry):
                    return stored
                raise IdInUse(entry.id)

            received_at = self._now()
            created_at = to_text(corrected_time(entry, received_at))
            # The correction includes the time a save spent travelling. Without
            # this, a slow delivery could put it after the laptop's next save.
            earlier = db.execute(
                "SELECT max(created_at) FROM entries"
                " WHERE project_id = ? AND device_id = ? AND laptop_created_at <= ?",
                (caller.project_id, caller.device_id, to_text(entry.created_at)),
            ).fetchone()[0]
            created_at = max(created_at, earlier or "")
            version = None
            if entry.kind == "decision":
                current = self._current_decision(db, caller.project_id, entry.topic)
                if entry.replaces == (current.id if current else None):
                    version = current.version + 1 if current else 1
                    # Never dated before the one it replaces.
                    created_at = max(created_at, to_text(current.created_at) if current else "")
                elif not entry.proposed:
                    raise Conflict(entry.topic, current)
            row = db.execute(
                "INSERT INTO entries (project_id, id, kind, topic, body, agent, session_id,"
                " branch, commit_id, replaces, proposed, version, member_id, device_id,"
                " created_at, laptop_created_at, received_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING seq",
                (
                    caller.project_id,
                    entry.id,
                    entry.kind,
                    entry.topic,
                    entry.body.model_dump_json(),
                    entry.agent,
                    entry.session_id,
                    entry.branch,
                    entry.commit,
                    entry.replaces,
                    entry.proposed,
                    version,
                    caller.member_id,
                    caller.device_id,
                    created_at,
                    to_text(entry.created_at),
                    to_text(received_at),
                ),
            ).fetchone()
            text = "\n".join(filter(None, [entry.topic, *dict(entry.body).values()]))
            db.execute(
                "INSERT INTO entries_search (rowid, text) VALUES (?, ?)", (row["seq"], text)
            )
            return self.entry(caller.project_id, entry.id)

    def _current_decision(
        self, db: sqlite3.Connection, project_id: str, topic: str | None
    ) -> Entry | None:
        row = db.execute(
            f"{ENTRY_COLUMNS} WHERE e.project_id = ? AND e.topic = ? AND e.version IS NOT NULL"
            " ORDER BY e.version DESC LIMIT 1",
            (project_id, topic),
        ).fetchone()
        return to_entry(row) if row else None

    def decisions_since(self, project_id: str, seq: int, not_from: str) -> list[Entry]:
        """Current decisions saved after `seq` by other sessions, oldest first."""
        rows = self._db.execute(
            f"{ENTRY_COLUMNS} WHERE e.project_id = ? AND e.seq > ? AND e.session_id != ?"
            " AND e.version IS NOT NULL ORDER BY e.seq",
            (project_id, seq, not_from),
        )
        return [e for e in map(to_entry, rows) if e.status == "current"]

    def similar_topics(self, project_id: str, topic: str) -> list[str]:
        """Up to three topics that may be about the same thing, newest first."""
        rows = self._db.execute(
            "SELECT topic FROM entries WHERE project_id = ? AND version IS NOT NULL"
            " AND topic NOT IN ('goal', 'plan', ?) GROUP BY topic ORDER BY max(seq) DESC",
            (project_id, topic),
        )
        return [row["topic"] for row in rows if are_similar(topic, row["topic"])][:3]

    def entry(self, project_id: str, entry_id: str) -> Entry | None:
        row = self._db.execute(
            f"{ENTRY_COLUMNS} WHERE e.project_id = ? AND e.id = ?", (project_id, entry_id)
        ).fetchone()
        return to_entry(row) if row else None

    def all_entries(self, project_id: str) -> list[Entry]:
        """Every entry, oldest first."""
        rows = self._db.execute(
            f"{ENTRY_COLUMNS} WHERE e.project_id = ? ORDER BY e.created_at, e.seq", (project_id,)
        )
        return [to_entry(row) for row in rows]

    def context(self, project_id: str, branch: str | None = None) -> Context:
        """What a fresh agent needs. The size stays limited as the history grows.
        `branch` is the one the agent works on."""
        db = self._db
        db.execute("BEGIN")  # so that every query sees the same moment
        try:
            project = db.execute("SELECT name FROM projects WHERE id = ?", (project_id,)).fetchone()
            total, last_seq = db.execute(
                "SELECT count(*), max(seq) FROM entries WHERE project_id = ?", (project_id,)
            ).fetchone()
            current = db.execute(
                "SELECT e.seq, e.topic, e.id FROM entries e JOIN ("
                "  SELECT topic, max(version) AS version FROM entries"
                "  WHERE project_id = ? AND topic > '' AND version > 0 GROUP BY topic"
                ") newest ON e.project_id = ? AND e.topic = newest.topic"
                " AND e.version = newest.version ORDER BY e.created_at DESC, e.seq DESC",
                (project_id, project_id),
            ).fetchall()
            headlines = [d for d in current if d["topic"] in HEADLINES]
            others = [d for d in current if d["topic"] not in HEADLINES]
            more = others[WHOLE_DECISIONS : WHOLE_DECISIONS + NAMED_DECISIONS]
            latest = db.execute(
                # SQLite takes seq from the row that has the highest time. Notes made at
                # the same moment are told apart by adding seq, at a fixed width.
                "SELECT seq, max(created_at || printf('%020d', seq)) AS latest FROM entries"
                " WHERE project_id = ? AND kind = 'progress'"
                " GROUP BY session_id ORDER BY latest DESC LIMIT ?",
                (project_id, RECENT_SESSIONS),
            ).fetchall()
            clashes = db.execute(
                "SELECT seq FROM entries"
                " WHERE project_id = ? AND kind = 'decision' AND version IS NULL",
                (project_id,),
            ).fetchall()
            progress = self._entries(db, latest)
            on_branch = [e for e in progress if e.branch == branch]
            step = next((e.body.next for e in on_branch or progress), "")
            return Context(
                project_id=project_id,
                project_name=project["name"],
                decisions=self._entries(db, [*headlines, *others[:WHOLE_DECISIONS]]),
                related=self._related(db, step, {d["seq"] for d in others}),
                more_decisions=[Pointer(topic=d["topic"], id=d["id"]) for d in more],
                decision_count=len(current),
                progress=progress,
                clashes=[e for e in self._entries(db, clashes) if e.status == "clash"],
                checkouts=self._checkouts(db, project_id),
                total_entries=total,
                redactions=self.redactions(project_id),
                last_seq=last_seq or 0,
            )
        finally:
            db.execute("COMMIT")

    def _entries(self, db: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[Entry]:
        """The whole entries behind these rows, newest first."""
        found = [
            db.execute(f"{ENTRY_COLUMNS} WHERE e.seq = ?", (row["seq"],)).fetchone() for row in rows
        ]
        return sorted(map(to_entry, found), key=lambda e: (e.created_at, e.seq), reverse=True)

    def _related(self, db: sqlite3.Connection, step: str, current: set[int]) -> list[Entry]:
        """Decisions in effect that share the most telling words with the next step."""
        words = list(dict.fromkeys(re.findall(r"[^\W_]{3,}", step.lower())))[:STEP_WORDS]
        if not words or not current:
            return []
        found = db.execute(
            # Rare words count for more, so "the" and "add" hardly matter.
            "SELECT rowid FROM entries_search WHERE entries_search MATCH ?"
            " ORDER BY bm25(entries_search)",
            (" OR ".join(f'"{word}"' for word in words),),
        )
        ours = (row["rowid"] for row in found if row["rowid"] in current)
        best = list(itertools.islice(ours, RELATED_DECISIONS))
        return [
            to_entry(db.execute(f"{ENTRY_COLUMNS} WHERE e.seq = ?", (seq,)).fetchone())
            for seq in best
        ]

    def _checkouts(self, db: sqlite3.Connection, project_id: str) -> list[Checkout]:
        now = self._now()
        rows = db.execute(
            "SELECT c.*, m.name AS author, d.label AS device FROM checkouts c"
            " JOIN devices d ON d.id = c.device_id JOIN members m ON m.id = d.member_id"
            " WHERE c.project_id = ? AND c.last_active > ? ORDER BY c.last_active DESC LIMIT ?",
            (project_id, to_text(now - CHECKOUT_LIFETIME), RECENT_CHECKOUTS),
        )
        return [
            Checkout(
                **json.loads(row["report"])
                | {"idle_seconds": idle_for(row["last_active"], now)}
                | {name: row[name] for name in ("checkout_id", "author", "device")}
            )
            for row in rows
        ]

    def report(self, caller: Caller, checkout_id: str, report: Report) -> None:
        """Replace what is known about one of this device's copies."""
        now = self._now()
        idle = min(timedelta(seconds=report.idle_seconds), CHECKOUT_LIFETIME)
        with self._write() as db:
            db.execute(
                "INSERT OR REPLACE INTO checkouts VALUES (?, ?, ?, ?, ?)",
                (
                    caller.project_id,
                    caller.device_id,
                    checkout_id,
                    report.model_dump_json(),
                    to_text(now - idle),
                ),
            )
            db.execute(
                "DELETE FROM checkouts WHERE project_id = ? AND last_active < ?",
                (caller.project_id, to_text(now - CHECKOUT_LIFETIME)),
            )

    def redactions(self, project_id: str) -> int:
        return self._db.execute(
            "SELECT count(*) FROM entries WHERE project_id = ? AND redacted_at IS NOT NULL",
            (project_id,),
        ).fetchone()[0]

    def search(self, project_id: str, query: str, limit: int = 10) -> list[Entry]:
        """Entries containing any of the words, best match first."""
        # Quoting each word stops FTS5 reading it as a command such as AND or NEAR.
        words = [w for w in query.replace("\0", " ").split() if any(c.isalnum() for c in w)]
        if not words:
            return []
        quoted = " OR ".join('"' + word.replace('"', '""') + '"' for word in words)
        rows = self._db.execute(
            f"{ENTRY_COLUMNS} JOIN entries_search s ON s.rowid = e.seq"
            " WHERE entries_search MATCH ? AND e.project_id = ?"
            " ORDER BY bm25(entries_search), e.seq DESC LIMIT ?",
            (quoted, project_id, limit),
        )
        return [to_entry(row) for row in rows]

    def redact(self, project_id: str, entry_id: str) -> bool:
        """Blank an entry's text for good. The topic stays, so that an older
        decision doesn't become current again."""
        with self._write() as db:
            stored = self.entry(project_id, entry_id)
            if stored is None:
                return False
            if stored.redacted:
                return True
            db.execute(
                "UPDATE entries SET body = ?, redacted_at = ? WHERE seq = ?",
                (BLANK[stored.kind].model_dump_json(), to_text(self._now()), stored.seq),
            )
            db.execute("DELETE FROM entries_search WHERE rowid = ?", (stored.seq,))
            # Rebuild the index so the deleted words really leave the file.
            db.execute("INSERT INTO entries_search (entries_search) VALUES ('optimize')")
        self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        return True


def idle_for(last_active: str, now: datetime) -> float:
    """In seconds, so a laptop with a wrong clock still knows who is active."""
    return max((now - datetime.fromisoformat(last_active)).total_seconds(), 0)


def are_similar(topic: str, other: str) -> bool:
    """Whether they share a word, or nearly do, such as "data_base" and "databases"."""

    def words(text: str) -> list[str]:
        return [w for w in (*text.split("_"), text.replace("_", "")) if len(w) >= 4]

    return any(a.startswith(b) or b.startswith(a) for a in words(topic) for b in words(other))


def is_same_save(stored: Entry, entry: NewEntry) -> bool:
    """Compare what the laptop sent, except what can change before it is sent again:
    the time, and for a decision that had to wait, what it is based on.

    The stored text is filtered again, because the filter may have improved since.
    """
    stored, _ = without_secrets(stored)
    sent = entry.model_dump(exclude={"sent_at", "proposed", "replaces"})
    kept = stored.model_dump(include=set(sent)) | {"created_at": stored.laptop_created_at}
    return sent == kept


def to_entry(row: sqlite3.Row) -> Entry:
    fields = dict(row)
    return Entry(
        **{name: fields[name] for name in Entry.model_fields if name in fields and name != "body"},
        body=json.loads(fields["body"]),
        commit=fields["commit_id"],
        redacted=fields["redacted_at"] is not None,
    )
