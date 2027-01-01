"""The server sends only what a fresh agent can use, however long the history is."""

import re

import pytest

from project_brain.models import Report


def test_only_current_decisions_are_sent(store, owner, decision):
    first = store.add_entry(owner, decision())
    second = store.add_entry(owner, decision(choice="Use Postgres.", replaces=first.id))
    context = store.context(owner.project_id)
    assert [d.id for d in context.decisions] == [second.id]
    assert (context.decision_count, context.total_entries) == (1, 2)


def test_older_decisions_are_sent_as_names(store, owner, decision, clock):
    ids = {}
    for topic in ("goal", "plan", *(f"topic {n}" for n in range(200))):
        clock.forward(minutes=1)
        ids[topic.replace(" ", "_")] = store.add_entry(owner, decision(topic=topic)).id
    context = store.context(owner.project_id)

    # The goal and the plan are the oldest here, and are still sent whole.
    assert [d.topic for d in context.decisions] == [
        *(f"topic_{n}" for n in range(199, 149, -1)),
        "plan",
        "goal",
    ]
    assert [p.topic for p in context.more_decisions] == [f"topic_{n}" for n in range(149, 49, -1)]
    assert all(ids[p.topic] == p.id for p in context.more_decisions)
    assert context.decision_count == 202


def test_latest_note_of_the_ten_newest_sessions(store, owner, progress, clock):
    for session in range(12):
        for step in range(3):
            clock.forward(minutes=1)
            store.add_entry(owner, progress(f"{session}.{step}", session_id=f"s{session}"))
    clock.forward(minutes=1)
    store.add_entry(owner, progress("0.again", session_id="s0"))
    done = [e.body.done for e in store.context(owner.project_id).progress]
    assert done == ["0.again", *(f"{n}.2" for n in range(11, 2, -1))]


def test_notes_made_at_the_same_moment_keep_their_order(store, owner, progress):
    for n in range(5):
        store.add_entry(owner, progress(f"Step {n}"))
    assert [e.body.done for e in store.context(owner.project_id).progress] == ["Step 4"]


def test_other_projects_are_never_included(store, owner, progress, decision):
    other_id, token = store.create_project("other", owner="Ravi", device="laptop")
    ravi = store.caller(token)
    store.add_entry(ravi, progress("Secret plan"))
    store.add_entry(ravi, decision())
    context = store.context(owner.project_id)
    assert (context.total_entries, context.decision_count, context.last_seq) == (0, 0, 0)
    assert context.progress == context.decisions == context.more_decisions == []


def test_reading_never_scans_whole_entries(store, owner, monkeypatch):
    """Every query must use an index, or a long history makes each start slow."""
    asked = []
    store._db.set_trace_callback(asked.append)
    store.context(owner.project_id)
    store._db.set_trace_callback(None)
    queries = [q for q in asked if q.lstrip().upper().startswith(("SELECT", "WITH"))]
    assert queries
    for query in queries:
        for step in store._db.execute(f"EXPLAIN QUERY PLAN {query}").fetchall():
            assert not re.match(r"SCAN (e|entries|later)\b", step["detail"]), step["detail"]


def report(**fields):
    return Report(**{"session_id": "s1", "agent": "claude-code", "idle_seconds": 0} | fields)


def test_a_copy_shows_only_its_latest_state(store, owner, clock):
    store.report(owner, "a" * 16, report(files={"old.py": "1"}))
    store.report(owner, "a" * 16, report(files={"new.py": "2"}, idle_seconds=30))
    clock.forward(seconds=60)
    [copy] = store.context(owner.project_id).checkouts
    assert (copy.files, copy.author, copy.device) == ({"new.py": "2"}, "Asha", "laptop")
    assert copy.idle_seconds == 90


def test_old_copies_are_ignored(store, owner, clock):
    store.report(owner, "a" * 16, report())
    clock.forward(days=8)
    assert store.context(owner.project_id).checkouts == []


def test_one_laptop_cannot_replace_anothers_report(store, owner):
    ravi = store.caller(
        store.redeem_invite(owner.project_id, store.create_invite(owner, "Ravi"), "pc")
    )
    store.report(owner, "a" * 16, report(files={"asha.py": "1"}))
    store.report(ravi, "a" * 16, report(files={"ravi.py": "1"}))
    found = store.context(owner.project_id).checkouts
    assert {(c.author, *c.files) for c in found} == {("Asha", "asha.py"), ("Ravi", "ravi.py")}


def test_other_projects_never_see_reports(store, owner):
    other_id, token = store.create_project("other", owner="Ravi", device="laptop")
    store.report(store.caller(token), "a" * 16, report())
    assert store.context(owner.project_id).checkouts == []


# --- Old decisions that the next step touches -----------------------------


@pytest.fixture
def busy(store, owner, decision, clock):
    """An old rule under 200 newer decisions."""
    rule = store.add_entry(
        owner, decision(topic="wristbands", choice="Never reuse a registration ID.")
    )
    for n in range(200):
        clock.forward(minutes=1)
        store.add_entry(owner, decision(topic=f"page {n}", choice=f"Use option A for page {n}."))
    clock.forward(minutes=1)
    return rule


STEP = "Let teams cancel. Add cancel(registration_id) to the Registrations class."


def test_old_decisions_about_the_next_step_are_sent(store, owner, progress, busy):
    assert busy.id not in [d.id for d in store.context(owner.project_id).related]
    store.add_entry(owner, progress(next=STEP))
    context = store.context(owner.project_id)
    assert context.related[0].id == busy.id and len(context.related) <= 5
    assert context.decision_count == 201


def test_the_closest_decisions_come_first(store, owner, decision, progress, clock):
    for n in range(20):
        store.add_entry(owner, decision(topic=f"form {n}", choice="Check the registration form."))
        clock.forward(minutes=1)
    best = store.add_entry(
        owner, decision(topic="numbers", choice="A cancelled registration is never given away.")
    )
    for n in range(20, 40):
        clock.forward(minutes=1)
        store.add_entry(owner, decision(topic=f"form {n}", choice="Check the registration form."))
    store.add_entry(owner, progress(next=STEP))
    related = store.context(owner.project_id).related
    assert related[0].id == best.id and len(related) == 5


def test_related_uses_the_branch_being_worked_on(store, owner, progress, busy, clock):
    store.add_entry(owner, progress(next=STEP, branch="teams", session_id="s1"))
    clock.forward(minutes=1)
    store.add_entry(owner, progress(next="Fix a typo", branch="main", session_id="s2"))
    assert busy.id not in [d.id for d in store.context(owner.project_id, "main").related]
    assert store.context(owner.project_id, "teams").related[0].id == busy.id


def test_replaced_goal_and_other_projects_are_not_related(store, owner, decision, progress):
    old = store.add_entry(owner, decision(choice="Registration IDs are numbers."))
    store.add_entry(owner, decision(choice="Use words.", replaces=old.id))
    store.add_entry(owner, decision(topic="goal", choice="A registration app."))
    _, token = store.create_project("other", owner="Ravi", device="laptop")
    store.add_entry(store.caller(token), decision(choice="Registration is closed."))
    store.add_entry(owner, progress(next=STEP))
    assert store.context(owner.project_id).related == []


@pytest.mark.parametrize("step", ["", "!!! ??", 'a "quoted" AND (broken* NEAR', "\0 registration", "फॉर्म"])
def test_any_next_step_can_be_read(store, owner, progress, decision, step):
    store.add_entry(owner, decision())
    store.add_entry(owner, progress(next=step or "-"))
    store.context(owner.project_id)
