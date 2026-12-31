"""Finds the project and keeps its token outside the project folder."""

import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, TypeVar
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ValidationError

from project_brain.models import ID_LENGTH, ID_LETTERS, explain

T = TypeVar("T")

PROJECT_FILE = Path(".brain") / "project.json"
THIS_COMPUTER = ("localhost", "127.0.0.1", "::1")


class ConfigError(Exception):
    """The project's settings can't be used. The message says why."""


def is_this_computer(server: str) -> bool:
    return urlsplit(server).hostname in THIS_COMPUTER


def check_server(server: str) -> str:
    parts = urlsplit(server)
    safe = parts.scheme == "https" and parts.hostname
    if not safe and not (parts.scheme == "http" and is_this_computer(server)):
        raise ValueError(
            "the server address must start with https://, or the token could be read on the way "
            "(http:// is allowed only for this computer)"
        )
    return server.rstrip("/")


def check_project_id(project_id: str) -> str:
    # It becomes part of a file name, so nothing else is allowed.
    if not re.fullmatch(f"[{ID_LETTERS}]{{{ID_LENGTH}}}", project_id):
        raise ValueError("the project ID isn't valid")
    return project_id


class ProjectConfig(BaseModel):
    """The settings kept in the project folder. They contain no secrets."""

    version: int = 1
    server: Annotated[str, AfterValidator(check_server)]
    project_id: Annotated[str, AfterValidator(check_project_id)]
    name: str

    @property
    def key(self) -> str:
        """Names this project on this server. Tokens and queued saves are filed
        under it, so changing the address in a project can't redirect them."""
        return f"{self.server}#{self.project_id}"

    @property
    def folder(self) -> Path:
        digest = hashlib.sha256(self.key.encode()).hexdigest()[:16]
        return brain_home() / "projects" / f"{self.project_id}-{digest}"


def brain_home() -> Path:
    return Path(os.environ.get("BRAIN_HOME") or Path.home() / ".brain")


def default_database() -> Path:
    """The server's database, wherever `brain serve` is run from."""
    return brain_home() / "server" / "brain.db"


def start_folder(environ: Mapping[str, str], cwd: Path) -> Path:
    """Where the agent was opened."""
    return Path(environ.get("CLAUDE_PROJECT_DIR") or cwd)


def find_project(start: Path) -> tuple[Path, ProjectConfig] | None:
    """Look in this folder, then in each folder above it."""
    start = start.resolve()
    for folder in (start, *start.parents):
        file = folder / PROJECT_FILE
        if file.is_file():
            try:
                return folder, ProjectConfig.model_validate_json(file.read_bytes())
            except ValidationError as e:
                raise ConfigError(f"{file} can't be used: {explain(e)}") from None
    return None


def when_free(action: Callable[[], T]) -> T:
    """Windows refuses to touch a file while another helper has it open, so wait briefly."""
    for _ in range(50):
        try:
            return action()
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(0.02)
    return action()


def write_private(path: Path, text: str) -> None:
    """Replace a file in one step, readable only by this user."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # mkstemp creates files that only this user can read.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
        when_free(lambda: os.replace(temporary, path))
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def read_tokens() -> dict[str, str]:
    file = brain_home() / "credentials.json"
    try:
        tokens = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        tokens = None
    if not isinstance(tokens, dict):
        raise ConfigError(f"{file} is damaged. Fix it, or delete it and join again.")
    return tokens


def get_token(config: ProjectConfig) -> str | None:
    return read_tokens().get(config.key)


def save_token(config: ProjectConfig, token: str) -> None:
    tokens = read_tokens() | {config.key: token}
    write_private(brain_home() / "credentials.json", json.dumps(tokens, indent=2))
