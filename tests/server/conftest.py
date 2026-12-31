from datetime import datetime, timedelta, timezone

import pytest

from project_brain.models import NewEntry, new_id
from project_brain.server.store import Store


class Clock:
    """A server clock that tests can move."""

    def __init__(self):
        self.now = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def forward(self, **kwargs):
        self.now += timedelta(**kwargs)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "brain.db"


@pytest.fixture
def store(db_path, clock):
    store = Store(db_path, now=clock)
    yield store
    store.close()


@pytest.fixture
def owner(store):
    _, token = store.create_project("fest-app", owner="Asha", device="laptop")
    return store.caller(token)


@pytest.fixture
def progress(clock):
    def make(done="Built the form", next="Check duplicates", **fields):
        fields = {
            "id": new_id("progress"),
            "agent": "claude-code",
            "session_id": "s1",
            "created_at": clock.now,
            "sent_at": clock.now,
        } | fields
        body = {"done": done, "next": next, "tried": fields.pop("tried", None)}
        return NewEntry(kind="progress", body=body, **fields)

    return make


@pytest.fixture
def decision(clock):
    def make(topic="database", choice="Use SQLite.", why="Simple to run.", **fields):
        fields = {
            "id": new_id("decision"),
            "agent": "claude-code",
            "session_id": "s1",
            "created_at": clock.now,
            "sent_at": clock.now,
        } | fields
        body = {"choice": choice, "why": why, "rejected": fields.pop("rejected", None)}
        return NewEntry(kind="decision", topic=topic, body=body, **fields)

    return make
