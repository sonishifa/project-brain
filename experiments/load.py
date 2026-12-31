"""How many agents can one server handle?

Each agent has its own laptop and token, and works in a team of 10. It reports
changed files every 5 seconds, saves a note every 30 and reads the memory every
60, which is busier than a real one. The number grows until 1 request in 20
takes over a second, or any request fails. Run nothing else meanwhile.
"""

import asyncio
import random
import secrets
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import lib

LEVELS = (10, 100, 1000, 4000)
TEAM = 10
NOTES = 50  # in each project at the start
SECONDS = 10  # per level
SLOW = 1.0


async def agent(http, person: dict, end: float, times: list, failures: list) -> None:
    headers = {"Authorization": f"Bearer {person['token']}"}
    count = random.randrange(12)  # so that not everyone saves at once
    await asyncio.sleep(random.uniform(0, 5))
    while time.monotonic() < end:
        count += 1
        calls = [("PUT", f"/v1/checkouts/{person['checkout']}", report(count))]
        if count % 6 == 0:
            body = {"done": f"Finished part {count}.", "next": "Do the next part."}
            fields = {"session_id": person["checkout"]}
            calls.append(("POST", "/v1/entries", lib.new_entry("progress", body, **fields)))
        if count % 12 == 0:
            calls.append(("GET", "/v1/context", None))
        for method, path, body in calls:
            started = time.perf_counter()
            try:
                reply = await http.request(method, path, json=body, headers=headers)
                if not reply.is_success:
                    failures.append(f"{method} {reply.status_code}")
            except lib.httpx.HTTPError as e:
                failures.append(f"{method} {type(e).__name__}")
            times.append(time.perf_counter() - started)
        await asyncio.sleep(random.uniform(4, 6))


def report(count: int) -> dict:
    files = {f"fest/part{n}.py": f"{count:016x}" for n in range(5)}
    return {"session_id": "s", "agent": "experiment", "files": files, "idle_seconds": 0}


async def level(url: str, people: list[dict]) -> dict:
    times, failures = [], []
    limits = lib.httpx.Limits(max_connections=None, max_keepalive_connections=None)
    async with lib.httpx.AsyncClient(
        base_url=url, limits=limits, timeout=10, trust_env=False
    ) as http:
        end = time.monotonic() + SECONDS
        await asyncio.gather(*(agent(http, p, end, times, failures) for p in people))
    return {
        "agents": len(people),
        "requests_per_second": round(len(times) / SECONDS, 1),
        "median_seconds": round(statistics.median(times), 3),
        "p95_seconds": round(statistics.quantiles(times, n=20)[-1], 3),
        "longest_seconds": round(max(times), 3),
        "failed": len(failures),
        "reasons": sorted(set(failures)),
    }


def add_people(url: str, count: int) -> list[dict]:
    def add_team(_: int) -> list[dict]:
        _, team = lib.new_project(url, TEAM)
        for n in range(NOTES):
            body = {"done": f"Finished part {n}.", "next": f"Start part {n + 1}."}
            team[n % TEAM].save(lib.new_entry("progress", body)).raise_for_status()
        for person in team:
            person.http.close()
        return [{"token": p.token, "checkout": secrets.token_hex(8)} for p in team]

    with ThreadPoolExecutor(8) as pool:
        return [person for team in pool.map(add_team, range(count // TEAM)) for person in team]


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    random.seed(lib.SEED)
    runs, people = [], []
    with lib.server(args.brain.absolute()) as (url, _):
        for size in LEVELS:
            people += add_people(url, size - len(people))
            runs.append(asyncio.run(level(url, people)))
            print(runs[-1], flush=True)
            if runs[-1]["failed"] or runs[-1]["p95_seconds"] > SLOW:
                break
    fine = [r["agents"] for r in runs if not r["failed"] and r["p95_seconds"] <= SLOW]
    summary = {
        "most_agents_without_trouble": max(fine, default=0),
        "first_level_with_trouble": next((r["agents"] for r in runs if r["agents"] not in fine), None),
    }
    lib.write_results("load", args, summary, runs)


if __name__ == "__main__":
    main()
