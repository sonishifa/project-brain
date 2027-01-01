"""Saving and reading when the server is slow, down or wrong."""

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from project_brain.helper.client import BrainClient, Refused
from project_brain.helper.config import ProjectConfig, save_token
from project_brain.helper.queue import Queue
from project_brain.models import NewEntry, new_id


def progress(done="Built the form", **fields):
    now = datetime.now(timezone.utc)
    fields = {
        "id": new_id("progress"),
        "agent": "claude-code",
        "session_id": "s1",
        "created_at": now,
        "sent_at": now,
    } | fields
    return NewEntry(kind="progress", body={"done": done, "next": "Next"}, **fields)


def decision(**fields):
    entry = progress().model_dump() | {"id": new_id("decision")} | fields
    body = {"choice": "Use SQLite.", "why": "Simple."}
    return NewEntry(**entry | {"kind": "decision", "topic": "database", "body": body})


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    """Connect to a server as a new helper on the same laptop."""
    monkeypatch.setenv("BRAIN_HOME", str(tmp_path / "home"))
    clients = []

    def connect(url, project_id="0123456789", token="t", **options):
        config = ProjectConfig(server=url, project_id=project_id, name="fest-app")
        if token:
            save_token(config, token)
        clients.append(BrainClient(config, **options))
        return clients[-1]

    yield connect
    for client in clients:
        client.close()


@pytest.fixture
def project(brain):
    db = brain.database()
    project_id, token = db.create_project("fest-app", owner="Asha", device="laptop")
    yield {"project_id": project_id, "token": token}
    db.close()


@pytest.fixture
def client(laptop, brain, project):
    return laptop(brain.url, **project)


def rejected(tmp_path):
    return list((tmp_path / "home").rglob("rejected/*.json"))


# --- Saving ---------------------------------------------------------------


def test_save_and_read(client):
    assert client.save(progress()).status == "saved"
    assert client.save(decision()).status == "saved"
    result = client.context()
    assert result.cached_at is None and result.queued == []
    assert result.context.total_entries == 2


def test_progress_is_queued_then_sent(client, brain):
    brain.stop()
    assert client.save(progress("One", session_id="s1")).status == "queued"
    assert client.save(progress("Two", session_id="s2")).status == "queued"
    brain.start()
    client.flush()

    result = client.context()
    assert [e.body.done for e in result.context.progress] == ["Two", "One"]
    assert result.queued == []


def test_queue_is_sent_before_a_new_save(client, brain):
    brain.stop()
    client.save(progress("One", session_id="s1"))
    brain.start()
    client.flush()
    assert client.save(progress("Two", session_id="s2")).status == "saved"
    assert [e.body.done for e in client.context().context.progress] == ["Two", "One"]


def test_queue_survives_a_restart(client, laptop, brain, project):
    brain.stop()
    client.save(progress())
    brain.start()
    fresh = laptop(brain.url, **project)
    fresh.flush()
    assert fresh.context().context.total_entries == 1


def test_offline_decision_waits_as_a_proposal(client, brain):
    brain.stop()
    result = client.save(decision())
    assert (result.status, result.code) == ("queued", "offline")
    assert [e.proposed for e in client.context().queued] == [True]
    brain.start()
    client.flush()
    assert client.context().context.decisions[0].version == 1


def test_lost_reply_does_not_make_a_decision_clash_with_itself(client, brain):
    """The server saved it, but the laptop never heard and sends it again."""
    client.save(decision())
    client.context()
    change = decision(replaces=client.context().context.decisions[0].id)
    client.save(change)
    client.queue.add(change.model_copy(update={"proposed": True}))
    client.flush()
    context = client.context().context
    assert (context.total_entries, context.clashes) == (2, [])


def test_background_check_sends_the_queue(laptop, brain, project):
    client = laptop(brain.url, **project, interval=0.05)
    brain.stop()
    client.wake()
    client.save(progress())
    brain.start()
    for _ in range(100):
        if not client.context().queued:
            break
        time.sleep(0.05)
    assert client.context().context.total_entries == 1


def test_two_helpers_can_flush_together(client, laptop, brain, project):
    brain.stop()
    for n in range(10):
        client.save(progress(f"Step {n}"))
    brain.start()
    helpers = [client, *(laptop(brain.url, **project) for _ in range(3))]
    problems = []

    def flush(helper):
        try:
            helper.flush()
        except Exception as e:
            problems.append(e)

    threads = [threading.Thread(target=flush, args=(h,)) for h in helpers]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert problems == []
    assert client.context().context.total_entries == 10
    assert client.context().queued == []


# --- Reading --------------------------------------------------------------


def test_offline_context_includes_queued_saves(client, laptop, brain, project):
    client.save(progress("Shared"))
    client.context()
    brain.stop()
    client.save(progress("Not shared"))

    other = laptop(brain.url, **project).context()

    assert [e.body.done for e in other.context.progress] == ["Shared"]
    assert [e.body.done for e in other.queued] == ["Not shared"]
    assert datetime.now(timezone.utc) - other.cached_at < timedelta(minutes=1)


def test_no_cache_is_not_an_empty_project(client, brain):
    brain.stop()
    client.save(progress())
    result = client.context()
    assert result.context is None and len(result.queued) == 1
    assert result.problem


def test_local_server_down_says_run_brain_serve(client, laptop, brain):
    brain.stop()
    assert "with: brain serve" in client.context().problem
    far = laptop("https://brain.invalid", timeout=1, first_timeout=1)
    assert "with: brain serve" not in far.context().problem


def test_redaction_clears_the_cache(client, laptop, brain, project):
    entry = progress("zebrakey")
    client.save(entry)
    client.context()
    db = brain.database()
    db.redact(project["project_id"], entry.id)
    db.close()

    client.save(progress("Other"))  # any reply tells the helper
    brain.stop()

    result = laptop(brain.url, **project).context()
    assert result.context is None or "zebrakey" not in result.context.model_dump_json()


def test_removed_person_does_not_see_the_cache(client, laptop, brain, project, tmp_path):
    client.save(progress())
    db = brain.database()
    owner = db.caller(project["token"])
    code = db.create_invite(owner, "Ravi")
    ravi = db.redeem_invite(project["project_id"], code, "pc")
    member = laptop(brain.url, project_id=project["project_id"], token=ravi)
    member.context()
    db.revoke(project["project_id"], "Ravi")
    db.close()

    with pytest.raises(Refused, match="brain join"):
        member.context()
    brain.stop()
    assert member.context().context is None


def test_newer_server_can_add_fields(laptop, stub):
    entry = progress().model_dump(mode="json") | {
        "seq": 1, "author": "A", "device": "d", "redacted": False, "mood": "good",
        "received_at": "2027-01-01T00:00:00Z", "laptop_created_at": "2027-01-01T00:00:00Z",
    }  # fmt: skip
    entry["body"]["confidence"] = "high"
    assert laptop(stub(lambda *_: (200, entry, 0))).entry(entry["id"]).body.done


# --- Wrong or slow replies ------------------------------------------------


def refusal(status, code="x"):
    return status, {"error": {"code": code, "message": "Because."}}, 0


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
def test_temporary_failure_stays_queued(laptop, stub, tmp_path, status):
    client = laptop(stub(lambda *_: refusal(status)))
    assert client.save(progress()).status == "queued"
    client.flush()
    assert rejected(tmp_path) == []
    assert len(client.queue.entries()) == 1


def test_login_page_is_not_a_successful_save(laptop, stub):
    client = laptop(stub(lambda *_: (200, "<html>Sign in to Wi-Fi</html>", 0)))
    assert client.save(progress()).status == "queued"
    assert client.context().context is None


def test_permanent_refusal_is_kept(laptop, stub, brain, tmp_path):
    down = {"now": True}
    client = laptop(stub(lambda *_: refusal(503) if down["now"] else refusal(400, "invalid")))
    client.save(progress("Keep me"))
    down["now"] = False
    client.flush()

    [kept] = rejected(tmp_path)
    assert "Keep me" in kept.read_text(encoding="utf-8") and "Because." in kept.read_text(encoding="utf-8")
    assert client.queue.entries() == []


def test_refused_save_shows_the_servers_words(laptop, stub):
    result = laptop(stub(lambda *_: refusal(400, "new_rule"))).save(progress())
    assert (result.status, result.code, result.message) == ("refused", "new_rule", "Because.")


def test_damaged_queue_file_does_not_block_the_rest(client, brain, tmp_path):
    brain.stop()
    client.save(progress())
    (client.queue.folder / "00000000-broken.json").write_text("{oops", encoding="utf-8")
    brain.start()
    client.flush()
    assert client.context().context.total_entries == 1
    assert len(rejected(tmp_path)) == 1


def test_id_in_use_gets_a_new_id(client, brain, project):
    taken = progress("Someone else's")
    client.save(taken)
    brain.stop()
    client.save(progress("Mine", id=taken.id))
    follow_up = decision(replaces=taken.id, proposed=True)
    client.queue.add(follow_up)
    brain.start()
    client.flush()

    context = client.context().context
    mine = next(e for e in context.progress if e.body.done == "Mine")
    assert mine.id != taken.id
    assert context.clashes[0].replaces == mine.id


def test_id_in_use_while_online(client):
    taken = progress("First")
    client.save(taken)
    result = client.save(progress("Second", id=taken.id))
    assert result.status == "saved" and result.entry.id != taken.id


def test_slow_first_request_is_allowed(laptop, stub):
    url = stub(lambda *_: (200, [], 0.6))
    client = laptop(url, first_timeout=3, timeout=0.2)
    assert client.search("a") == []
    with pytest.raises(Refused, match="reach"):
        client.search("a")


def test_server_may_fall_asleep_during_a_session(laptop, stub):
    """Free hosting sleeps after a few idle minutes and needs time to wake."""
    wait = {"now": 0}
    url = stub(lambda *_: (200, [], wait["now"]))
    client = laptop(url, first_timeout=3, timeout=0.2, asleep_after=0.3)
    client.search("a")
    wait["now"] = 0.6
    with pytest.raises(Refused, match="reach"):
        client.search("a")  # just answered, so it can't be asleep
    time.sleep(0.4)
    assert client.search("a") == []


def test_saves_made_at_the_same_moment_keep_their_order(tmp_path):
    """The clock on Windows can give several saves in a row the same time."""
    queue = Queue(tmp_path)
    moment = datetime.now(timezone.utc)
    notes = [f"Note {n}" for n in range(20)]
    for note in notes:
        queue.add(progress(note).model_copy(update={"created_at": moment}))
    assert [e.body.done for e in queue.entries()] == notes

    file = queue.files()[3]
    queue.change_id(file, queue.read(file), "p_newnewnew2")
    assert [e.body.done for e in queue.entries()] == notes
    assert queue.entries()[3].id == "p_newnewnew2"


def test_flush_stops_at_the_first_failure(laptop, stub):
    asked = []

    def never(method, path, body):
        asked.append(path)
        return 200, "", 30

    client = laptop(stub(never), first_timeout=0.3, timeout=0.3)
    for n in range(5):
        client.queue.add(progress(f"Old {n}"))

    started = time.monotonic()
    assert client.save(progress("New")).status == "queued"
    assert client.save(progress("Newer")).status == "queued"

    assert time.monotonic() - started < 5
    assert len(asked) == 1  # after one failure, later saves don't wait
    assert [e.body.done for e in client.queue.entries()][-2:] == ["New", "Newer"]
    assert len(client.queue.entries()) == 7


def test_long_queue_does_not_stall_the_agent(laptop, stub):
    """Each reply is quick enough, but all of them together are not."""

    def slow(method, path, body):
        if method == "GET":
            return refusal(503)
        sent = json.loads(body)
        extra = {"seq": 1, "author": "A", "device": "d", "redacted": False}
        times = dict.fromkeys(("received_at", "laptop_created_at"), sent["created_at"])
        return 200, sent | extra | times, 0.1

    client = laptop(stub(slow), first_timeout=0.4, timeout=0.4)
    for n in range(100):  # 10 seconds or more in all
        client.queue.add(progress(f"Old {n}"))

    started = time.monotonic()
    result = client.save(progress("New"))
    assert time.monotonic() - started < 5
    assert result.status == "queued"
    assert "reach" not in result.message  # the server is fine, only busy

    started = time.monotonic()
    client.context()
    assert time.monotonic() - started < 5
    assert 0 < len(client.queue.entries()) < 100


def test_damaged_credentials_do_not_lose_a_save(client, tmp_path):
    (tmp_path / "home" / "credentials.json").write_text("{oops", encoding="utf-8")
    result = client.save(progress())
    assert result.status == "queued" and "credentials.json" in result.message


def test_slow_dripping_reply_cannot_stall_the_agent(laptop):
    import socket

    listener = socket.create_server(("127.0.0.1", 0))

    def drip():
        try:
            connection, _ = listener.accept()
            for _ in range(100):
                connection.sendall(b"H")
                time.sleep(0.1)
        except OSError:
            pass

    threading.Thread(target=drip, daemon=True).start()
    client = laptop(f"http://127.0.0.1:{listener.getsockname()[1]}", first_timeout=0.4)
    started = time.monotonic()
    assert client.save(progress()).status == "queued"
    assert time.monotonic() - started < 5  # the whole reply takes 10
    listener.close()


def test_without_a_token_nothing_is_sent(laptop, stub):
    asked = []
    client = laptop(stub(lambda *a: asked.append(a) or (200, {}, 0)), token=None)
    result = client.save(progress())
    assert result.status == "queued" and "brain join" in result.message
    with pytest.raises(Refused, match="brain join"):
        client.context()
    assert asked == []


def test_secrets_never_reach_the_queue(client, brain):
    brain.stop()
    result = client.save(progress("Set password=" + "hunter2"))
    assert result.hidden == ["password"]
    assert "hunter2" not in client.queue.files()[0].read_text(encoding="utf-8")


def test_queue_is_private_to_one_server(laptop, brain, project, stub):
    stopped = laptop(brain.url, **project)
    brain.stop()
    stopped.save(progress("Private"))
    received = []
    url = stub(lambda *a: received.append(json.dumps(str(a))) or refusal(503))
    other = laptop(url, project_id=project["project_id"], token="other")
    other.flush()
    other.context()
    assert "Private" not in "".join(received)
