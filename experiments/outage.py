"""Is anything lost, repeated or held up when the server goes away?

An agent saves 20 times through its helper. During saves 6 to 15 the server is
either stopped, so that it refuses at once, or frozen, so that it accepts the
connection and never answers. Then it comes back. Frozen is the harder case:
the server may finish an old request after the helper has given up on it.
"""

import os
import signal
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import lib

SAVES = 20
AWAY = range(6, 16)
RUNS = 5
WAIT = 60  # seconds at most, for waiting saves to arrive


def one_run(brain: Path, kind: str) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        base = Path(name).resolve()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        server = lib.start_server(brain, base, port)
        folder, home = base / "app", base / "home"
        folder.mkdir()
        lib.run(["git", "init", "-q"], folder, home)
        lib.run(
            [brain, "init", "--server", url, "--me", "Asha", "--setup-key", lib.SETUP_KEY],
            folder,
            home,
        )
        agent = lib.Agent(brain, folder, home)
        agent.call("get_context")
        times = []
        try:
            for number in range(1, SAVES + 1):
                if number == AWAY.start:
                    if kind == "frozen":
                        os.kill(server.pid, signal.SIGSTOP)
                    else:
                        server.terminate()
                        server.wait(timeout=20)
                if number == AWAY.stop:
                    if kind == "frozen":
                        os.kill(server.pid, signal.SIGCONT)
                    else:
                        server = lib.start_server(brain, base, port)
                started = time.perf_counter()
                agent.call("save_progress", done=f"Step {number}", next="Go on")
                times.append(time.perf_counter() - started)
            back = time.monotonic()
            while len(stored := export(brain, folder, home, base)) < SAVES:
                if time.monotonic() - back > WAIT:
                    break
                time.sleep(0.5)
            waited = time.monotonic() - back
            agent.close()
        finally:
            server.kill()
            server.wait()
    return {
        "server": kind,
        "stored": len(stored),
        "stored_once": len(set(stored)) == len(stored) == SAVES,
        "in_order": stored == [f"Step {n}" for n in range(1, SAVES + 1)],
        "longest_save_seconds": round(max(times), 2),
        "seconds_until_all_arrived": round(waited, 1),
    }


def export(brain: Path, folder: Path, home: Path, base: Path) -> list[str]:
    """What the server holds, oldest first."""
    file = base / "memory.md"
    file.unlink(missing_ok=True)
    lib.run([brain, "export", file], folder, home)
    lines = file.read_text(encoding="utf-8").splitlines()
    return [line.split("**Done:** ")[1] for line in lines if "**Done:** " in line]


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    kinds = ("stopped", "frozen") * RUNS
    with ThreadPoolExecutor(4) as pool:
        runs = list(pool.map(lambda kind: one_run(args.brain.absolute(), kind), kinds))
    summary = {}
    for kind in ("stopped", "frozen"):
        found = [r for r in runs if r["server"] == kind]
        summary[kind] = {
            "saves_stored": f"{sum(r['stored'] for r in found)} of {SAVES * RUNS}",
            "runs_with_each_save_stored_once": f"{sum(r['stored_once'] for r in found)} of {RUNS}",
            "runs_in_the_right_order": f"{sum(r['in_order'] for r in found)} of {RUNS}",
            "longest_save_seconds": max(r["longest_save_seconds"] for r in found),
        }
    lib.write_results("outage", args, summary, runs)


if __name__ == "__main__":
    main()
