"""What happens to the text a new agent reads as the memory grows?

Projects get 10, 1,000 and 10,000 notes. The oldest is a decision that still
matters, and the newest says what to do next. Run nothing else at the same time,
because this measures speed.
"""

import random
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import lib

SIZES = (10, 1_000, 10_000)
CALLS = 100
EARLY = "Never reuse a registration ID, except for a team that re-registers on the same day."
NEXT = "Add the refund button to the payment page in fest/payments.py."

WORK = ["the signup form", "the payment page", "seat limits", "the waitlist", "email receipts"]
RESULT = ["and its tests pass", "but the phone layout still needs work", "after fixing a time zone bug"]
AREAS = ["colours", "emails", "exports", "logging", "fees", "forms", "dates", "errors"]


def notes(size: int) -> list[dict]:
    """Oldest first, one every few minutes. One in five is a decision."""
    chance = random.Random(lib.SEED)
    now = datetime.now(timezone.utc)
    topics = max(5, size // 20)  # so many decisions change an earlier one

    def decision(topic: str, choice: str, when: datetime) -> dict:
        body = {"choice": choice, "why": "The team agreed on this after trying both."}
        return lib.new_entry("decision", body, when, topic=topic)

    def note(number: int) -> dict:
        when = now - timedelta(minutes=5 * (size - number))
        if number == 0:
            return decision("registration ids", EARLY, when)
        if number == 1:
            return decision("goal", "An event registration app for the college fest.", when)
        if number == 2:
            return decision("plan", "1) Signup 2) Payments 3) Refunds 4) Certificates", when)
        if number == size - 1:
            done = "The payment page works and its 14 tests pass."
            return lib.new_entry("progress", {"done": done, "next": NEXT}, when)
        if number % 5 == 0:
            topic = chance.randrange(topics)
            choice = f"Use option {chance.choice('ABCD')} for {AREAS[topic % 8]} in part {topic}."
            return decision(f"{AREAS[topic % 8]} {topic}", choice, when)
        done = f"Finished {chance.choice(WORK)} for event {number} {chance.choice(RESULT)}."
        return lib.new_entry("progress", {"done": done, "next": f"Start event {number + 1}."}, when)

    return [note(number) for number in range(size)]


def load(owner: lib.Person, entries: list[dict]) -> None:
    def save(entry: dict) -> None:
        # Version 2 may need to know which decision this one changes.
        reply = owner.save(entry)
        if reply.status_code == 409:
            current = reply.json()["error"].get("current") or {}
            reply = owner.save(entry | {"replaces": current.get("id")})
        reply.raise_for_status()

    # In order: a decision that is sent late would count as a clash.
    for entry in entries:
        save(entry)


def shown(brief: str, whole: str, pointers: tuple[str, ...]) -> str:
    if whole in brief:
        return "whole"
    return "pointer" if any(p in brief for p in pointers) else "missing"


def fill(brain: Path, url: str, base: Path, size: int) -> dict:
    folder, home = base / f"size{size}", base / f"home{size}"
    folder.mkdir()
    lib.run(["git", "init", "-q"], folder, home)
    lib.run(
        [brain, "init", "--server", url, "--me", "Asha", "--setup-key", lib.SETUP_KEY], folder, home
    )
    invite = lib.run([brain, "invite", "--device"], folder, home)
    code = invite.split("brain join ")[1].split()[0]
    project = lib.json.loads((folder / ".brain/project.json").read_text())["project_id"]
    joined = lib.httpx.post(
        f"{url}/v1/join",
        json={"project_id": project, "code": code, "device": "loader"},
        trust_env=False,
    ).json()
    entries = notes(size)
    load(lib.Person(url, joined["token"]), entries)
    return {"size": size, "folder": folder, "home": home, "entries": entries}


def read(brain: Path, project: dict, calls: int) -> dict:
    agent = lib.Agent(brain, project["folder"], project["home"])
    times, briefs = [], []
    for _ in range(calls):
        started = time.perf_counter()
        briefs.append(agent.call("get_context"))
        times.append(time.perf_counter() - started)
    agent.close()
    brief, entries = briefs[0], project["entries"]
    return {
        "notes": project["size"],
        "characters": len(brief),
        "tokens_estimate": len(brief) // 4,
        "median_seconds": round(statistics.median(times), 3),
        "p95_seconds": round(statistics.quantiles(times, n=20)[-1], 3),
        "calls": calls,
        "answers_from_an_offline_copy_or_failed": sum(
            "OFFLINE:" in b or "memory unavailable" in b for b in briefs
        ),
        "next_step": shown(brief, NEXT, (entries[-1]["id"],)),
        "early_decision": shown(brief, EARLY, (entries[0]["id"], "registration_ids")),
        "early_decision_starts_at_character": brief.find(EARLY),
        "seconds": [round(t, 4) for t in times],
    }


def main() -> None:
    parser = lib.arguments(__doc__)
    parser.add_argument("--calls", type=int, default=CALLS)
    args = parser.parse_args()
    brain = args.brain.absolute()
    with lib.server(brain) as (url, base):
        with ThreadPoolExecutor(len(SIZES)) as pool:
            projects = list(pool.map(lambda size: fill(brain, url, base, size), SIZES))
        runs = [read(brain, project, args.calls) for project in projects]  # one at a time
    summary = {
        f"{r['notes']} notes": {k: v for k, v in r.items() if k not in ("notes", "seconds")}
        for r in runs
    }
    lib.write_results("history", args, summary, runs)


if __name__ == "__main__":
    main()
