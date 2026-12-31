"""Secrets must not reach the shared memory, and normal notes must be left alone.

Fake keys are joined from pieces, so this file never contains something that
looks like a real one.
"""

import time

import pytest
from pydantic import ValidationError

from project_brain.secret_filter import filter_secrets

A = "Ab3" * 20
KEYS = {
    "aws-key": "AK" + "IA" + "ABCDEFGH23456789",
    "github-token": "gh" + "p_" + A[:36],
    "github-token ": "github" + "_pat_" + A,
    "openai-key": "sk" + "-proj-" + A,
    "anthropic-key": "sk" + "-ant-api03-" + A,
    "google-key": "AI" + "za" + A[:35],
    "slack-token": "xo" + "xb-" + "1234567890-" + A[:24],
    "stripe-key": "sk" + "_live_" + A[:24],
    "gitlab-token": "gl" + "pat-" + A[:20],
    "npm-token": "np" + "m_" + A[:36],
    "jwt": "ey" + "J" + A[:20] + ".ey" + "J" + A[:20] + "." + A[:30],
    "brain-token": "brain" + "_" + "0a1b2c3d" * 8,
}
KEY_BLOCK = "-----BEGIN RSA PRIVATE " + "KEY-----\nMIIabc\nxyz\n-----END RSA PRIVATE " + "KEY-----"


@pytest.mark.parametrize("name", KEYS)
def test_known_keys_are_replaced(name):
    text, found = filter_secrets(f"Use {KEYS[name]}, then deploy.")
    assert text == f"Use [REDACTED:{name.strip()}], then deploy."
    assert found == [name.strip()]


def test_private_key_block_is_replaced():
    assert filter_secrets(f"key:\n{KEY_BLOCK}\ndone")[0] == "key:\n[REDACTED:private-key]\ndone"
    # Half a key is still a key.
    assert "MIIabc" not in filter_secrets(KEY_BLOCK[:45])[0]


def test_password_in_a_url_is_replaced():
    text, found = filter_secrets("Run postgres://admin:" + "hunter2@db.example.com/fest")
    assert text == "Run postgres://admin:[REDACTED:url-password]@db.example.com/fest"
    assert found == ["url-password"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("password=" + "hunter2", "password=[REDACTED:password]"),
        ("DB_PASSWORD = '" + "hunter two'", "DB_PASSWORD = '[REDACTED:password]'"),
        ('"api_key": "' + 'a1b2c3d4e5"', '"api_key": "[REDACTED:password]"'),
        ("password: " + "hunter2zebra", "password: [REDACTED:password]"),
        ("Authorization: Bearer " + "a1b2c3d4e5f6a7b8", "Authorization: Bearer [REDACTED:password]"),
    ],
)
def test_named_secrets_are_replaced(before, after):
    assert filter_secrets(before) == (after, ["password"])


@pytest.mark.parametrize(
    "text",
    [
        "Fixed in 3f786850e387550fdab836ed7e6dc881de23001b",
        "Session 7f9c24e8-3b1a-4c5d-9e8f-0a1b2c3d4e5f",
        "password reset page",
        "token limit is 2500",
        "password: required field",
        "password=None and token=os.environ['TOKEN']",
        "secret=${DB_SECRET} or <your-secret>",
        "token = get_token()",
        "See https://example.com:8080/a@b",
        "risk-assessment and task_list_for_the_whole_festival_team_members",
        "पासवर्ड पेज बनाया",
        "",
    ],
)
def test_normal_notes_are_unchanged(text):
    assert filter_secrets(text) == (text, [])


def test_several_secrets_are_all_replaced():
    text, found = filter_secrets(f"{KEYS['aws-key']} and password=" + "hunter2")
    assert "hunter2" not in text and sorted(found) == ["aws-key", "password"]


def test_filtering_twice_changes_nothing_more():
    for secret in [*KEYS.values(), KEY_BLOCK, "password=" + "hunter2", "a://b:" + "c123@d"]:
        once, _ = filter_secrets(secret)
        assert filter_secrets(once) == (once, [])


@pytest.mark.parametrize("piece", ["a", "password=", "://a:", "eyJ.", "-----BEGIN ", "sk-", " ", "a_"])
def test_hostile_text_is_fast(piece):
    started = time.perf_counter()
    filter_secrets(piece * (64_000 // len(piece)))
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize("name", ["aws-key", "github-token", "brain-token"])
def test_topic_names_with_secrets_are_refused(name):
    from datetime import datetime, timezone

    from project_brain.models import NewEntry, new_id

    now = datetime.now(timezone.utc)
    with pytest.raises(ValidationError, match="topic looks like it contains a secret"):
        NewEntry(
            id=new_id("decision"), kind="decision", topic=KEYS[name],
            body={"choice": "Use it.", "why": "Because."},
            agent="a", session_id="s", created_at=now, sent_at=now,
        )  # fmt: skip
