"""Do simultaneous saves wait their turn, even on a slow disk?

20 people save 20 notes each at the same time, and each save takes 30 ms to
reach the disk. This happens inside the server's own code, because a slow disk
can't be faked from outside. "Before" is commit 6f788dd.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import lib

INSIDE = '''
import json, sqlite3, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

class SlowDisk(sqlite3.Connection):
    def execute(self, command, *rest):
        if command == "COMMIT":
            time.sleep(0.03)
        return super().execute(command, *rest)

connect = sqlite3.connect
sqlite3.connect = lambda *a, **k: connect(*a, **{**k, "factory": SlowDisk})

from project_brain.models import NewEntry, new_id
from project_brain.server.store import Store

store = Store(Path(sys.argv[1]) / "brain.db")
_, token = store.create_project("fest-app", "Asha", "laptop")
caller = store.caller(token)
ready, times, failures = threading.Barrier(20), [], []

def person():
    ready.wait()
    for n in range(20):
        now = datetime.now(timezone.utc)
        entry = NewEntry(id=new_id("progress"), kind="progress", body={"done": "x", "next": "y"},
                         agent="a", session_id="s", created_at=now, sent_at=now)
        started = time.perf_counter()
        try:
            store.add_entry(caller, entry)
        except sqlite3.OperationalError as e:
            failures.append(str(e))
        times.append(time.perf_counter() - started)

people = [threading.Thread(target=person) for _ in range(20)]
[p.start() for p in people]
[p.join() for p in people]
print(json.dumps({"failed": len(failures), "reasons": sorted(set(failures)),
                  "stored": store._db.execute("SELECT count(*) FROM entries").fetchone()[0],
                  "longest_seconds": round(max(times), 2)}))
'''


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    python = args.brain.absolute().parent / Path(sys.executable).name
    runs = []
    for _ in range(3):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            done = subprocess.run(
                [python, "-c", INSIDE, folder], capture_output=True, text=True, check=True
            )
        runs.append(json.loads(done.stdout))
    summary = {
        "saves": 400 * len(runs),
        "failed": sum(r["failed"] for r in runs),
        "longest_seconds": max(r["longest_seconds"] for r in runs),
    }
    lib.write_results("saves", args, summary, runs)


if __name__ == "__main__":
    main()
