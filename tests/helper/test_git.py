"""Reading which files changed, without ever reading out what they contain."""

import subprocess
import time

import pytest

from project_brain.helper import git as git_module
from project_brain.helper.git import GitReader, commit_age, committed_here, has_commit


class Repo:
    def __init__(self, folder):
        self.root = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        me = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.safecrlf=false"]
        done = subprocess.run(["git", *me, *args], cwd=self.root, check=True, capture_output=True)
        return done.stdout.decode().strip()

    def write(self, name, text="text\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())

    def commit(self, name="a.py", text="1\n"):
        self.write(name, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def read(self):
        return GitReader(self.root).read(10)


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "work")


def soon():
    return time.monotonic() + 10


def test_works_with_no_commits_spaces_and_hindi_names(repo):
    repo.write("my file.py")
    repo.write("पंजीकरण/फॉर्म.py")
    state = repo.read()
    assert (state.branch, state.commit) == ("main", None)
    assert set(state.files) == {"my file.py", "पंजीकरण/फॉर्म.py"}
    assert all(len(h) == 16 for h in state.files.values())


def test_second_edit_to_a_changed_file_is_seen(repo):
    repo.commit()
    reader = GitReader(repo.root)
    repo.write("a.py", "2\n")
    first = reader.read(10).files
    repo.write("a.py", "three\n")
    assert reader.read(10).files != first and list(first) == ["a.py"]


def test_deleted_and_renamed_files(repo):
    repo.commit()
    repo.git("mv", "a.py", "b.py")
    files = repo.read().files
    assert files["a.py"] == "deleted" and len(files["b.py"]) == 16


def test_secret_and_large_files_are_not_checked(repo):
    secret = [".env", ".env.local", "id_rsa", "server.pem", "config/Credentials.json"]
    for name in [*secret, "id_card.py"]:
        repo.write(name)
    repo.write("video.mp4", b"0" * (6 * 1024 * 1024))
    files = repo.read().files
    assert {n for n, h in files.items() if h == "not checked"} == {*secret, "video.mp4"}
    assert len(files["id_card.py"]) == 16


def test_line_endings_do_not_change_the_hash(tmp_path):
    windows, mac = Repo(tmp_path / "windows"), Repo(tmp_path / "mac")
    windows.git("config", "core.autocrlf", "true")
    windows.write("a.py", "one\r\ntwo\r\n")
    mac.write("a.py", "one\ntwo\n")
    assert windows.read().files == mac.read().files


def test_setup_files_and_clutter_are_ignored(repo):
    for name in ("AGENTS.md", ".mcp.json", "fest/__pycache__/a.pyc", "node_modules/x/i.js", "a.py"):
        repo.write(name)
    assert list(repo.read().files) == ["a.py"]


def test_project_inside_a_bigger_repository(repo):
    repo.write("other/b.py")
    repo.write("app/a.py")
    repo.write("app/AGENTS.md")
    assert list(GitReader(repo.root / "app").read(10).files) == ["app/a.py"]


def test_commit_age(repo):
    first = repo.commit()
    for n in range(3):
        repo.commit(text=f"v{n}")
    repo.git("checkout", "-q", "-b", "side", first)
    side = repo.commit(text="side")
    repo.git("checkout", "-q", "main")
    state = repo.read()
    assert commit_age(state, first, soon()) == "saved 3 commits ago"
    assert commit_age(state, side, soon()) == "saved on another branch"
    assert commit_age(state, "f" * 40, soon()) == "saved at a commit that isn't in this copy"
    assert commit_age(state, state.commit, soon()) == commit_age(state, None, soon()) == ""


def test_only_a_real_commit_id_counts(repo):
    """It comes from another laptop, so it must not name a branch or an option."""
    commit = repo.commit()
    assert has_commit(repo.read(), commit, soon())
    for name in ("main", "HEAD", "--help", ""):
        assert not has_commit(repo.read(), name, soon())


def test_pulled_commits_are_not_work_done_here(repo, tmp_path):
    start = repo.commit()
    copy = Repo(tmp_path / "copy")
    copy.git("remote", "add", "origin", str(repo.root))
    copy.git("pull", "-q", "origin", "main")
    repo.commit("teammate.py")
    copy.git("pull", "-q", "origin", "main")
    copy.git("fetch", "-q", "origin")
    copy.commit("mine.py")
    assert committed_here(copy.read(), start, soon()) == ["mine.py"]


def test_no_git_or_a_slow_one_gives_no_answer(repo, tmp_path, monkeypatch):
    folder = tmp_path / "plain"
    folder.mkdir()
    assert GitReader(folder).read() is None

    def slow(*args, timeout, **more):
        time.sleep(timeout)
        raise subprocess.TimeoutExpired("git", timeout)

    monkeypatch.setattr(git_module.subprocess, "run", slow)
    started = time.monotonic()
    assert GitReader(repo.root).read(0.2) is None
    assert time.monotonic() - started < 1
