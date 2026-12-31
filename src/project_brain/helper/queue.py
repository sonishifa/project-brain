"""What this laptop keeps for a project: saves not sent yet, and the last
context it read."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from project_brain.helper.config import when_free, write_private
from project_brain.models import Context, Entry, NewEntry


class Queue:
    """One file per save. The names sort by time, so the oldest is sent first."""

    def __init__(self, project_folder: Path):
        self.folder = project_folder / "queue"
        self.rejected = project_folder / "rejected"

    def add(self, entry: NewEntry) -> None:
        # Several saves in a row can get the same time, because the clock on Windows moves
        # in steps of about 16 milliseconds. The finer counter keeps those in order.
        order = f"{time.perf_counter_ns():020d}"
        name = f"{entry.created_at:%Y%m%dT%H%M%S%f}-{order}-{entry.id}.json"
        write_private(self.folder / name, entry.model_dump_json())

    def files(self) -> list[Path]:
        return sorted(self.folder.glob("[!.]*.json"))

    def read(self, file: Path) -> NewEntry | None:
        """None if another helper has just sent it."""
        try:
            return NewEntry.model_validate_json(when_free(file.read_bytes))
        except FileNotFoundError:
            return None

    def entries(self) -> list[NewEntry]:
        """Oldest first, leaving out files that can't be read."""
        found = []
        for file in self.files():
            try:
                entry = self.read(file)
            except ValidationError:
                continue
            if entry:
                found.append(entry)
        return found

    def done(self, file: Path) -> None:
        when_free(lambda: file.unlink(missing_ok=True))

    def reject(self, file: Path, code: str, message: str) -> None:
        """Set aside a save the server will never accept. It is not deleted."""
        try:
            kept = file.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return
        report = {"code": code, "message": message, "save": kept}
        write_private(self.rejected / file.name, json.dumps(report, indent=2, ensure_ascii=False))
        self.done(file)

    def change_id(self, file: Path, entry: NewEntry, new_id: str) -> None:
        """Rename a queued save, and update decisions that point to it."""
        for other_file in self.files():
            try:
                other = self.read(other_file)
            except ValidationError:
                continue
            if other and other.replaces == entry.id:
                changed = other.model_copy(update={"replaces": new_id})
                write_private(other_file, changed.model_dump_json())
        renamed = entry.model_copy(update={"id": new_id})
        place = file.name.removesuffix(f"{entry.id}.json")  # keeps its turn in the queue
        write_private(self.folder / f"{place}{new_id}.json", renamed.model_dump_json())
        self.done(file)


class Cache:
    """The last context read, for when the server can't be reached."""

    def __init__(self, project_folder: Path):
        self.file = project_folder / "context.json"

    def write(self, context: Context, at: datetime | None = None) -> None:
        when = (at or datetime.now(timezone.utc)).isoformat()
        write_private(
            self.file, json.dumps({"at": when, "context": context.model_dump(mode="json")})
        )

    def add_decision(self, decision: Entry) -> None:
        """Keep up with a decision made since, so an offline change builds on it."""
        saved = self.read()
        if saved is None or any(d.id == decision.id for d in saved[0].decisions):
            return
        older = [
            d.model_copy(update={"status": "replaced"}) if d.topic == decision.topic else d
            for d in saved[0].decisions
        ]
        self.write(saved[0].model_copy(update={"decisions": [decision, *older]}), saved[1])

    def read(self) -> tuple[Context, datetime] | None:
        try:
            saved = json.loads(self.file.read_bytes())
            return Context.model_validate(saved["context"]), datetime.fromisoformat(saved["at"])
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def clear(self) -> None:
        self.file.unlink(missing_ok=True)

    def clear_if_redacted(self, redactions: int) -> None:
        """Something was redacted since this copy was made, so it may hold a secret."""
        saved = self.read()
        if saved and saved[0].redactions != redactions:
            self.clear()
