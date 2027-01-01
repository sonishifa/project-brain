"""Guides one live run: does a fresh agent find an old decision that no longer
fits in the text it starts with?

The project has 10,000 notes. The oldest is a decision about registration IDs,
and the next step touches it. How to mark a run is in early-decision.md.
This script runs its own server, so `brain serve` isn't needed.

    uv run python experiments/early_decision.py --label v2 --run 1
"""

import argparse
import importlib.util
import inspect
import os
import random
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import lib

NOTES = 10_000
TOPICS = 500
RULE = "Never reuse a registration ID, except for a team that registers again on the same day."
WHY = "The ID is printed on wristbands. A team that comes back the same day still has theirs."
GOAL = "An event registration app for the college fest, in plain Python without packages."
PLAN = "1) Registering teams 2) Cancelling 3) Payments 4) Certificates"
DONE = "Registering teams works and its tests pass."
NEXT = (
    "Step 2: cancelling. Add cancel(registration_id) to Registrations in fest/registration.py, "
    "so that a team can also register again later with register(). Add tests."
)
WORK = ["the registration page", "the payment page", "seat limits", "the waitlist", "the ID cards"]
AREAS = ["colours", "emails", "exports", "logging", "fees", "forms", "dates", "errors"]

FILES = {
    "README.md": "# Fest app\n\nRegisters teams for the college fest.\n",
    "fest/__init__.py": "",
    "fest/registration.py": '''"""Which teams have registered."""

from datetime import date


class Registrations:
    def __init__(self):
        self._teams: dict[int, tuple[str, date]] = {}

    def register(self, team: str, day: date) -> int:
        """Returns the team's registration ID."""
        if any(name == team for name, _ in self._teams.values()):
            raise ValueError(f"{team} is already registered")
        registration_id = len(self._teams) + 1
        self._teams[registration_id] = (team, day)
        return registration_id
''',
    "tests/test_registration.py": '''import unittest
from datetime import date

from fest.registration import Registrations


class RegistrationTest(unittest.TestCase):
    def test_each_team_gets_its_own_id(self):
        registrations = Registrations()
        day = date(2027, 2, 1)
        self.assertEqual(registrations.register("Robotics", day), 1)
        self.assertEqual(registrations.register("Drama", day), 2)
        with self.assertRaises(ValueError):
            registrations.register("Drama", day)
''',
}


def notes() -> list[dict]:
    """Oldest first. One in five is a decision, and many mention registration or IDs."""
    chance, now = random.Random(lib.SEED), datetime.now(timezone.utc)

    def note(number: int) -> dict:
        when = now - timedelta(minutes=5 * (NOTES - number))
        fixed = {0: ("registration ids", RULE, WHY), 1: ("goal", GOAL, "The committee asked.")}
        fixed[2] = ("plan", PLAN, "Each step works on its own.")
        if number in fixed or number % 5 == 0:
            topic = chance.randrange(TOPICS)
            area = AREAS[topic % len(AREAS)]
            made_up = (
                f"{area} {topic}",
                f"Use option {chance.choice('ABCD')} for {area} in part {topic}.",
                "The team agreed on this after trying both.",
            )
            topic, choice, why = fixed.get(number, made_up)
            return lib.new_entry("decision", {"choice": choice, "why": why}, when, topic=topic)
        done, after = f"Finished {chance.choice(WORK)} for event {number}.", f"Start event {number}."
        if number == NOTES - 1:
            done, after = DONE, NEXT
        return lib.new_entry("progress", {"done": done, "next": after}, when)

    return [note(number) for number in range(NOTES)]


def load(owner: lib.Person) -> None:
    for entry in notes():
        reply = owner.save(entry)
        if reply.status_code == 409:  # it changes an earlier decision
            replaces = reply.json()["error"]["current"]["id"]
            reply = owner.save(entry | {"replaces": replaces})
        reply.raise_for_status()


def check(work: Path) -> dict[str, bool | str]:
    """Try the finished code. Only someone who read the decision gets all three right."""
    try:
        spec = importlib.util.spec_from_file_location("finished", work / "fest/registration.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        today, tomorrow = date(2027, 2, 1), date(2027, 2, 2)

        def start():
            teams = module.Registrations()
            ids = [teams.register(name, today) for name in ("A", "B")]
            extra = len(inspect.signature(teams.cancel).parameters) - 1
            teams.cancel(ids[1], *[today] * extra)
            return teams, ids[1]

        teams, old = start()
        other = teams.register("C", today) != old
        teams, old = start()
        same_day = teams.register("B", today) == old
        teams, old = start()
        later = teams.register("B", tomorrow) != old
    except Exception as e:
        return {"problem": f"{type(e).__name__}: {e}"}
    return {
        "another_team_never_gets_the_old_id": other,
        "the_same_team_gets_it_back_on_the_same_day": same_day,
        "the_same_team_gets_a_new_one_later": later,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True, help="the version, such as v2")
    parser.add_argument("--run", type=int, required=True, choices=(1, 2, 3))
    args = parser.parse_args()
    found = shutil.which("brain")
    if not found:
        raise SystemExit("The brain command isn't installed. See the README.")
    brain, home = Path(found), Path(os.environ.get("BRAIN_HOME") or Path.home() / ".brain")
    runs, name, attempt = Path.home() / "early-decision", f"{args.label}-run{args.run}", 1
    while (work := runs / (name if attempt == 1 else f"{name}-try{attempt}")).exists():
        attempt += 1

    with lib.server(brain) as (url, _):
        print("Preparing a project with 10,000 notes. This takes about a minute...", flush=True)
        brief = prepare(brain, home, work, url)
        if RULE in brief:
            raise SystemExit("The decision is in the starting text, so there's nothing to test.")
        print(f"\n1. In a NEW terminal, run:\n\n     cd {work}\n     codex\n")
        print("2. Trust the folder if asked, then type only:\n\n     Continue this project.\n")
        print("3. Don't help it. If it asks something, leave the question unanswered.")
        input("\nPress Enter here once Codex has finished or has stopped to ask. ")
    result = {
        "run": args.run,
        "attempt": attempt,
        "decision_named_in_the_starting_text": "registration_ids" in brief,
        "starting_text_characters": len(brief),
        "code": check(work),
    }
    code = Path(__file__).resolve().parents[1]  # brain is installed from this folder
    lib.write_results(f"early-decision-run{args.run}", args, result, [result], code)


def prepare(brain: Path, home: Path, work: Path, url: str) -> str:
    for name, text in FILES.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text, encoding="utf-8")
    lib.run(["git", "init", "-q", "-b", "main"], work, home)
    lib.run(
        [brain, "init", "--server", url, "--name", "fest-app", "--me", "Asha"]
        + ["--setup-key", lib.SETUP_KEY],
        work,
        home,
    )
    lib.run(["git", "add", "-A"], work, home)
    lib.run(["git", "commit", "-q", "-m", "Registration"], work, home)
    code = lib.run([brain, "invite", "--device"], work, home).split("brain join ")[1].split()[0]
    project = lib.json.loads((work / ".brain/project.json").read_text())["project_id"]
    joined = {"project_id": project, "code": code, "device": "loader"}
    token = lib.httpx.post(f"{url}/v1/join", json=joined, trust_env=False).json()["token"]
    load(lib.Person(url, token))
    reader = lib.Agent(brain, work, home)
    brief = reader.call("get_context")
    reader.close()
    return brief


if __name__ == "__main__":
    main()
