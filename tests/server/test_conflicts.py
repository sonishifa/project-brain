"""Two people changing the same decision."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from project_brain.models import normalise_topic
from project_brain.server.store import Conflict


@pytest.fixture
def ravi(store, owner):
    code = store.create_invite(owner, "Ravi")
    return store.caller(store.redeem_invite(owner.project_id, code, "pc"))


def current(store, owner, topic="database"):
    [found] = [
        d for d in store.context(owner.project_id).decisions
        if d.topic == topic and d.status == "current"
    ]  # fmt: skip
    return found


# --- Online ---------------------------------------------------------------


def test_a_change_that_names_the_current_decision_is_saved(store, owner, ravi, decision):
    first = store.add_entry(owner, decision())
    second = store.add_entry(ravi, decision(choice="Use Postgres.", replaces=first.id))
    assert (first.version, second.version, second.status) == (1, 2, "current")
    assert store.entry(owner.project_id, first.id).status == "replaced"


def test_stale_change_is_refused(store, owner, ravi, decision):
    first = store.add_entry(owner, decision())
    second = store.add_entry(owner, decision(choice="Use Postgres.", replaces=first.id))
    with pytest.raises(Conflict) as refused:
        store.add_entry(ravi, decision(choice="Use MySQL.", replaces=first.id))
    assert refused.value.current == second
    assert store.context(owner.project_id).total_entries == 2


def test_second_first_decision_is_refused(store, owner, ravi, decision):
    first = store.add_entry(owner, decision())
    with pytest.raises(Conflict) as refused:
        store.add_entry(ravi, decision(choice="Use MySQL."))
    assert refused.value.current == first


@pytest.mark.parametrize("existing", [True, False])
def test_twenty_writers_one_winner(store, owner, decision, existing):
    replaces = store.add_entry(owner, decision()).id if existing else None

    def save(number):
        try:
            entry = decision(choice=f"Use database {number}.", replaces=replaces)
            return store.add_entry(owner, entry)
        except Conflict as e:
            return e

    with ThreadPoolExecutor(20) as pool:
        results = list(pool.map(save, range(20)))
    [winner] = [r for r in results if not isinstance(r, Conflict)]
    assert current(store, owner).id == winner.id
    assert all(r.current.id == winner.id for r in results if isinstance(r, Conflict))


def test_resending_the_winner_succeeds(store, owner, ravi, decision):
    entry = decision()
    first = store.add_entry(owner, entry)
    store.add_entry(ravi, decision(choice="Use Postgres.", replaces=first.id))
    assert store.add_entry(owner, entry).id == first.id


def test_a_save_sent_again_as_a_proposal_is_the_same_save(store, owner, decision):
    """The first reply was lost, so the laptop kept it to send again."""
    entry = decision()
    first = store.add_entry(owner, entry)
    again = entry.model_copy(update={"proposed": True, "replaces": "d_0000000000"})
    assert store.add_entry(owner, again) == first


def test_replacing_an_id_from_another_topic_is_refused(store, owner, decision):
    goal = store.add_entry(owner, decision(topic="goal"))
    database = store.add_entry(owner, decision())
    with pytest.raises(Conflict) as refused:
        store.add_entry(owner, decision(choice="Use MySQL.", replaces=goal.id))
    assert refused.value.current == database
    with pytest.raises(Conflict) as refused:
        store.add_entry(owner, decision(topic="emails", replaces=goal.id))
    assert refused.value.current is None


def test_the_current_decision_is_listed_first_even_with_odd_clocks(
    store, owner, ravi, decision, clock
):
    first = store.add_entry(owner, decision())
    earlier = clock.now - timedelta(hours=1)
    second = store.add_entry(ravi, decision(replaces=first.id, created_at=earlier))
    assert store.context(owner.project_id).decisions[0].id == second.id


def test_a_removed_decision_can_still_be_replaced(store, owner, decision):
    first = store.add_entry(owner, decision())
    store.redact(owner.project_id, first.id)
    assert current(store, owner).id == first.id
    assert store.add_entry(owner, decision(replaces=first.id)).version == 2


@pytest.mark.parametrize("topic", ["database", "Data-base", "databases", "payment database"])
def test_similar_topics_are_suggested(store, owner, decision, topic):
    store.add_entry(owner, decision(topic="database_choice"))
    store.add_entry(owner, decision(topic="receipts"))
    store.add_entry(owner, decision(topic="plan"))
    topic = normalise_topic(topic)
    assert store.similar_topics(owner.project_id, topic) == ["database_choice"]


def test_unrelated_topics_are_not_suggested(store, owner, decision):
    for topic in ("database", "plan", "fee_1", "app_name"):
        store.add_entry(owner, decision(topic=topic))
    for topic in ("emails", "planning", "fee_2", "app_colour"):
        assert store.similar_topics(owner.project_id, topic) == [], topic


# --- Proposals made while offline -----------------------------------------


def test_proposal_is_accepted_if_nothing_changed(store, owner, decision):
    first = store.add_entry(owner, decision())
    late = store.add_entry(owner, decision(choice="B", replaces=first.id, proposed=True))
    assert (late.version, late.status) == (2, "current")
    assert store.context(owner.project_id).clashes == []


@pytest.mark.parametrize("knew_the_old_one", [True, False])
def test_late_proposal_never_replaces_a_newer_decision(
    store, owner, ravi, decision, knew_the_old_one
):
    first = store.add_entry(owner, decision())
    second = store.add_entry(owner, decision(choice="B", replaces=first.id))
    replaces = first.id if knew_the_old_one else None
    late = store.add_entry(ravi, decision(choice="C", replaces=replaces, proposed=True))
    assert (late.version, late.status) == (None, "clash")
    assert current(store, owner).id == second.id
    context = store.context(owner.project_id)
    assert [c.id for c in context.clashes] == [late.id]
    assert late.id not in [d.id for d in context.decisions]


def test_two_offline_changes_to_one_topic(store, owner, decision):
    first = store.add_entry(owner, decision())
    a = store.add_entry(owner, decision(choice="A", replaces=first.id, proposed=True))
    b = store.add_entry(owner, decision(choice="B", replaces=a.id, proposed=True))
    assert (a.version, b.version) == (2, 3)
    assert current(store, owner).id == b.id


def test_offline_chain_shows_one_clash(store, owner, ravi, decision):
    first = store.add_entry(owner, decision())
    store.add_entry(owner, decision(choice="Teammate's", replaces=first.id))
    a = store.add_entry(ravi, decision(choice="A", replaces=first.id, proposed=True))
    b = store.add_entry(ravi, decision(choice="B", replaces=a.id, proposed=True))
    assert [c.id for c in store.context(owner.project_id).clashes] == [b.id]
    assert store.entry(owner.project_id, a.id).status == "settled"


def test_new_decision_settles_a_clash(store, owner, ravi, decision):
    first = store.add_entry(owner, decision())
    late = store.add_entry(ravi, decision(choice="C", proposed=True))
    store.add_entry(owner, decision(choice="Use C after all.", replaces=first.id))
    assert store.context(owner.project_id).clashes == []
    assert store.entry(owner.project_id, late.id).status == "settled"
    assert store.search(owner.project_id, "C")


# --- Telling others -------------------------------------------------------


def test_only_other_sessions_new_decisions_are_returned(store, owner, ravi, decision):
    seen = store.add_entry(owner, decision())
    store.add_entry(owner, decision(topic="mine", session_id="me"))
    theirs = store.add_entry(ravi, decision(topic="emails", session_id="other"))
    found = store.decisions_since(owner.project_id, seen.seq, not_from="me")
    assert [d.id for d in found] == [theirs.id]
    assert store.decisions_since(owner.project_id, theirs.seq, not_from="me") == []


def test_checking_versions_uses_an_index(store, owner, decision):
    store.add_entry(owner, decision())
    plan = store._db.execute(
        "EXPLAIN QUERY PLAN SELECT max(version) FROM entries WHERE project_id = 'x' AND topic = 'y'"
    ).fetchall()
    assert all("SCAN" not in row["detail"] for row in plan) and "INDEX" in plan[0]["detail"]
