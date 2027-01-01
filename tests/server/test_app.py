"""The HTTP server, tested over a real port."""

import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

import httpx2 as httpx
import pytest
import uvicorn

from project_brain import secret_filter
from project_brain.models import new_id
from project_brain.server.app import create_app, load_setup_key

SETUP_KEY = "setup-key-for-tests-only"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def progress(done="Built the form", **fields):
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": new_id("progress"),
        "kind": "progress",
        "body": {"done": done, "next": "Check duplicates"},
        "agent": "claude-code",
        "session_id": "s1",
        "created_at": now,
        "sent_at": now,
    } | fields


@pytest.fixture
def serve(tmp_path):
    """Start a real server in this process. Returns a client for it."""
    running = []

    def start(**options):
        app = create_app(tmp_path / "brain.db", SETUP_KEY, **options)
        server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
        thread = threading.Thread(target=server.run)
        thread.start()
        while not server.started:
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        client = httpx.Client(base_url=f"http://127.0.0.1:{port}")
        running.append((client, server, thread))
        return client

    yield start
    for client, server, thread in running:
        client.close()
        server.should_exit = True
        thread.join()


@pytest.fixture
def api(serve):
    return serve()


def new_project(api, name="fest-app", owner="Asha"):
    reply = api.post(
        "/v1/projects",
        json={"name": name, "owner": owner, "device": "laptop"},
        headers=auth(SETUP_KEY),
    )
    assert reply.status_code == 201, reply.text
    return reply.json()["project_id"], reply.json()["token"]


def join(api, project_id, token, name="Ravi"):
    code = api.post("/v1/invites", json={"name": name}, headers=auth(token)).json()["code"]
    reply = api.post("/v1/join", json={"project_id": project_id, "code": code, "device": "pc"})
    assert reply.status_code == 201, reply.text
    return reply.json()["token"]


def error(reply):
    assert set(reply.json()) == {"error"}, reply.text
    assert reply.json()["error"]["message"]
    return reply.status_code, reply.json()["error"]["code"]


# --- Using the brain ------------------------------------------------------


def test_health_is_open(api):
    reply = api.get("/health")
    assert reply.status_code == 200
    assert reply.json()["ok"] is True and reply.json()["version"]


def test_a_teammate_reads_what_was_saved(api):
    project_id, asha = new_project(api)
    ravi = join(api, project_id, asha)
    entry = progress()

    assert api.post("/v1/entries", json=entry, headers=auth(asha)).status_code == 201

    context = api.get("/v1/context", headers=auth(ravi)).json()
    assert context["project_name"] == "fest-app"
    assert context["progress"][0]["body"]["done"] == "Built the form"
    assert context["progress"][0]["author"] == "Asha"
    assert api.get(f"/v1/entries/{entry['id']}", headers=auth(ravi)).json()["id"] == entry["id"]
    found = api.get("/v1/search", params={"q": "form"}, headers=auth(ravi)).json()
    assert [e["id"] for e in found] == [entry["id"]]
    assert len(api.get("/v1/export", headers=auth(ravi)).json()) == 1


def test_second_laptop_joins_with_a_device_invite(api):
    project_id, token = new_project(api)
    code = api.post("/v1/invites", json={"own_device": True}, headers=auth(token)).json()["code"]
    reply = api.post("/v1/join", json={"project_id": project_id, "code": code, "device": "pc"})
    assert reply.json()["name"] == "Asha"


def test_owner_can_redact_and_revoke(api):
    project_id, asha = new_project(api)
    ravi = join(api, project_id, asha)
    entry = progress(done="Oops, zebrakey")
    saved = api.post("/v1/entries", json=entry, headers=auth(ravi))
    assert saved.headers["X-Brain-Redactions"] == "0"

    reply = api.post("/v1/redact", json={"id": entry["id"]}, headers=auth(asha))
    assert (reply.status_code, reply.headers["X-Brain-Redactions"]) == (200, "1")
    context = api.get("/v1/context", headers=auth(ravi))
    assert context.headers["X-Brain-Redactions"] == "1" and "zebrakey" not in context.text

    assert api.post("/v1/revoke", json={"name": "Ravi"}, headers=auth(asha)).status_code == 200
    assert error(api.get("/v1/context", headers=auth(ravi))) == (401, "unauthorized")


# --- Refusing -------------------------------------------------------------


@pytest.mark.parametrize("headers", [{}, auth("wrong"), auth(SETUP_KEY), {"Authorization": "x"}])
def test_bad_tokens_get_401(api, headers):
    for path in ("/v1/context", "/v1/search?q=a", "/v1/export", "/v1/entries/p_0"):
        assert error(api.get(path, headers=headers)) == (401, "unauthorized")
    assert error(api.post("/v1/entries", json=progress(), headers=headers))[0] == 401


def test_projects_need_the_setup_key(api):
    _, token = new_project(api)
    body = {"name": "x", "owner": "y", "device": "z"}
    for headers in ({}, auth("wrong"), auth(token)):
        assert error(api.post("/v1/projects", json=body, headers=headers))[0] == 401


def test_recovery_needs_the_setup_key(api):
    project_id, asha = new_project(api)
    body = {"project_id": project_id, "device": "new laptop"}
    for headers in ({}, auth("wrong"), auth(asha), auth(join(api, project_id, asha))):
        assert api.post("/v1/recover", json=body, headers=headers).status_code == 401
    assert api.get("/v1/context", headers=auth(asha)).status_code == 200  # still in

    reply = api.post("/v1/recover", json=body, headers=auth(SETUP_KEY))

    assert (reply.status_code, reply.json()["name"]) == (201, "Asha")
    assert api.get("/v1/context", headers=auth(asha)).status_code == 401
    assert api.get("/v1/context", headers=auth(reply.json()["token"])).status_code == 200


def test_recovering_an_unknown_project_is_explained(api):
    body = {"project_id": "nosuchproject", "device": "pc"}
    reply = api.post("/v1/recover", json=body, headers=auth(SETUP_KEY))
    assert reply.status_code == 404 and reply.json()["error"]["code"] == "unknown_project"


def test_members_cannot_revoke_or_redact(api):
    project_id, asha = new_project(api)
    ravi = join(api, project_id, asha)
    entry = progress()
    api.post("/v1/entries", json=entry, headers=auth(asha))

    for path, body in (("revoke", {"name": "Asha"}), ("redact", {"id": entry["id"]})):
        reply = api.post(f"/v1/{path}", json=body, headers=auth(ravi))
        assert error(reply) == (403, "owner_only")


def test_other_projects_look_missing(api):
    _, asha = new_project(api)
    _, mina = new_project(api, "other", "Mina")
    entry = progress()
    api.post("/v1/entries", json=entry, headers=auth(asha))

    assert error(api.get(f"/v1/entries/{entry['id']}", headers=auth(mina)))[0] == 404
    reply = api.post("/v1/redact", json={"id": entry["id"]}, headers=auth(mina))
    assert error(reply)[0] == 404


def test_other_refusals_explain_themselves(api):
    project_id, asha = new_project(api)

    taken = api.post("/v1/invites", json={"name": "asha"}, headers=auth(asha))
    assert error(taken) == (409, "name_taken")
    last = api.post("/v1/revoke", json={"name": "Asha"}, headers=auth(asha))
    assert error(last) == (409, "last_owner_device")
    nobody = api.post("/v1/revoke", json={"name": "Nobody"}, headers=auth(asha))
    assert error(nobody)[0] == 404
    bad = api.post("/v1/join", json={"project_id": project_id, "code": "x", "device": "d"})
    assert error(bad) == (403, "invite_invalid")


def test_errors_have_one_shape(api):
    _, token = new_project(api)
    post = lambda **kw: api.post("/v1/entries", headers=auth(token), **kw)  # noqa: E731

    assert error(post(content=b"{not json")) == (400, "invalid")
    assert error(post(json={})) == (400, "invalid")
    assert error(post(json=progress(body={"done": "x"}))) == (400, "invalid")
    assert error(api.get("/nowhere")) == (404, "not_found")
    assert error(api.delete("/health")) == (405, "method_not_allowed")

    too_long = post(json=progress(done="x" * 1001))
    assert "1,000" in too_long.json()["error"]["message"]
    assert "rewrite" in too_long.json()["error"]["message"]


def test_errors_never_repeat_what_was_sent(api):
    _, token = new_project(api)
    secret = "AK" + "IA" + "ABCDEFGH23456789"
    bad_topic = progress(kind="decision", id=new_id("decision"), topic=secret)
    bad_topic["body"] = {"choice": "a", "why": "b"}
    for body in (bad_topic, progress(created_at=secret), progress(kind=secret)):
        reply = api.post("/v1/entries", json=body, headers=auth(token))
        assert reply.status_code == 400 and secret not in reply.text


def test_large_body_gets_413(api):
    _, token = new_project(api)
    big = b"x" * (64 * 1024 + 1)

    declared = api.post("/v1/entries", content=big, headers=auth(token))
    assert error(declared) == (413, "too_large")

    def pieces():  # sent without saying how long it is
        for _ in range(70):
            yield b"x" * 1024

    undeclared = api.post("/v1/entries", content=pieces(), headers=auth(token))
    assert error(undeclared) == (413, "too_large")


def test_rate_limit_is_per_token(api):
    project_id, asha = new_project(api)
    ravi = join(api, project_id, asha)  # uses one of Asha's 120

    statuses = [api.get("/v1/search?q=a", headers=auth(asha)).status_code for _ in range(119)]
    assert set(statuses) == {200}
    blocked = api.get("/v1/search?q=a", headers=auth(asha))
    assert error(blocked) == (429, "rate_limited")
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60
    assert api.get("/v1/search?q=a", headers=auth(ravi)).status_code == 200


def test_rate_limit_can_be_turned_off(serve):
    api = serve(rate_limit=0)
    _, token = new_project(api)
    statuses = {api.get("/v1/search?q=a", headers=auth(token)).status_code for _ in range(130)}
    assert statuses == {200}


# --- Secrets and retries --------------------------------------------------


def test_api_filters_secrets(api):
    _, token = new_project(api)
    reply = api.post(
        "/v1/entries", json=progress(done="Set password=" + "hunter2"), headers=auth(token)
    )
    assert reply.json()["body"]["done"] == "Set password=[REDACTED:password]"
    assert "hunter2" not in api.get("/v1/export", headers=auth(token)).text


def test_resend_with_a_secret_is_not_a_reused_id(api, monkeypatch):
    _, token = new_project(api)
    entry = progress(done="Set password=" + "hunter2 for zebra-1234")

    first = api.post("/v1/entries", json=entry, headers=auth(token))
    again = api.post("/v1/entries", json=entry, headers=auth(token))
    assert first.status_code == again.status_code == 201

    # The server is upgraded and now recognises another kind of key.
    monkeypatch.setitem(
        secret_filter.KEY_PATTERNS, "zebra", secret_filter.re.compile(r"zebra-\d+")
    )
    later = api.post("/v1/entries", json=entry, headers=auth(token))
    assert later.status_code == 201
    assert api.get("/v1/context", headers=auth(token)).json()["total_entries"] == 1


def test_reused_id_gets_409(api):
    _, token = new_project(api)
    entry = progress()
    api.post("/v1/entries", json=entry, headers=auth(token))
    entry["body"]["done"] = "Something else"
    assert error(api.post("/v1/entries", json=entry, headers=auth(token))) == (409, "id_in_use")


# --- Starting and stopping ------------------------------------------------


def start_process(tmp_path, port):
    env = {k: v for k, v in os.environ.items() if k != "BRAIN_SETUP_KEY"}
    command = [sys.executable, "-c", "from project_brain.cli import main; main()", "serve"]
    process = subprocess.Popen(
        [*command, "--port", str(port), "--db", str(tmp_path / "brain.db")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env | {"PYTHONUNBUFFERED": "1"},
        text=True,
    )
    for _ in range(200):
        try:
            httpx.get(f"http://127.0.0.1:{port}/health")
            return process
        except httpx.TransportError:
            assert process.poll() is None, process.stdout.read()
            time.sleep(0.05)
    process.kill()
    raise AssertionError("the server did not start")


def test_accepted_save_survives_a_kill(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    process = start_process(tmp_path, port)
    try:
        key = (tmp_path / "brain.db.setup-key").read_text(encoding="utf-8").strip()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as api:
            body = {"name": "p", "owner": "Asha", "device": "laptop"}
            token = api.post("/v1/projects", json=body, headers=auth(key)).json()["token"]
            entry = progress()
            assert api.post("/v1/entries", json=entry, headers=auth(token)).status_code == 201
            process.kill()  # no chance to tidy up
    finally:
        process.kill()
        first_output, _ = process.communicate()

    process = start_process(tmp_path, port)
    try:
        url = f"http://127.0.0.1:{port}/v1/entries/{entry['id']}"
        assert httpx.get(url, headers=auth(token)).status_code == 200
    finally:
        process.kill()
        second_output, _ = process.communicate()

    assert key in first_output and key not in second_output  # shown once
    assert token not in first_output + second_output


def test_setup_key_is_private_and_kept(tmp_path):
    db = tmp_path / "brain.db"
    key, is_new = load_setup_key(db, {})
    assert is_new and len(key) >= 32
    assert load_setup_key(db, {}) == (key, False)
    if sys.platform != "win32":
        assert os.stat(tmp_path / "brain.db.setup-key").st_mode & 0o077 == 0


def test_setup_key_from_the_environment(tmp_path):
    db = tmp_path / "brain.db"
    assert load_setup_key(db, {"BRAIN_SETUP_KEY": "a" * 16}) == ("a" * 16, False)
    with pytest.raises(ValueError, match="16"):
        load_setup_key(db, {"BRAIN_SETUP_KEY": "short"})


def test_setup_key_appears_in_hosting_logs(tmp_path):
    """Output to a log isn't a terminal, and must not wait until the server stops."""
    import socket
    import subprocess
    import sys

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    code = "from project_brain.cli import main; main()"
    options = ["serve", "--db", str(tmp_path / "brain.db"), "--port", str(port)]
    server = subprocess.Popen(
        [sys.executable, "-c", code, *options], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        shown = b"".join(server.stdout.readline() for _ in range(4)).decode()
    finally:
        server.kill()
        server.wait()
        server.stdout.close()
    assert (tmp_path / "brain.db.setup-key").read_text(encoding="utf-8").strip() in shown
    assert str(tmp_path / "brain.db") in shown


# --- Changing decisions ---------------------------------------------------


def change(choice, **fields):
    """Exactly what a version 1 laptop sends."""
    body = {"choice": choice, "why": "Simple."}
    return progress(kind="decision", id=new_id("decision"), topic="database", body=body, **fields)


def test_v1_helper_gets_a_readable_refusal(api):
    _, token = new_project(api)
    first = api.post("/v1/entries", json=change("Use SQLite."), headers=auth(token)).json()
    refused = api.post("/v1/entries", json=change("Use MySQL."), headers=auth(token))
    error = refused.json()["error"]
    assert (refused.status_code, error["code"]) == (409, "conflict")
    assert first["id"] in error["message"] and "replaces" in error["message"]
    assert error["current"]["body"]["choice"] == "Use SQLite."

    again = change("Use MySQL.", replaces=first["id"])
    assert api.post("/v1/entries", json=again, headers=auth(token)).status_code == 201


def test_replacing_nothing_is_explained(api):
    _, token = new_project(api)
    reply = api.post("/v1/entries", json=change("X", replaces="d_0000000000"), headers=auth(token))
    assert reply.status_code == 409 and "Leave out replaces" in reply.json()["error"]["message"]


def test_a_save_can_ask_for_newer_decisions(api):
    _, token = new_project(api)
    api.post("/v1/entries", json=change("Use SQLite.", session_id="other"), headers=auth(token))
    asked = api.post("/v1/entries?since=0", json=progress(), headers=auth(token)).json()
    assert [d["topic"] for d in asked["new_decisions"]] == ["database"]
    assert api.post("/v1/entries", json=progress(), headers=auth(token)).json()["new_decisions"] == []
