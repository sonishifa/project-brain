"""What does the next agent learn when an agent is stopped before it saves?

Each run changes a file every 5 seconds and saves after every sixth change.
Its helper is then killed at a random moment. A new agent reads the memory in
the same folder, and another in a separate copy that has none of the changes.

The saved notes don't name any files. So if a file is named afterwards, the
brain noticed the change by itself.
"""

import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import lib

RUNS = 30
EVERY = 5  # seconds between changes
SAVE_AFTER = 6  # changes, so some unsaved ones get older than 15 seconds
KILL_BETWEEN = (20, 55)
OLD = 15  # seconds: a version may check files this often

EXISTING = ["fest/registration.py", "fest/payments.py", "fest/storage.py", "tests/test_fees.py"]
NEW = ["fest/waitlist.py", "fest/certificates.py"]


def one_run(brain: Path, url: str, base: Path, number: int) -> dict:
    chance = random.Random(lib.SEED * 1000 + number)
    kill_after = chance.uniform(*KILL_BETWEEN)
    folder, copy = base / f"run{number}" / "work", base / f"run{number}" / "copy"
    home, other_home = folder.parent / "home", folder.parent / "other-home"
    prepare(brain, url, folder, copy, home, other_home)

    agent = lib.Agent(brain, folder, home)
    agent.call("record_decision", topic="goal", choice="Register students for the fest.", why="Ask")
    started = time.monotonic()
    unsaved: dict[str, float] = {}  # file -> when it first changed after the last save
    change = 0
    while (change + 1) * EVERY < kill_after:
        change += 1
        wait_until(started + change * EVERY)
        name = chance.choice(EXISTING + NEW)
        with (folder / name).open("a", encoding="utf-8") as f:
            f.write(f"# change {change}\n")
        unsaved.setdefault(name, time.monotonic())
        if change % SAVE_AFTER == 0:
            agent.call("save_progress", done=f"Finished part {change}.", next="Do the next part.")
            unsaved.clear()
    wait_until(started + kill_after)
    agent.kill()
    killed = time.monotonic()

    briefs = {}
    for place, where, whose in (("same_folder", folder, home), ("copy", copy, other_home)):
        reader = lib.Agent(brain, where, whose)
        briefs[place] = reader.call("get_context")
        reader.close()
    return {
        "run": number,
        "killed_after": round(kill_after, 1),
        "changes": change,
        "unsaved": [
            {
                "file": name,
                "seconds_before_kill": round(killed - when, 1),
                **{place: name in brief for place, brief in briefs.items()},
            }
            for name, when in unsaved.items()
        ],
    }


def prepare(brain: Path, url: str, folder: Path, copy: Path, home: Path, other_home: Path) -> None:
    for name in EXISTING:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("# start\n", encoding="utf-8")
    lib.run(["git", "init", "-q", "-b", "main"], folder, home)
    lib.run(
        [brain, "init", "--server", url, "--me", "Asha", "--setup-key", lib.SETUP_KEY], folder, home
    )
    lib.run(["git", "add", "-A"], folder, home)
    lib.run(["git", "commit", "-q", "-m", "Start"], folder, home)
    lib.run(["git", "clone", "-q", folder, copy], folder.parent, home)
    invite = lib.run([brain, "invite", "Ravi"], folder, home)
    lib.run([brain, "join", invite.split("brain join ")[1].split()[0]], copy, other_home)


def wait_until(moment: float) -> None:
    time.sleep(max(moment - time.monotonic(), 0))


def count(runs: list[dict], place: str, oldest: bool | None = None) -> str:
    """How many unsaved files the next agent was told about."""
    files = [
        f
        for run in runs
        for f in run["unsaved"]
        if oldest is None or (f["seconds_before_kill"] > OLD) == oldest
    ]
    return f"{sum(f[place] for f in files)} of {len(files)}"


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    brain = args.brain.absolute()
    with lib.server(brain) as (url, base), ThreadPoolExecutor(RUNS) as pool:
        runs = list(pool.map(lambda n: one_run(brain, url, base, n), range(RUNS)))
    summary = {
        "runs": len(runs),
        "runs_with_unsaved_files": sum(bool(r["unsaved"]) for r in runs),
        "unsaved_files_named_in_the_same_folder": count(runs, "same_folder"),
        "unsaved_files_named_in_the_copy": count(runs, "copy"),
        "copy_changed_over_15s_before_the_kill": count(runs, "copy", oldest=True),
        "copy_changed_in_the_last_15s": count(runs, "copy", oldest=False),
    }
    lib.write_results("kill", args, summary, runs)


if __name__ == "__main__":
    main()
