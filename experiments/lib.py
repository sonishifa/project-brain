"""Shared by the experiments. They use a brain only from outside, through its
commands, MCP and HTTP, so the same script can test any version."""

import argparse
import contextlib
import json
import os
import platform
import queue
import random
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx2 as httpx

SEED = 2026
SETUP_KEY = "only-for-local-experiments"
RESULTS = Path(__file__).parent / "results"
STARTED = time.time(), time.monotonic()
LETTERS = "0123456789abcdefghjkmnpqrstvwxyz"


def arguments(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--brain", type=Path, required=True, help="the brain command to test")
    parser.add_argument("--label", required=True, help="a name for the results, such as v1")
    return parser


def environment(home: Path) -> dict[str, str]:
    """Keeps an experiment away from your real ~/.brain and Git settings."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("BRAIN_", "GIT_", "CLAUDE_"))}
    return kept | {
        "BRAIN_HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "tester@example.com",
        "GIT_COMMITTER_NAME": "Tester",
        "GIT_COMMITTER_EMAIL": "tester@example.com",
    }


def run(command: list, folder: Path, home: Path) -> str:
    done = subprocess.run(
        [str(c) for c in command], cwd=folder, env=environment(home), capture_output=True, text=True
    )
    if done.returncode:
        raise RuntimeError(f"{command[0]} {command[1]} failed: {done.stderr or done.stdout}")
    return done.stdout


# --- The server -----------------------------------------------------------


@contextlib.contextmanager
def server(brain: Path):
    """Yields (address, temporary folder). Everything is deleted afterwards."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name).resolve()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        process = start_server(brain, folder, port)
        try:
            yield f"http://127.0.0.1:{port}", folder
        finally:
            process.terminate()
            process.wait(timeout=20)


def socket_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server(brain: Path, folder: Path, port: int, limit: int = 0) -> subprocess.Popen:
    database = ["--db", folder / "server.db", "--rate-limit", str(limit)]
    process = subprocess.Popen(
        [brain, "serve", "--port", str(port), *database],
        env=environment(folder / "server-home") | {"BRAIN_SETUP_KEY": SETUP_KEY},
        stdout=subprocess.DEVNULL,
    )
    try:
        wait_for(f"http://127.0.0.1:{port}")
    except RuntimeError:
        process.kill()
        raise
    return process


def wait_for(url: str) -> None:
    for _ in range(200):
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(f"{url}/health", trust_env=False).is_success:
                return
        time.sleep(0.05)
    raise RuntimeError("the server didn't start")


class Person:
    """Someone who saves over HTTP."""

    def __init__(self, url: str, token: str):
        self.token = token
        self.http = httpx.Client(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=60, trust_env=False
        )

    def save(self, entry: dict) -> httpx.Response:
        return self.http.post("/v1/entries", json=entry)


def new_project(url: str, people: int = 1) -> tuple[str, list[Person]]:
    """Returns the project's ID and its people. The first is the owner."""
    about = {"name": "fest-app", "owner": "Asha", "device": "laptop"}
    headers = {"Authorization": f"Bearer {SETUP_KEY}"}
    made = httpx.post(f"{url}/v1/projects", json=about, headers=headers, trust_env=False).json()
    owner = Person(url, made["token"])
    team = [owner]
    for number in range(1, people):
        code = owner.http.post("/v1/invites", json={"name": f"Person {number}"}).json()["code"]
        body = {"project_id": made["project_id"], "code": code, "device": "laptop"}
        joined = httpx.post(f"{url}/v1/join", json=body, trust_env=False).json()
        team.append(Person(url, joined["token"]))
    return made["project_id"], team


def new_entry(kind: str, body: dict, created: datetime | None = None, **fields) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "id": f"{kind[0]}_" + "".join(random.SystemRandom().choices(LETTERS, k=10)),
        "kind": kind,
        "body": body,
        "agent": "experiment",
        "session_id": "s_experiment",
        "created_at": (created or now).isoformat(),
        "sent_at": now.isoformat(),
        **fields,
    }


# --- An agent -------------------------------------------------------------


class Agent:
    """Starts `brain mcp` and talks to it as a coding agent does."""

    def __init__(self, brain: Path, folder: Path, home: Path):
        self.process = subprocess.Popen(
            [brain, "mcp"],
            cwd=folder,
            env=environment(home),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        self._replies: queue.Queue = queue.Queue()
        self._number = 0
        threading.Thread(target=self._read, daemon=True).start()
        self._ask(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "experiment", "version": "1"},
            },
        )
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self) -> None:
        for line in self.process.stdout:
            self._replies.put(json.loads(line))

    def _write(self, message: dict) -> None:
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def _ask(self, method: str, params: dict) -> dict:
        self._number += 1
        self._write({"jsonrpc": "2.0", "id": self._number, "method": method, "params": params})
        while True:
            reply = self._replies.get(timeout=60)
            if reply.get("id") == self._number:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def call(self, tool: str, **arguments) -> str:
        result = self._ask("tools/call", {"name": tool, "arguments": arguments})
        text = "\n".join(part["text"] for part in result["content"])
        if result.get("isError"):
            raise RuntimeError(text)
        return text

    def kill(self) -> None:
        """Stop at once, as when a laptop dies. Nothing can be saved on the way out."""
        self.process.kill()
        self.process.wait()

    def close(self) -> None:
        self.process.stdin.close()
        self.process.wait(timeout=20)


# --- Results --------------------------------------------------------------


def write_results(
    script: str, args: argparse.Namespace, summary: dict, runs: list, code: Path | None = None
) -> None:
    """`code` is the folder of the version tested, if the command isn't in its .venv."""
    # Some clocks stop while a computer sleeps, so the two drift apart.
    asleep = (time.time() - STARTED[0]) - (time.monotonic() - STARTED[1])
    if asleep > 2 and not code:  # live runs aren't timed
        raise SystemExit("The computer slept during this run. Nothing was saved. Run it again.")
    code = code or args.brain.absolute().parents[2]  # <code>/.venv/bin/brain

    def git(*command: str) -> str:
        done = subprocess.run(["git", "-C", code, *command], capture_output=True, text=True)
        return done.stdout.strip()

    result = {
        "script": script,
        "label": args.label,
        "tested_commit": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain", "--", "src")),
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} cores",
        "seed": SEED,
        "summary": summary,
        "runs": runs,
    }
    RESULTS.mkdir(exist_ok=True)
    file = RESULTS / f"{script}-{args.label}.json"
    file.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Saved to experiments/results/{file.name}")
