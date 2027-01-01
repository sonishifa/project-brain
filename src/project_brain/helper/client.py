"""Talks to the brain server, and keeps working when it can't be reached.

A save is never lost: if it can't be sent now, it waits in a queue on this
laptop. A decision waits as a proposal, because someone else may change the same
topic first. Every wait has a time limit, so the brain can't stall an agent.
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

import httpx2 as httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from project_brain.helper.config import ConfigError, ProjectConfig, get_token, is_this_computer
from project_brain.helper.queue import Cache, Queue
from project_brain.models import (
    ID_LETTERS,
    Context,
    Entry,
    Kind,
    NewEntry,
    Report,
    Saved,
    new_id,
    without_secrets,
)

log = logging.getLogger("project_brain")

T = TypeVar("T")
PERMANENT = (400, 409, 413)  # trying again would give the same answer
GRACE = 0.5  # seconds for Git and other work before a save's time limit shrinks
BUSY = "Earlier saves are still being sent."
NOT_JOINED = "This laptop isn't connected to the project yet. Ask for an invite and run brain join."


class Refused(Exception):
    """The request can't be done. The message is written for the agent."""

    def __init__(self, code: str, message: str, status: int = 0, current: Any = None):
        super().__init__(message)
        self.code, self.message, self.status, self.current = code, message, status, current


class Offline(Refused):
    """No proper answer from the server. Trying again later may work."""


class SaveResult(BaseModel):
    status: Literal["saved", "queued", "refused"]
    entry_kind: Kind = "progress"
    entry: Saved | None = None
    code: str | None = None
    message: str | None = None
    current: Entry | NewEntry | None = None  # the decision in the way, or to be replaced
    hidden: list[str] = []  # kinds of secret removed before saving


class ContextResult(BaseModel):
    context: Context | None  # None: can't be reached, and nothing was kept
    cached_at: datetime | None = None  # set if this is the copy kept on this laptop
    queued: list[NewEntry] = []  # saves on this laptop that aren't shared yet
    problem: str | None = None


class BrainClient:
    def __init__(
        self,
        config: ProjectConfig,
        first_timeout: float = 10,  # a sleeping server needs time to wake
        timeout: float = 3,
        interval: float = 15,
        asleep_after: float = 240,  # free hosting sleeps after 5 idle minutes
    ):
        self.config = config
        self.queue = Queue(config.folder)
        self.cache = Cache(config.folder)
        self._first_timeout = first_timeout
        self._timeout = timeout
        self._interval = interval
        self._asleep_after = asleep_after
        self._last_try: float | None = None  # when the last request finished
        self._offline = False
        self._no_reports = False
        self._sending = threading.Lock()
        self._closed = threading.Event()
        # A proxy must not be asked to reach this computer.
        self._http = httpx.Client(
            base_url=config.server, trust_env=not is_this_computer(config.server)
        )

    def close(self) -> None:
        self._closed.set()
        self._http.close()

    # --- For the tools ----------------------------------------------------

    def wake(self) -> None:
        """Start the server waking up, then keep the queue moving."""
        threading.Thread(target=self._background, daemon=True).start()

    def save(
        self, entry: NewEntry, started: float | None = None, since: int | None = None
    ) -> SaveResult:
        """`started` is when the agent asked, so that all the work shares one limit.
        `since` is the newest entry the agent has seen."""
        entry, hidden = without_secrets(entry)
        now = time.monotonic()
        deadline = min(now, (started or now) + GRACE) + self._patience()
        result = self._save(entry, deadline, since)
        result.hidden, result.entry_kind = hidden, entry.kind
        return result

    def context(self, branch: str | None = None) -> ContextResult:
        self.flush(time.monotonic() + self._patience())
        problem = None
        on_branch = {"branch": branch[:300]} if branch else {}
        if self.queue.files() and self._offline:
            problem = self._cannot_reach()  # flush has just tried
        else:
            try:
                context = self._request("GET", "/v1/context", Context, params=on_branch)
                self.cache.write(context)
                return ContextResult(context=context, queued=self.queue.entries())
            except Refused as e:
                if e.status == 401 or e.code == "not_joined":
                    raise
                problem = e.message
        context, cached_at = self.cache.read() or (None, None)
        return ContextResult(
            context=context, cached_at=cached_at, queued=self.queue.entries(), problem=problem
        )

    def search(self, query: str) -> list[Entry]:
        return self._request("GET", "/v1/search", list[Entry], params={"q": query})

    def report(self, checkout_id: str, report: Report) -> bool:
        """Tell the server which files have changed here. Returns False if it wasn't told."""
        if self._no_reports:
            return True
        try:
            content = report.model_dump_json()
            self._request("PUT", f"/v1/checkouts/{checkout_id}", dict, content=content)
        except Refused as e:
            # An older server doesn't have this address.
            self._no_reports = e.status in (404, 405)
            return self._no_reports
        return True

    def entry(self, entry_id: str) -> Entry | None:
        if not re.fullmatch(f"[pd]_[{ID_LETTERS}]+", entry_id):
            return None  # it becomes part of an address, so nothing else is allowed
        try:
            return self._request("GET", f"/v1/entries/{entry_id}", Entry)
        except Refused as e:
            if e.status == 404:
                return None
            raise

    def flush(self, deadline: float | None = None) -> None:
        """Send waiting saves, oldest first. Stop at the first that must wait."""
        wait = -1 if deadline is None else max(deadline - time.monotonic(), 0)
        if self._sending.acquire(timeout=wait):
            try:
                self._flush(deadline)
            finally:
                self._sending.release()

    # --- Saving -----------------------------------------------------------

    def _save(self, entry: NewEntry, deadline: float, since: int | None) -> SaveResult:
        problem: Refused | None = None
        # If the last try failed, don't make the agent wait again. The
        # background check finds out when the server is back.
        if self._offline:
            problem = Offline("offline", self._cannot_reach())
        elif not self._sending.acquire(timeout=max(deadline - time.monotonic(), 0)):
            problem = Offline("busy", BUSY)
        else:
            try:
                problem = self._flush(deadline)
                if problem is None:
                    saved = self._send(entry, deadline, since=since)
                    return SaveResult(status="saved", entry=saved)
            except Refused as e:
                problem = e
            finally:
                self._sending.release()

        if problem.status in PERMANENT:
            return SaveResult(
                status="refused",
                code=problem.code,
                message=problem.message,
                current=problem.current,
            )
        if entry.kind == "decision":
            return self._propose(entry, problem)
        self.queue.add(entry)
        return SaveResult(status="queued", code=problem.code, message=problem.message)

    def _propose(self, entry: NewEntry, problem: Refused) -> SaveResult:
        """Keep a decision until the server can check that nobody else changed the topic."""
        saved = self.cache.read()
        shared = [d for d in (saved[0].decisions if saved else []) if d.topic == entry.topic]
        waiting = [e for e in self.queue.entries() if e.topic == entry.topic]
        known = [*reversed(waiting), *shared]  # newest first
        current = known[0] if known else None
        if entry.replaces is None and current:
            entry = entry.model_copy(update={"replaces": current.id})
        elif entry.replaces in [d.id for d in known[1:]]:
            return SaveResult(
                status="refused",
                code="conflict",
                message=f'"{entry.topic}" has changed since that decision. Nothing was saved. If '
                f"yours should replace the current one, use replaces set to {current.id}.",
                current=current,
            )
        self.queue.add(entry.model_copy(update={"proposed": True}))
        return SaveResult(
            status="queued", code=problem.code, message=problem.message, current=current
        )

    def _flush(self, deadline: float | None = None) -> Refused | None:
        """Returns the reason if some saves must keep waiting."""
        while files := self.queue.files():
            file = files[0]
            try:
                entry = self.queue.read(file)
            except ValidationError:
                self.queue.reject(file, "unreadable", "This queued save is damaged.")
                continue
            if entry is None:
                continue
            try:
                self._send(entry, deadline, file)
                self.queue.done(file)
            except Refused as e:
                if e.status not in PERMANENT:
                    return e
                self.queue.reject(file, e.code, e.message)
        return None

    def _send(
        self, entry: NewEntry, deadline: float | None, file=None, since: int | None = None
    ) -> Saved:
        asked = {} if since is None else {"params": {"since": since}}
        for attempt in (1, 2):
            body = entry.model_copy(update={"sent_at": datetime.now(timezone.utc)})
            try:
                saved = self._request(
                    "POST", "/v1/entries", Saved, deadline, content=body.model_dump_json(), **asked
                )
                if saved.status == "current":
                    self.cache.add_decision(saved)
                return saved
            except Refused as e:
                if e.code != "id_in_use" or attempt == 2:
                    raise
            # By rare chance, someone else's entry has this ID.
            fresh = new_id(entry.kind)
            if file:
                self.queue.change_id(file, entry, fresh)
            entry = entry.model_copy(update={"id": fresh})

    # --- Asking the server ------------------------------------------------

    def _patience(self) -> float:
        """A server that has had nothing to do may need time to wake up."""
        awake = (
            self._last_try is not None and time.monotonic() - self._last_try < self._asleep_after
        )
        return self._timeout if awake else self._first_timeout

    def _cannot_reach(self) -> str:
        if is_this_computer(self.config.server):
            return "Can't reach the brain server on this computer. Start it with: brain serve"
        return f"Can't reach the brain server at {self.config.server} right now."

    def _request(
        self, method: str, path: str, shape: type[T], deadline: float | None = None, **options
    ) -> T:
        try:
            token = get_token(self.config)
        except ConfigError as e:
            raise Refused("bad_settings", str(e)) from None
        if token is None:
            raise Refused("not_joined", NOT_JOINED)
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        patience = full = self._patience()
        if deadline is not None:
            patience = min(patience, deadline - time.monotonic())
        try:
            reply = within(
                patience,
                lambda: self._http.request(
                    method, path, headers=headers, timeout=max(patience, 0.01), **options
                ),
            )
            answer = read_reply(reply, shape)
        except (httpx.HTTPError, TimeoutError, RuntimeError, ValidationError) as e:
            timed_out = isinstance(e, (TimeoutError, httpx.TimeoutException))
            if timed_out and patience < full / 2:
                # Earlier saves used up the time, which says nothing about the server.
                raise Offline("busy", BUSY) from None
            self._offline = True
            raise Offline("offline", self._cannot_reach()) from None
        except Refused as e:
            self._offline = False
            if e.status == 401:
                self.cache.clear()  # this person may no longer see the project
            raise
        finally:
            self._last_try = time.monotonic()
        self._offline = False
        redactions = reply.headers.get("X-Brain-Redactions", "")
        if redactions.isdigit():
            self.cache.clear_if_redacted(int(redactions))
        return answer

    def _background(self) -> None:
        self._try(lambda: self._request("GET", "/health", dict))
        while not self._closed.is_set():
            if self.queue.files():
                self._try(self.flush)
            elif self._offline:
                self._try(lambda: self._request("GET", "/health", dict))
            self._closed.wait(self._interval)

    def _try(self, action: Callable[[], object]) -> None:
        try:
            action()
        except Refused:
            pass  # the tools report this when they are used
        except Exception:
            log.exception("the background check failed")


def read_reply(reply: httpx.Response, shape: type[T]) -> T:
    """Accept only answers a brain server would give. A Wi-Fi login page also
    says "200 OK", and must not count as a successful save."""
    if reply.is_success:
        return TypeAdapter(shape).validate_json(reply.content)
    try:
        error = reply.json()["error"]
        code, message = str(error["code"]), str(error["message"])
    except (ValueError, KeyError, TypeError):
        raise httpx.HTTPError("not a brain server's reply") from None
    raise Refused(code, message, reply.status_code, error.get("current"))


def within(seconds: float, action: Callable[[], T]) -> T:
    """Run something with a limit on the total time. The HTTP library limits
    only each step, so a slow, dripping reply could otherwise last for ever."""
    if seconds <= 0:
        raise TimeoutError
    outcome: list = []

    def run() -> None:
        try:
            outcome.append((action(), None))
        except BaseException as e:
            outcome.append((None, e))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not outcome:
        raise TimeoutError
    value, error = outcome[0]
    if error:
        raise error
    return value
