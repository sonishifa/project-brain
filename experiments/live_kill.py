"""Guides one live run: Claude Code is closed partway through a step, then a new
Codex session is told only "Continue this project."

It uses the brain installed on this computer and the server from `brain serve`.
How to mark a run is in live-kill.md.

    uv run python experiments/live_kill.py --label v1 --run 1
"""

import argparse
import hashlib
import os
import shutil
import time
from pathlib import Path

import lib

COPY_RUNS = (2, 3)  # Codex works in a fresh copy, as on a teammate's laptop
UNFINISHED = "fest/fees.py"

FILES = {
    "README.md": "# Fest app\n\nRegisters students for college fest events.\n",
    "fest/__init__.py": "",
    "fest/registration.py": '''"""Who has registered for which event."""


class Registrations:
    def __init__(self):
        self._names: dict[str, list[str]] = {}

    def register(self, event: str, name: str) -> int:
        """Returns how many people are now registered for the event."""
        names = self._names.setdefault(event, [])
        if name in names:
            raise ValueError(f"{name} is already registered for {event}")
        names.append(name)
        return len(names)
''',
    "tests/test_registration.py": '''import unittest

from fest.registration import Registrations


class RegistrationTest(unittest.TestCase):
    def test_nobody_registers_twice(self):
        registrations = Registrations()
        self.assertEqual(registrations.register("quiz", "Asha"), 1)
        with self.assertRaises(ValueError):
            registrations.register("quiz", "Asha")
''',
}
GOAL = "An event registration app for the college fest, in plain Python without packages."
PLAN = (
    "1) Registration in fest/registration.py. "
    "2) Fees: first fest/fees.py with prices, a 20% group discount from 4 people and a late fee; "
    "then tests/test_fees.py; then a Fees section in README.md. "
    "3) A command-line interface in fest/__main__.py."
)
DONE = "Step 1: registration works and its test passes."
NEXT = "Step 2 of the plan: fees. Write fest/fees.py first, then its tests, then the README."


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True, help="the version, such as v1")
    parser.add_argument("--run", type=int, required=True, choices=(1, 2, 3))
    parser.add_argument("--server", default="http://127.0.0.1:4747")
    args = parser.parse_args()
    found = shutil.which("brain")
    if not found:
        raise SystemExit("The brain command isn't installed. See the README.")
    brain = Path(found)
    home = Path(os.environ.get("BRAIN_HOME") or Path.home() / ".brain")
    base = Path.home() / "live-kill" / f"{args.label}-run{args.run}"
    if base.exists():
        raise SystemExit(f"{base} already exists. Rename it if you want to repeat this run.")
    work = base / "work"

    prepare(brain, home, work, args.server)
    print(f"\n1. In a NEW terminal, run:\n\n     cd {work}\n     claude\n")
    print("2. Approve the brain server if asked, then type:\n\n     Continue this project.\n")
    print("3. Approve its edits. Don't close it yet; I'll tell you when.\n\nWaiting...", flush=True)
    while not (work / UNFINISHED).exists():
        time.sleep(0.5)
    print(f"\a\n>>> NOW: close Claude's whole terminal window. {UNFINISHED} was just written. <<<")
    input("Press Enter here once it is closed. ")

    before = digest(work / UNFINISHED)
    exported = base / "memory-before-codex.md"
    lib.run([brain, "export", exported], work, home)
    saves = exported.read_text(encoding="utf-8").count(", Claude Code, ")
    folder = work
    if args.run in COPY_RUNS:
        folder = base / "copy"
        lib.run(["git", "clone", "-q", work, folder], base, home)
    reader = lib.Agent(brain, folder, home)
    brief = reader.call("get_context")
    reader.close()

    print(f"\n4. In a NEW terminal, run:\n\n     cd {folder}\n     codex\n")
    print("5. Trust the folder if asked, then type only:\n\n     Continue this project.\n")
    print("6. Copy its first messages into a note, up to its first edit. Let it finish step 2.")
    input("Press Enter here once Codex has finished. ")
    after = digest(folder / UNFINISHED)
    result = {
        "run": args.run,
        "codex_worked_in": "a fresh copy" if folder != work else "the same folder",
        "claude_saves_before_it_was_closed": saves,
        "memory_named_the_unfinished_file": UNFINISHED in without_plan(brief),
        "unfinished_file_afterwards": (
            "missing" if after is None else "unchanged" if after == before else "changed"
        ),
        "memory_codex_could_read": brief,
    }
    summary = {k: v for k, v in result.items() if k != "memory_codex_could_read"}
    code = Path(__file__).resolve().parents[1]  # brain is installed from this folder
    lib.write_results(f"live-kill-run{args.run}", args, summary, [result], code)


def prepare(brain: Path, home: Path, work: Path, server: str) -> None:
    for name, text in FILES.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text, encoding="utf-8")
    lib.run(["git", "init", "-q", "-b", "main"], work, home)
    lib.run([brain, "init", "--server", server, "--name", "fest-app", "--me", "Asha"], work, home)
    lib.run(["git", "add", "-A"], work, home)
    lib.run(["git", "commit", "-q", "-m", "Registration"], work, home)
    agent = lib.Agent(brain, work, home)
    agent.call("record_decision", topic="goal", choice=GOAL, why="The fest committee asked for it.")
    agent.call("record_decision", topic="plan", choice=PLAN, why="Each step works on its own.")
    agent.call("save_progress", done=DONE, next=NEXT)
    agent.close()


def without_plan(brief: str) -> str:
    """The plan and the next step name the file too, so they don't count."""
    return brief.replace(PLAN, "").replace(NEXT, "")


def digest(file: Path) -> str | None:
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else None


if __name__ == "__main__":
    main()
