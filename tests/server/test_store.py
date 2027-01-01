"""What the brain remembers, and who may see it."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from project_brain.models import new_id, normalise_topic
from project_brain.secret_filter import filter_secrets
from project_brain.server.store import IdInUse, LastOwnerDevice, NameTaken, Store


def raw_files(db_path):
    return b"".join(p.read_bytes() for p in db_path.parent.glob("brain.db*"))


# --- Saving ---------------------------------------------------------------


def test_data_survives_reopening(store, owner, progress, db_path):
    saved = store.add_entry(owner, progress())
    store.close()

    reopened = Store(db_path)
    assert reopened.entry(owner.project_id, saved.id) == saved
    reopened.close()


def test_entry_records_who_and_where(store, owner, progress):
    saved = store.add_entry(owner, progress(branch="main", commit="abc123"))
    assert (saved.author, saved.device) == ("Asha", "laptop")
    assert (saved.branch, saved.commit) == ("main", "abc123")


def test_same_id_is_stored_once(store, owner, progress):
    entry = progress()
    assert store.add_entry(owner, entry) == store.add_entry(owner, entry)
    assert store.context(owner.project_id).total_entries == 1


@pytest.mark.parametrize("wrong_by", [timedelta(0), timedelta(hours=-3), timedelta(hours=3)])
def test_resending_later_is_not_a_reused_id(store, owner, progress, clock, wrong_by):
    laptop_time = clock.now + wrong_by
    entry = progress(created_at=laptop_time, sent_at=laptop_time)
    first = store.add_entry(owner, entry)
    clock.forward(hours=2)

    later = entry.model_copy(update={"sent_at": clock.now + wrong_by})
    again = store.add_entry(owner, later)

    assert again == first
    assert store.context(owner.project_id).total_entries == 1


def test_resending_a_topic_written_differently_is_fine(store, owner, decision):
    entry = decision(topic="Data-Base")
    first = store.add_entry(owner, entry)
    assert store.add_entry(owner, entry) == first


@pytest.mark.parametrize("change", ["body", "session_id", "created_at"])
def test_reused_id_with_different_content_is_refused(store, owner, progress, clock, change):
    entry = progress()
    store.add_entry(owner, entry)
    other = {
        "body": progress(done="Something else").body,
        "session_id": "s2",
        "created_at": clock.now - timedelta(minutes=1),
    }

    with pytest.raises(IdInUse):
        store.add_entry(owner, entry.model_copy(update={change: other[change]}))


def test_many_agents_can_save_at_once(store, owner, progress):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: store.add_entry(owner, progress(done=f"Step {n}")), range(80)))
    assert store.context(owner.project_id).total_entries == 80


def test_saves_wait_for_each_other_on_a_slow_disk(db_path, monkeypatch, progress):
    """SQLite gives up on a save that is unlucky for too long, so we take turns ourselves."""
    from project_brain.server import store as module

    def impatient(open_it):
        def opened(path):
            db = open_it(path)
            db.execute("PRAGMA busy_timeout = 0")  # as if the wait had already run out
            return db

        return opened

    monkeypatch.setattr(module, "connect", impatient(module.connect))
    monkeypatch.setattr(module, "open_db", impatient(module.open_db))
    store = Store(db_path)
    _, token = store.create_project("fest-app", owner="Asha", device="laptop")
    owner = store.caller(token)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: store.add_entry(owner, progress(done=f"Step {n}")), range(80)))
    assert store.context(owner.project_id).total_entries == 80
    store.close()


# --- Limits ---------------------------------------------------------------


def test_limits_refuse_never_cut(progress, decision):
    with pytest.raises(ValidationError, match="500.*rewrite"):
        decision(choice="x" * 501)
    with pytest.raises(ValidationError, match="1,500.*rewrite"):
        decision(topic="Plan", choice="x" * 1501)
    with pytest.raises(ValidationError, match="1,000.*rewrite"):
        progress(done="x" * 1001)
    assert len(decision(topic="Plan", choice="x" * 1500).body.choice) == 1500


def test_limits_count_characters(decision):
    assert len(decision(choice="क" * 500).body.choice) == 500


def test_required_text_cannot_be_blank(progress, decision):
    with pytest.raises(ValidationError, match="next"):
        progress(next="  ")
    with pytest.raises(ValidationError, match="topic"):
        decision(topic=" - ")


def test_ids_must_match_the_kind(progress):
    with pytest.raises(ValidationError):
        progress(id=new_id("decision"))


def test_ids_are_short_and_different():
    ids = {new_id("decision") for _ in range(1000)}
    assert len(ids) == 1000
    assert all(i.startswith("d_") and len(i) == 12 for i in ids)


def test_topics_are_normalised(store, owner, decision):
    assert normalise_topic("Data-Base") == normalise_topic(" data  base ") == "data_base"
    assert store.add_entry(owner, decision(topic="Data-Base")).topic == "data_base"


# --- Time -----------------------------------------------------------------


def test_wrong_clock_is_corrected(store, owner, progress, clock):
    slow = clock.now - timedelta(hours=3)
    saved = store.add_entry(owner, progress(created_at=slow, sent_at=slow))
    assert abs(saved.created_at - clock.now) < timedelta(seconds=1)


def test_impossible_times_fall_back_to_arrival(store, owner, progress, clock):
    future = progress(created_at=clock.now + timedelta(days=1), sent_at=clock.now)
    ancient = progress(
        created_at=datetime(1, 1, 2, tzinfo=timezone.utc),
        sent_at=datetime(9999, 1, 1, tzinfo=timezone.utc),
    )
    for entry in (future, ancient):
        assert store.add_entry(owner, entry).created_at == clock.now


@pytest.mark.parametrize("wrong_by", [timedelta(0), timedelta(hours=-3), timedelta(hours=3)])
def test_slow_delivery_does_not_change_the_order(store, owner, progress, clock, wrong_by):
    """The first save takes 9 seconds to arrive, because the server was asleep."""
    laptop = clock.now + wrong_by
    first = progress(done="First", created_at=laptop, sent_at=laptop)
    clock.forward(seconds=9)
    store.add_entry(owner, first)

    sent = laptop + timedelta(seconds=9)
    created = laptop + timedelta(seconds=5)
    store.add_entry(owner, progress(done="Second", created_at=created, sent_at=sent))

    assert [e.body.done for e in store.all_entries(owner.project_id)] == ["First", "Second"]
    assert [e.body.done for e in store.context(owner.project_id).progress] == ["Second"]


def test_late_save_is_not_latest(store, owner, progress, clock):
    ten, eleven = clock.now - timedelta(hours=2), clock.now - timedelta(hours=1)
    clock.now = eleven
    store.add_entry(owner, progress(done="Newer", created_at=eleven, sent_at=eleven))
    clock.forward(hours=1)
    store.add_entry(owner, progress(done="Older", created_at=ten, sent_at=clock.now))

    assert [e.body.done for e in store.all_entries(owner.project_id)] == ["Older", "Newer"]
    assert [e.body.done for e in store.context(owner.project_id).progress] == ["Newer"]


# --- Reading --------------------------------------------------------------


def test_projects_are_isolated(store, owner, progress):
    saved = store.add_entry(owner, progress(done="Private"))
    other_id, _ = store.create_project("other", owner="Ravi", device="pc")

    assert store.entry(other_id, saved.id) is None
    assert store.search(other_id, "Private") == []
    assert store.all_entries(other_id) == []
    assert store.context(other_id).total_entries == 0
    assert store.redact(other_id, saved.id) is False


@pytest.mark.parametrize("query", ['"', "a-b", "AND OR", "*", "", "NEAR(", "x\x00y", "col:x"])
def test_search_survives_odd_input(store, owner, progress, query):
    store.add_entry(owner, progress())
    store.search(owner.project_id, query)


def test_search_finds_words_however_they_are_written(store, owner, progress, decision):
    saved = store.add_entry(owner, progress(done="Added a duplicate check", next="पंजीकरण जाँच"))
    choice = store.add_entry(owner, decision(topic="email provider"))

    for query in ("duplicate-check", "duplicates", "पंजीकरण"):
        assert [e.id for e in store.search(owner.project_id, query)] == [saved.id]
    assert [e.id for e in store.search(owner.project_id, "email_provider")] == [choice.id]


def test_best_match_comes_first(store, owner, progress):
    store.add_entry(owner, progress(done="Sent an email", next="Rest"))
    both = store.add_entry(owner, progress(done="Chose the email provider", next="Rest"))
    assert store.search(owner.project_id, "email provider")[0].id == both.id


# --- Redaction ------------------------------------------------------------


def test_redaction_blanks_text_everywhere(store, owner, progress, db_path):
    saved = store.add_entry(owner, progress(done="The key is hunter2zebra", tried="hunter2zebra"))

    assert store.redact(owner.project_id, saved.id) is True

    blank = store.entry(owner.project_id, saved.id)
    assert blank.redacted and "hunter2zebra" not in blank.model_dump_json()
    assert store.search(owner.project_id, "hunter2zebra") == []
    context = store.context(owner.project_id)
    assert (context.total_entries, context.redactions) == (1, 1)
    store.close()
    assert b"hunter2zebra" not in raw_files(db_path)


def test_resend_never_restores_redacted_text(store, owner, progress):
    entry = progress(done="The key is hunter2zebra")
    store.add_entry(owner, entry)
    store.redact(owner.project_id, entry.id)

    again = store.add_entry(owner, entry)

    assert again.redacted
    assert store.context(owner.project_id).total_entries == 1
    assert store.search(owner.project_id, "hunter2zebra") == []


# --- People and devices ---------------------------------------------------


def join(store, owner, name, device="laptop"):
    code = store.create_invite(owner, name)
    return store.caller(store.redeem_invite(owner.project_id, code, device))


def test_invites_work_once(store, owner):
    code = store.create_invite(owner, "Ravi")
    token = store.redeem_invite(owner.project_id, code, "pc")

    assert store.caller(token).name == "Ravi"
    assert store.caller(token).role == "member"
    assert store.redeem_invite(owner.project_id, code, "pc") is None


def test_invites_expire_after_7_days(store, owner, clock):
    code = store.create_invite(owner, "Ravi")
    clock.forward(days=7, seconds=1)
    assert store.redeem_invite(owner.project_id, code, "pc") is None


def test_invites_belong_to_one_project(store, owner):
    other_id, _ = store.create_project("other", owner="Mina", device="pc")
    code = store.create_invite(owner, "Ravi")
    assert store.redeem_invite(other_id, code, "pc") is None


def test_a_new_invite_replaces_a_lost_one(store, owner):
    lost = store.create_invite(owner, "Ravi")
    fresh = store.create_invite(owner, "Ravi")
    assert store.redeem_invite(owner.project_id, lost, "pc") is None
    assert store.redeem_invite(owner.project_id, fresh, "pc")


@pytest.mark.parametrize("name", ["Asha", "asha", " Asha "])
def test_cannot_invite_an_existing_name(store, owner, name):
    with pytest.raises(NameTaken):
        store.create_invite(owner, name)


def test_second_device_has_its_own_token(store, owner):
    code = store.create_device_invite(owner)
    second = store.caller(store.redeem_invite(owner.project_id, code, "desktop"))

    assert (second.name, second.role) == ("Asha", "owner")
    assert second.device_id != owner.device_id


def test_revoking_a_person_ends_all_their_access(store, owner):
    code = store.create_invite(owner, "Ravi")
    token = store.redeem_invite(owner.project_id, code, "pc")
    ravi = store.caller(token)
    own_device = store.create_device_invite(ravi)
    for_a_friend = store.create_invite(ravi, "Mina")

    assert store.revoke(owner.project_id, "ravi") is True

    assert store.caller(token) is None
    assert store.redeem_invite(owner.project_id, own_device, "pc2") is None
    assert store.redeem_invite(owner.project_id, for_a_friend, "pc3") is None
    assert store.revoke(owner.project_id, "nobody") is False


def test_one_device_can_be_revoked_alone(store, owner):
    code = store.create_device_invite(owner)
    desktop = store.redeem_invite(owner.project_id, code, "desktop")

    assert store.revoke(owner.project_id, "Asha", device="desktop") is True

    assert store.caller(desktop) is None
    with pytest.raises(LastOwnerDevice):
        store.revoke(owner.project_id, "Asha", device="laptop")
    with pytest.raises(LastOwnerDevice):
        store.revoke(owner.project_id, "Asha")


def test_recovery_moves_the_owner_to_a_new_laptop(store, owner):
    second = store.redeem_invite(owner.project_id, store.create_device_invite(owner), "desktop")
    ravi = store.redeem_invite(owner.project_id, store.create_invite(owner, "Ravi"), "pc")
    other_id, other = store.create_project("other", owner="Asha", device="laptop")
    unused = [store.create_device_invite(owner), store.create_invite(owner, "Mina")]
    kept = store.create_invite(store.caller(ravi), "Meera")

    new = store.caller(store.recover_owner(owner.project_id, "new laptop"))

    assert (new.member_id, new.role) == (owner.member_id, "owner")
    assert store.caller(second) is None  # whoever has an old laptop is out
    for code in unused:
        assert store.redeem_invite(owner.project_id, code, "pc2") is None
    assert store.caller(ravi) and store.caller(other)  # nobody else is affected
    assert store.redeem_invite(owner.project_id, kept, "pc3")
    assert store.revoke(owner.project_id, "Ravi") is True
    assert store.recover_owner("nosuchproject", "pc") is None


def test_raw_tokens_are_not_stored(store, db_path):
    project_id, token = store.create_project("p", owner="Asha", device="laptop")
    code = store.create_invite(store.caller(token), "Ravi")
    store.close()
    files = raw_files(db_path)
    assert project_id.encode() in files  # proves we are reading the data
    assert token.encode() not in files and code.encode() not in files


def test_our_own_tokens_are_recognised_as_secrets(store, owner):
    _, token = store.create_project("p", owner="Asha", device="laptop")
    code = store.create_invite(owner, "Ravi")
    for secret in (token, code):
        assert filter_secrets(f"join with {secret} today")[1] == ["brain-token"]
