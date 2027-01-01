"""What a fresh agent reads, however long the project's history is."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from project_brain.helper.brief import LIMIT, render_brief
from project_brain.helper.client import ContextResult
from project_brain.models import Context, Entry, NewEntry, Pointer, new_id

NOW = datetime.now(timezone.utc)


def entry(kind="progress", minutes=0, **fields):
    """A stored entry, saved so many minutes ago."""
    made = NOW - timedelta(minutes=minutes)
    text = {k: fields.pop(k) for k in ("done", "next", "tried", "choice", "why", "rejected") if k in fields}
    body = (
        {"done": "Built the form", "next": "Check duplicates"}
        if kind == "progress"
        else {"choice": "Use SQLite.", "why": "Simple to run."}
    )
    fields = {
        "id": new_id(kind),
        "kind": kind,
        "topic": None if kind == "progress" else "database",
        "body": body | text,
        "agent": "claude-code",
        "session_id": "s1",
        "branch": "main",
        "created_at": made,
        "laptop_created_at": made,
        "received_at": made,
        "seq": 1,
        "author": "Asha",
        "device": "laptop",
        "redacted": False,
        "status": None if kind == "progress" else "current",
    } | fields
    return Entry(**fields)


def queued(kind="progress", **fields):
    stored = entry(kind, **fields).model_dump()
    return NewEntry(**{k: stored[k] for k in NewEntry.model_fields if k in stored}, sent_at=NOW)


def brief(decisions=(), progress=(), queue=(), offline=False, **more):
    entries = [*decisions, *progress, *more.get("clashes", ())]
    context = Context(
        project_id="0123456789",
        project_name="fest-app",
        decisions=list(decisions),
        progress=list(progress),
        **{"total_entries": len(entries), "redactions": 0} | more,
    )
    result = ContextResult(context=context, queued=list(queue))
    if offline:
        result.cached_at, result.problem = NOW, "Can't reach the brain server."
    return render_brief(result)


def words(letter, length):
    """Text of exactly this length that ends in its own way, so a cut would show."""
    return f"{letter * (length - 5)} end."


def largest(text=words):
    """Everything at its limit: more than any real project will have."""
    where = {"branch": "b" * 300, "agent": "a" * 100, "author": "Z" * 40}
    decisions = [
        entry("decision", topic="goal", choice=text("G", 500), why=text("w", 1000), **where),
        entry("decision", topic="plan", choice=text("P", 1500), why=text("w", 1000), **where),
        *(
            entry(
                "decision",
                topic=f"{'t' * 57}{n:03}",
                choice=text("C", 494) + f" {n:05}",
                why=text("w", 1000),
                rejected=text("r", 1000),
                **where,
            )
            for n in range(50)
        ),
    ]
    progress = [
        entry(
            session_id=f"s{n}",
            done=text("D", 1000),
            next=text("N", 1000),
            tried=text("T", 1000),
            **where,
        )
        for n in range(10)
    ]
    clashes = [
        entry(
            "decision",
            topic=f"{'c' * 57}{n % 9:03}",
            status="clash",
            choice=text("X", 500),
            why=text("w", 1000),
            **where,
        )
        for n in range(90)
    ]
    more = [Pointer(topic=f"{'m' * 57}{n:03}", id=new_id("decision")) for n in range(100)]
    return {
        "decisions": decisions,
        "progress": progress,
        "clashes": clashes,
        "more_decisions": more,
        "decision_count": 2000,
        "total_entries": 10_000,
    }


def many_lines(letter, length):
    return (f"{letter}\n" * length)[: length - 1] + letter


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("text", [words, many_lines])
def test_never_over_10000_characters(text, offline):
    project = largest(text)
    assert len(brief(**project, offline=offline)) <= LIMIT == 10_000

    waiting = [
        queued(done=text("D", 1000), next=text("N", 1000), tried=text("T", 1000)) for _ in range(40)
    ]
    waiting += [
        queued("decision", topic="plan", choice=text("Q", 1500), why=text("w", 1000), proposed=True)
        for _ in range(40)
    ]
    assert len(brief(**project, queue=waiting, offline=offline)) <= LIMIT
    nothing = ContextResult(context=None, queued=waiting, problem="Can't reach it. " * 100)
    assert len(render_brief(nothing)) <= LIMIT


def test_goal_plan_and_latest_progress_are_whole():
    text = brief(**largest(), offline=True)
    for letter, length in (("G", 500), ("P", 1500), ("D", 1000), ("N", 1000), ("T", 1000)):
        assert words(letter, length) in text, letter


def test_decisions_are_whole_or_pointers():
    project = largest()
    text = brief(**project)
    choices = {d.body.choice for d in project["decisions"]}
    shown = set(re.findall(r"C{20,}.*?\d{5}", text))
    assert shown and shown <= choices
    assert len(re.findall("C{20,}", text)) == len(shown)  # and no part of any other
    assert "X" * 20 not in text or words("X", 500) in text


def test_newest_decisions_come_first():
    text = brief(**largest())
    assert "C end. 00000" in text and "C end. 00049" not in text


def test_missing_topic_names_are_counted():
    topics = [Pointer(topic=f"topic_{n}", id=new_id("decision")) for n in range(100)]
    decisions = [entry("decision", topic=f"new_{n}", choice=words("C", 500)) for n in range(50)]
    text = brief(decisions, more_decisions=topics, decision_count=1000, total_entries=1000)
    names = {d.topic for d in decisions} | {t.topic for t in topics}
    shown = {name for name in names if re.search(rf"\b{name}\b", text)}
    left_out = int(re.search(r"and (\d+) more", text)[1])
    assert len(shown) > 10 and len(shown) + left_out == 1000


def test_other_sessions_always_show_who():
    others = [
        entry(session_id="s2", author="Ravi", branch="emails", minutes=180, next=words("L", 1000)),
        entry(session_id="s3", author="Meera", branch="fees", minutes=300, next="Add tests."),
    ]
    text = brief(progress=[entry(), *others])
    section = text.split("OTHER SESSIONS")[1]
    for part in ("Ravi", "branch emails", "3 hours ago", others[0].id, "Meera", others[1].id):
        assert part in section
    assert "Next: Add tests." in section and "LLLL" not in text
    assert len(section) < 700


def test_only_the_latest_note_of_each_session_is_needed():
    """An older server sends every note, and every version of a decision."""
    progress = [entry(done=f"Step {n}", minutes=9 - n) for n in range(9, 0, -1)]
    old = entry("decision", choice="Use files.", status="replaced", minutes=5)
    text = brief([entry("decision"), old], progress)
    assert "Step 9" in text and "Step 8" not in text and "OTHER SESSIONS" not in text
    assert "Use SQLite." in text and "Use files." not in text
    assert "9 more notes" in text


def test_long_clash_lists_end_with_a_count():
    text = brief(**largest())
    section = text.split("CLASHING DECISIONS")[1].split("\n\n")[0]
    assert len(section) <= 1000 and re.search(r"and \d+ more", section)


def test_small_project_shows_everything():
    decisions = [
        entry("decision", topic="goal", choice="A fest app.", why="The fest needs one."),
        entry("decision", topic="plan", choice="1) Form 2) Fees", why="Small steps."),
        entry("decision", rejected="Files, because two people write at once."),
        entry("decision", topic="payments", choice="No online payments.", why="No budget."),
    ]
    progress = [entry(tried="Checking in the browser"), entry(session_id="s2", done="Set up")]
    text = brief(decisions, progress)
    for d in decisions:
        assert d.body.choice in text and d.body.why in text and d.id in text
    assert "Files, because two people write at once." in text
    assert "Checking in the browser" in text and "Check duplicates" in text
    assert "more note" not in text


def test_details_are_left_out_before_decisions():
    """Ten decisions with long reasons: every choice must still be there."""
    decisions = [
        entry("decision", topic=f"topic {n}", choice=f"Choice {n}.", why=words("w", 1000))
        for n in range(10)
    ]
    text = brief(decisions)
    assert all(f"Choice {n}." in text for n in range(10))
    assert words("w", 1000) in text and "Search by ID" in text


def test_hindi_and_emoji_text_is_intact():
    choice = "पंजीकरण केवल कॉलेज ईमेल से होगा 🎉"
    text = brief([entry("decision", choice=choice)], [entry(next="ईमेल जाँचो ✅")])
    assert choice in text and "ईमेल जाँचो ✅" in text


def test_long_branch_names_are_shortened():
    text = brief(progress=[entry(branch="feature/" + "x" * 200)])
    assert "branch feature/" + "x" * 51 + "…" in text


def test_own_unshared_work_comes_first():
    """The newest note on this laptop is the best place to go on from."""
    text = brief(
        progress=[entry(author="Ravi", done="Shared", session_id="s2")],
        queue=[queued(done="Older"), queued(done="Newer")],
        offline=True,
    )
    latest = text.split("LAST PROGRESS")[1].split("\n\n")[0]
    assert "not shared yet" in latest and "Newer" in latest
    assert "Older" in text.split("ONLY ON THIS LAPTOP")[1].split("\n\n")[0]
    assert "Ravi" in text.split("OTHER SESSIONS")[1]


def test_waiting_decisions_are_shown_as_proposals():
    text = brief([entry("decision")], queue=[queued("decision", choice="Use files.", proposed=True)])
    assert "(PROPOSED, not decided yet) Use files." in text and "Use SQLite." in text


def test_decisions_about_the_next_step_come_first():
    project = largest()
    rule = entry("decision", topic="wristbands", choice="Never reuse an ID.", minutes=9999)
    text = brief(**project, related=[rule])
    assert text.index("Never reuse an ID.") < text.index("C end. 00000")
    assert len(text) <= LIMIT


def test_a_related_decision_is_counted_once():
    decisions = [entry("decision", topic=f"topic {n}", choice=f"Choice {n}.") for n in range(5)]
    text = brief(decisions, related=[decisions[3]], decision_count=5)
    assert text.count("Choice 3.") == 1 and text.index("Choice 3.") < text.index("Choice 0.")
    assert "MORE DECISIONS" not in text
    old = entry("decision", topic="old", choice="Old rule.")
    text = brief(decisions, related=[old], decision_count=8, total_entries=8)
    assert "Old rule." in text and "2 more" in text.split("MORE DECISIONS")[1]


def test_a_related_decision_is_not_named_again():
    old = entry("decision", topic="old", choice="Old rule.")
    named = [Pointer(topic="old", id=old.id), Pointer(topic="older", id="d_older00000")]
    text = brief(related=[old], more_decisions=named, decision_count=2, total_entries=2)
    assert text.count(old.id) == 1
    assert "older [d_older00000]" in text.split("MORE DECISIONS")[1]
