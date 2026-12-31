"""What happens when people change the same decision at the same moment?

Everyone has read the same current decision, then saves a different change. If
more than one is accepted, somebody follows a choice that was already replaced
and nobody told them. A round passes if exactly one is accepted and everyone
else is told about it.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import lib

ROUNDS = 50
WRITERS = (2, 20)


def one_round(team: list[lib.Person], topic: str, existing: bool) -> dict:
    replaces = None
    if existing:
        first = lib.new_entry("decision", {"choice": "Use SQLite.", "why": "Small"}, topic=topic)
        team[0].save(first).raise_for_status()
        replaces = first["id"]
    ready = threading.Barrier(len(team))

    def change(number: int) -> int:
        body = {"choice": f"Use database number {number}.", "why": "It suits my part."}
        entry = lib.new_entry("decision", body, topic=topic, replaces=replaces)
        ready.wait()
        return team[number].save(entry).status_code

    with ThreadPoolExecutor(len(team)) as pool:
        codes = list(pool.map(change, range(len(team))))
    accepted, refused = codes.count(201), codes.count(409)
    return {"accepted": accepted, "refused": refused, "failed": len(team) - accepted - refused}


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    summary, runs = {}, []
    with lib.server(args.brain.absolute()) as (url, _):
        for writers in WRITERS:
            _, team = lib.new_project(url, writers)
            for existing in (True, False):
                case = f"{writers} people, {'changing a decision' if existing else 'a new topic'}"
                rounds = [
                    one_round(team, f"topic {n} {existing}", existing) for n in range(ROUNDS)
                ]
                passed = sum(
                    r["accepted"] == 1 and r["refused"] == writers - 1 for r in rounds
                )
                summary[case] = {
                    "rounds_passed": f"{passed} of {ROUNDS}",
                    "changes_accepted": sum(r["accepted"] for r in rounds),
                    "changes_that_should_be_accepted": ROUNDS,
                    "failed_requests": sum(r["failed"] for r in rounds),
                }
                runs += [{"case": case, **r} for r in rounds]
    lib.write_results("conflicts", args, summary, runs)


if __name__ == "__main__":
    main()
