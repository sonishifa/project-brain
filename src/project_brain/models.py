"""The data that agents, helpers and the server pass around, and its limits."""

import re
import secrets
from datetime import timezone
from typing import Annotated, Literal, TypeVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    ValidationError,
    model_validator,
)

from project_brain.secret_filter import filter_secrets

Kind = Literal["progress", "decision"]
Status = Literal["current", "replaced", "clash", "settled"]

HEADLINES = ("goal", "plan")  # topics every agent sees in full

ID_LETTERS = "0123456789abcdefghjkmnpqrstvwxyz"  # no i, l, o or u, which are easy to misread
ID_LENGTH = 10
PREFIX = {"progress": "p", "decision": "d"}

TEXT_LIMIT = 1000
CHOICE_LIMIT = 500
PLAN_LIMIT = 1500
TOPIC_LIMIT = 60
NAME_LIMIT = 40
FILE_NAME_LIMIT = 300
FILES_SENT = 50  # names per copy of the project

DELETED = "deleted"
NOT_CHECKED = "not checked"

UtcTime = Annotated[AwareDatetime, AfterValidator(lambda t: t.astimezone(timezone.utc))]


def random_letters() -> str:
    return "".join(secrets.choice(ID_LETTERS) for _ in range(ID_LENGTH))


def new_id(kind: Kind) -> str:
    return f"{PREFIX[kind]}_{random_letters()}"


def normalise_topic(topic: str) -> str:
    """Make "Data-Base" and "data base" the same topic."""
    return re.sub(r"[\s_-]+", "_", topic.strip().lower()).strip("_")


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name or len(name) > NAME_LIMIT:
        raise ValueError(f"must have 1 to {NAME_LIMIT} characters")
    return name


Name = Annotated[str, AfterValidator(clean_name)]


class ProgressBody(BaseModel):
    done: str
    next: str
    tried: str | None = None


class DecisionBody(BaseModel):
    choice: str
    why: str
    rejected: str | None = None


class EntryFields(BaseModel):
    """What every entry has. Limits are checked only on new entries, so a
    later change to a limit can never make old entries unreadable."""

    id: str
    kind: Kind
    topic: str | None = None
    body: ProgressBody | DecisionBody
    agent: str
    session_id: str
    branch: str | None = None
    commit: str | None = None
    replaces: str | None = None  # the decision this one changes
    proposed: bool = False  # made offline, so it may clash with someone else's
    created_at: UtcTime


class NewEntry(EntryFields):
    """An entry as a laptop sends it. Both times come from that laptop's clock."""

    agent: str = Field(min_length=1, max_length=100)
    session_id: str = Field(min_length=1, max_length=100)
    branch: str | None = Field(None, max_length=300)
    commit: str | None = Field(None, max_length=64)
    replaces: str | None = Field(None, max_length=64)
    sent_at: UtcTime

    @model_validator(mode="after")
    def check(self) -> "NewEntry":
        if not re.fullmatch(f"{PREFIX[self.kind]}_[{ID_LETTERS}]{{{ID_LENGTH}}}", self.id):
            raise ValueError(f"id must be {PREFIX[self.kind]}_ and {ID_LENGTH} letters or digits")

        if self.kind == "progress":
            if not isinstance(self.body, ProgressBody) or self.topic is not None:
                raise ValueError("progress needs done and next, and has no topic")
            required, limits = ("done", "next"), {}
        else:
            if not isinstance(self.body, DecisionBody):
                raise ValueError("a decision needs choice and why")
            # Check before normalising, which would disguise a key.
            if filter_secrets(self.topic or "")[1]:
                raise ValueError("topic looks like it contains a secret. Nothing was saved.")
            self.topic = normalise_topic(self.topic or "")
            check_text("topic", self.topic, TOPIC_LIMIT, required=True)
            is_plan = self.topic == "plan"
            required = ("choice", "why")
            limits = {"choice": PLAN_LIMIT if is_plan else CHOICE_LIMIT}

        for name, text in self.body:
            check_text(name, text, limits.get(name, TEXT_LIMIT), required=name in required)
        return self


def check_text(name: str, text: str | None, limit: int, *, required: bool) -> None:
    if required and not (text or "").strip():
        raise ValueError(f"{name} can't be blank")
    if text and len(text) > limit:
        raise ValueError(
            f"{name} is {len(text):,} characters and the limit is {limit:,}. "
            "Nothing was saved. Please rewrite it shorter, keeping any exceptions."
        )


def explain(error: ValidationError) -> str:
    """What is wrong, in plain words and without repeating the text."""
    return "; ".join(e["msg"].removeprefix("Value error, ") for e in error.errors())


class Entry(EntryFields):
    """An entry as the brain stores it."""

    created_at: UtcTime  # corrected for a wrong laptop clock
    laptop_created_at: UtcTime  # as the laptop sent it, used to recognise a retry
    received_at: UtcTime
    seq: int
    author: str
    device: str
    redacted: bool
    version: int | None = None  # counts the decisions on this topic; a clash has none
    status: Status | None = None  # only decisions have one


class Saved(Entry):
    """The reply to a save: the stored entry, and what the agent should know."""

    similar_topics: list[str] = []  # only when the topic is new
    new_decisions: list[Entry] = []  # by other sessions, since this one last looked


FileName = Annotated[str, Field(min_length=1, max_length=FILE_NAME_LIMIT)]


class Report(BaseModel):
    """What a laptop says about its copy of the project. File contents are never sent."""

    session_id: str = Field(min_length=1, max_length=100)
    agent: str = Field(min_length=1, max_length=100)
    branch: str | None = Field(None, max_length=300)
    commit: str | None = Field(None, max_length=64)
    # Uncommitted files: the start of a Git hash, "deleted" or "not checked".
    files: dict[FileName, Annotated[str, Field(max_length=16)]] = Field({}, max_length=FILES_SENT)
    more_files: int = Field(0, ge=0)
    unexplained: list[FileName] = Field([], max_length=FILES_SENT)  # changed since the last note
    idle_seconds: float = Field(ge=0, le=10**9)  # since the last tool call or file change
    ended: bool = False


class Checkout(Report):
    """One copy of the project, as the brain last heard about it."""

    checkout_id: str
    author: str
    device: str


class Pointer(BaseModel):
    """A decision named without its text."""

    topic: str
    id: str


class Context(BaseModel):
    """What a fresh agent needs. Every list is newest first."""

    project_id: str
    project_name: str
    decisions: list[Entry]  # the goal, the plan and the newest others, without clashes
    related: list[Entry] = []  # of any age, closest to the next step first
    more_decisions: list[Pointer] = []  # older ones, up to a limit
    decision_count: int | None = None  # all that are in effect; older servers don't say
    progress: list[Entry]  # the latest of each recent session
    clashes: list[Entry] = []  # until a new decision settles them
    checkouts: list[Checkout] = []  # copies that were active in the last week
    total_entries: int
    redactions: int
    last_seq: int | None = None  # the newest entry this includes


class Caller(BaseModel):
    """The person and device behind a token."""

    project_id: str
    member_id: str
    name: str
    role: Literal["owner", "member"]
    device_id: str


AnyEntry = TypeVar("AnyEntry", NewEntry, Entry)


def without_secrets(entry: AnyEntry) -> tuple[AnyEntry, list[str]]:
    """Returns the entry with secrets hidden, and the kinds that were found."""
    text, found = {}, []
    for name, value in entry.body:
        if value is not None:
            text[name], kinds = filter_secrets(value)
            found += kinds
    return entry.model_copy(update={"body": entry.body.model_copy(update=text)}), found
