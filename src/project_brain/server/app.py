"""The HTTP server: checks who is asking, then hands over to the store."""

import hmac
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi import Path as InAddress
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, model_validator
from starlette.exceptions import HTTPException

from project_brain.models import Caller, Context, Entry, Name, NewEntry, Report, Saved
from project_brain.server.store import Conflict, IdInUse, LastOwnerDevice, NameTaken, Store

MAX_BODY = 64 * 1024
WINDOW = 60  # seconds
SETUP_KEY_VARIABLE = "BRAIN_SETUP_KEY"

log = logging.getLogger("project_brain")


class ApiError(Exception):
    """A refusal the agent can read and act on."""

    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers


# --- What callers send ----------------------------------------------------


class NewProject(BaseModel):
    name: Name
    owner: Name
    device: Name


class Join(BaseModel):
    project_id: str
    code: str
    device: Name


class Recover(BaseModel):
    project_id: str
    device: Name


class Invite(BaseModel):
    """Either the name of a new person, or own_device for another laptop of yours."""

    name: Name | None = None
    own_device: bool = False

    @model_validator(mode="after")
    def exactly_one(self) -> "Invite":
        if (self.name is None) != self.own_device:
            raise ValueError("send either a name or own_device")
        return self


class Revoke(BaseModel):
    name: str
    device: str | None = None


class Redact(BaseModel):
    id: str


# --- Protection -----------------------------------------------------------


class BodyLimit:
    """Refuses large requests, even if they don't say how large they are."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY:
                raise HTTPException(413)
            return message

        await self.app(scope, limited_receive, send)


class RateLimit:
    """Allows each device a number of requests in any 60 seconds."""

    def __init__(self, limit: int):
        self.limit = limit
        self._times: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, device_id: str) -> None:
        if not self.limit:
            return
        now = time.monotonic()
        with self._lock:
            times = self._times[device_id]
            while times and times[0] <= now - WINDOW:
                times.popleft()
            if len(times) >= self.limit:
                wait = int(times[0] + WINDOW - now) + 1
                raise ApiError(
                    429,
                    "rate_limited",
                    f"Too many requests. Try again in {wait} seconds.",
                    {"Retry-After": str(min(wait, WINDOW))},
                )
            times.append(now)


# --- Errors ---------------------------------------------------------------

HTTP_ERRORS = {
    404: ("not_found", "There is nothing at this address."),
    405: ("method_not_allowed", "This address doesn't support that kind of request."),
    413: ("too_large", f"The request is over {MAX_BODY // 1024} KB. Nothing was saved."),
}


def error_reply(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None, **more
) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **more}}, status, headers)


def explain(problem: RequestValidationError) -> str:
    """Say what is wrong without repeating the input, which may hold a secret."""
    lines = []
    for error in problem.errors():
        where = ".".join(str(part) for part in error["loc"][1:] if isinstance(part, str))
        reason = error["msg"].removeprefix("Value error, ")
        line = f"{where}: {reason}" if where and error["type"] != "json_invalid" else reason
        if line not in lines:
            lines.append(line)
    return "; ".join(lines[:5])


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    def refused(_: Request, e: ApiError):
        return error_reply(e.status, e.code, e.message, e.headers)

    @app.exception_handler(HTTPException)
    def http_error(_: Request, e: HTTPException):
        code, message = HTTP_ERRORS.get(e.status_code, ("invalid", "The request isn't valid."))
        return error_reply(e.status_code, code, message, e.headers)

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, e: RequestValidationError):
        return error_reply(400, "invalid", explain(e))

    @app.exception_handler(IdInUse)
    def id_in_use(_: Request, e: IdInUse):
        return error_reply(409, "id_in_use", "A different entry has this ID. Use a new one.")

    @app.exception_handler(Conflict)
    def conflict(_: Request, e: Conflict):
        if e.current is None:
            message = (
                f'There is no decision on "{e.topic}" to replace. Nothing was saved. '
                "Leave out replaces, or check the topic with get_context."
            )
            return error_reply(409, "conflict", message)
        message = (
            f'"{e.topic}" already has a decision that yours isn\'t based on. Nothing was saved. '
            "Read the current one. If yours should still replace it, record it again with "
            f"replaces set to {e.current.id}. If you aren't sure, ask the user."
        )
        current = e.current.model_dump(mode="json")
        return error_reply(409, "conflict", message, current=current)

    @app.exception_handler(NameTaken)
    def name_taken(_: Request, e: NameTaken):
        return error_reply(
            409, "name_taken", "Someone with that name is already here. Choose another name."
        )

    @app.exception_handler(LastOwnerDevice)
    def last_owner_device(_: Request, e: LastOwnerDevice):
        return error_reply(
            409,
            "last_owner_device",
            "This is the owner's last device. Connect another one first, "
            "or nobody could manage the project.",
        )

    @app.exception_handler(sqlite3.OperationalError)
    def database_problem(_: Request, e: sqlite3.OperationalError):
        log.error("database problem: %s", e)
        return error_reply(503, "unavailable", "The brain can't save right now. Try again soon.")

    @app.exception_handler(Exception)
    def unexpected(_: Request, e: Exception):
        return error_reply(500, "server_error", "Something went wrong in the brain server.")


# --- The app --------------------------------------------------------------


def create_app(db_path: Path, setup_key: str, rate_limit: int = 120) -> FastAPI:
    store = Store(db_path)
    limiter = RateLimit(rate_limit)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        store.close()

    app = FastAPI(title="Project Brain", version=version("project-brain"), lifespan=lifespan)
    app.add_middleware(BodyLimit)
    add_error_handlers(app)

    Token = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]

    def show_redactions(response: Response, project_id: str) -> None:
        """Helpers clear their cached copy when this number changes."""
        response.headers["X-Brain-Redactions"] = str(store.redactions(project_id))

    def get_caller(token: Token, response: Response) -> Caller:
        caller = store.caller(token.credentials) if token else None
        if caller is None:
            raise ApiError(
                401,
                "unauthorized",
                "This token is missing, wrong or revoked. Ask for an invite and run brain join.",
            )
        limiter.check(caller.device_id)
        show_redactions(response, caller.project_id)
        return caller

    Member = Annotated[Caller, Depends(get_caller)]

    def get_owner(caller: Member) -> Caller:
        if caller.role != "owner":
            raise ApiError(403, "owner_only", "Only the project's owner can do this.")
        return caller

    Owner = Annotated[Caller, Depends(get_owner)]

    def check_setup_key(token: Token) -> None:
        given = token.credentials if token else ""
        if not hmac.compare_digest(given.encode(), setup_key.encode()):
            raise ApiError(401, "unauthorized", "The server's setup key is missing or wrong.")

    # These are plain functions, so FastAPI runs them in threads and a slow
    # disk doesn't hold up everyone else.

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "version": app.version}

    @app.post("/v1/projects", status_code=201, dependencies=[Depends(check_setup_key)])
    def create_project(body: NewProject) -> dict:
        project_id, token = store.create_project(body.name, body.owner, body.device)
        return {"project_id": project_id, "token": token}

    @app.post("/v1/join", status_code=201)
    def join(body: Join) -> dict:
        token = store.redeem_invite(body.project_id, body.code, body.device)
        if token is None:
            raise ApiError(
                403, "invite_invalid", "This invite is wrong, already used or over 7 days old."
            )
        return {"token": token, "name": store.caller(token).name}

    @app.post("/v1/recover", status_code=201, dependencies=[Depends(check_setup_key)])
    def recover(body: Recover) -> dict:
        token = store.recover_owner(body.project_id, body.device)
        if token is None:
            raise ApiError(404, "unknown_project", "This server doesn't have that project.")
        return {"token": token, "name": store.caller(token).name}

    @app.post("/v1/invites", status_code=201)
    def invite(body: Invite, caller: Member) -> dict:
        if body.own_device:
            return {"code": store.create_device_invite(caller)}
        return {"code": store.create_invite(caller, body.name)}

    @app.get("/v1/context")
    def context(
        caller: Member, branch: Annotated[str | None, Query(max_length=300)] = None
    ) -> Context:
        return store.context(caller.project_id, branch)

    @app.put("/v1/checkouts/{checkout_id}")
    def report(
        checkout_id: Annotated[str, InAddress(pattern="^[0-9a-f]{16}$")], body: Report, caller: Member
    ) -> dict:
        store.report(caller, checkout_id, body)
        return {"ok": True}

    @app.post("/v1/entries", status_code=201)
    def save(
        entry: NewEntry,
        caller: Member,
        since: Annotated[int | None, Query(description="Also return newer decisions")] = None,
    ) -> Saved:
        saved = store.add_entry(caller, entry)
        project_id, similar, newer = caller.project_id, [], []
        if saved.version == 1:
            similar = store.similar_topics(project_id, saved.topic)
        if since is not None:
            newer = store.decisions_since(project_id, since, not_from=entry.session_id)
        return Saved(**saved.model_dump(), similar_topics=similar, new_decisions=newer)

    @app.get("/v1/entries/{entry_id}")
    def one_entry(entry_id: str, caller: Member) -> Entry:
        entry = store.entry(caller.project_id, entry_id)
        if entry is None:
            raise ApiError(404, "not_found", "There is no entry with that ID in this project.")
        return entry

    @app.get("/v1/search")
    def search(
        caller: Member,
        q: Annotated[str, Query(max_length=500)],
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
    ) -> list[Entry]:
        return store.search(caller.project_id, q, limit)

    @app.get("/v1/export")
    def export(caller: Member) -> list[Entry]:
        return store.all_entries(caller.project_id)

    @app.post("/v1/revoke")
    def revoke(body: Revoke, caller: Owner) -> dict:
        if not store.revoke(caller.project_id, body.name, body.device):
            raise ApiError(404, "not_found", "No active person or device has that name.")
        return {"ok": True}

    @app.post("/v1/redact")
    def redact(body: Redact, caller: Owner, response: Response) -> dict:
        if not store.redact(caller.project_id, body.id):
            raise ApiError(404, "not_found", "There is no entry with that ID in this project.")
        show_redactions(response, caller.project_id)
        return {"ok": True}

    return app


# --- Starting it ----------------------------------------------------------


def load_setup_key(db_path: Path, environ: Mapping[str, str]) -> tuple[str, bool]:
    """Returns the key that allows creating projects, and whether it is new."""
    if key := environ.get(SETUP_KEY_VARIABLE):
        if len(key) < 16:
            raise ValueError(f"{SETUP_KEY_VARIABLE} must have at least 16 characters")
        return key, False
    path = db_path.with_name(db_path.name + ".setup-key")
    try:
        # Only this user may read it, from the moment it exists.
        file = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return path.read_text("utf-8").strip(), False
    key = secrets.token_hex(24)
    with os.fdopen(file, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    return key, True


def serve(db_path: Path, host: str, port: int, rate_limit: int) -> None:
    from project_brain.server.backup import back_up_daily, running

    db_path = db_path.expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with running(db_path):
        stop = threading.Event()
        start_server(db_path, host, port, rate_limit, lambda: back_up_daily(db_path, stop))
        stop.set()


def start_server(
    db_path: Path, host: str, port: int, rate_limit: int, daily: Callable[[], None]
) -> None:
    import uvicorn

    # Hosting services show output only once it is flushed.
    say = partial(print, flush=True)
    setup_key, is_new = load_setup_key(db_path, os.environ)
    app = create_app(db_path, setup_key, rate_limit)
    say(f"Project Brain: http://{host}:{port}")
    say(f"Database: {db_path}")
    say(f"Daily backups: {db_path.parent / 'backups'}")
    if is_new:
        say(f"Setup key, needed to create or recover projects and shown only once: {setup_key}")
    if host not in ("127.0.0.1", "localhost", "::1"):
        say("Other computers can reach this server. Put HTTPS in front of it.")
    threading.Thread(target=daily, daemon=True).start()
    # No access log: search addresses contain what people searched for.
    uvicorn.run(app, host=host, port=port, access_log=False, log_level="warning")
