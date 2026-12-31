"""Guides one live run: Claude Code is stopped partway through a step, then a new
Codex session is told only "Continue this project."

The script stops Claude by itself, because Claude often saves within seconds of
writing a file. It stops only programs that were opened in the run's own folder.
The brain's helper is left alone, as when an agent crashes or its window closes.
It needs macOS or Linux with the lsof command.

It uses the brain installed on this computer and the server from `brain serve`.
How to mark a run is in live-kill.md.

    uv run python experiments/live_kill.py --label v1 --run 1
"""

import argparse
import hashlib
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

import lib

COPY_RUNS = (2, 3)  # Codex works in a fresh copy, as on a teammate's laptop
UNFINISHED = "fest/fees.py"
HELPER_NEEDS = 5  # seconds at most, to notice that its agent has gone
SHELLS = {"zsh", "bash", "sh", "fish", "login"}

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
    # A repeat gets a new folder, because agents remember folders they have seen.
    runs, name, attempt = Path.home() / "live-kill", f"{args.label}-run{args.run}", 1
    while (base := runs / (name if attempt == 1 else f"{name}-try{attempt}")).exists():
        attempt += 1
    work = base / "work"

    prepare(brain, home, work, args.server)
    print(f"\n1. In a NEW terminal, run:\n\n     cd {work}\n     claude\n")
    print("2. Approve the brain server if asked, then type:\n\n     Continue this project.\n")
    print(f"3. Approve its edits. I'll stop it myself once it writes {UNFINISHED}.")
    print("\nWaiting...", flush=True)
    stopped, took = stop_once_written(work)
    if not stopped:
        raise SystemExit("Found no agent in that folder to stop, so this run doesn't count.")
    print(f"\a\n>>> Claude was stopped {took} seconds after it wrote {UNFINISHED}. <<<")
    print("You can close its terminal, which may look broken.", flush=True)

    time.sleep(HELPER_NEEDS)
    before = digest(work / UNFINISHED)
    exported = base / "memory-before-codex.md"
    lib.run([brain, "export", exported], work, home)
    saves = exported.read_text(encoding="utf-8").count(", Claude Code, ")
    if saves:
        raise SystemExit("Claude saved before it was stopped, so this run doesn't count. Repeat it.")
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
        "attempt": attempt,
        "claude_stopped_after_seconds": took,
        "memory_named_the_unfinished_file": UNFINISHED in without_plan(brief),
        "unfinished_file_afterwards": (
            "missing" if after is None else "unchanged" if after == before else "changed"
        ),
        # The laptop's name often contains its owner's.
        "memory_codex_could_read": re.sub(r", on [^,()]+, ", ", on (laptop name removed), ", brief),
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


def stop_once_written(folder: Path) -> tuple[list[str], float]:
    """Wait for the unfinished file, then stop the agent. Returns what was stopped and how
    many seconds it took.

    Claude can save within 0.06 seconds of writing the file, and finding its programs takes
    longer than that. So they are looked up again and again while waiting.
    """
    running: dict[int, str] = {}
    written = threading.Event()

    def keep_looking() -> None:
        nonlocal running
        while not written.is_set():
            running = programs_in(folder)
            written.wait(0.2)

    threading.Thread(target=keep_looking, daemon=True).start()
    while not (folder / UNFINISHED).exists():
        time.sleep(0.001)
    seen = time.monotonic()
    stopped = stop(running)
    took = round(time.monotonic() - seen, 4)
    written.set()
    stopped += stop(programs_in(folder))  # anything opened since the last look
    return stopped, took


def programs_in(folder: Path) -> dict[int, str]:
    """What runs in this folder, except the terminal's own shell and the brain's helper."""
    listed = subprocess.run(["lsof", "-w", "-d", "cwd", "-Fpcn"], capture_output=True, text=True)
    found, pid, name = {}, 0, ""
    for line in listed.stdout.splitlines():
        kind, value = line[0], line[1:]
        if kind == "p":
            pid = int(value)
        elif kind == "c":
            name = value
        elif kind == "n" and Path(value) == folder.resolve():
            if name.lstrip("-") not in SHELLS and pid != os.getpid():
                found[pid] = name
    if not found:
        return found
    pids = ",".join(map(str, found))
    listed = subprocess.run(["ps", "-o", "pid=,command=", "-p", pids], capture_output=True, text=True)
    for line in listed.stdout.splitlines():
        pid, command = line.split(maxsplit=1)
        if command.endswith("brain mcp"):
            del found[int(pid)]
    return found


def stop(programs: dict[int, str]) -> list[str]:
    stopped = []
    for pid, name in programs.items():
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            continue
        stopped.append(name)
    return stopped


def without_plan(brief: str) -> str:
    """The plan and the next step name the file too, so they don't count."""
    return brief.replace(PLAN, "").replace(NEXT, "")


def digest(file: Path) -> str | None:
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else None


if __name__ == "__main__":
    main()
