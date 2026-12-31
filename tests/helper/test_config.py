"""Finding the project and keeping its token safe."""

import json
import os
import sys

import pytest

from project_brain.helper.config import (
    ConfigError,
    ProjectConfig,
    find_project,
    get_token,
    save_token,
    start_folder,
)

ID = "0123456789"


@pytest.fixture(autouse=True)
def brain_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BRAIN_HOME", str(home))
    return home


def config(server="https://brain.example.com", project_id=ID):
    return ProjectConfig(server=server, project_id=project_id, name="fest-app")


def write_project(root, **fields):
    (root / ".brain").mkdir(parents=True)
    data = config().model_dump() | fields
    (root / ".brain" / "project.json").write_text(json.dumps(data), encoding="utf-8")


def test_finds_project_from_a_subfolder(tmp_path):
    write_project(tmp_path / "app")
    deep = tmp_path / "app" / "src" / "pages"
    deep.mkdir(parents=True)
    assert find_project(deep) == (tmp_path / "app", config())


def test_no_project_is_not_an_error(tmp_path):
    assert find_project(tmp_path) is None


def test_claude_project_dir_is_used_first(tmp_path):
    assert start_folder({"CLAUDE_PROJECT_DIR": str(tmp_path)}, tmp_path / "x") == tmp_path
    assert start_folder({}, tmp_path / "x") == tmp_path / "x"


def test_broken_project_file_is_explained(tmp_path):
    (tmp_path / ".brain").mkdir()
    (tmp_path / ".brain" / "project.json").write_text("{oops", encoding="utf-8")
    with pytest.raises(ConfigError, match="project.json"):
        find_project(tmp_path)


@pytest.mark.parametrize(
    "server",
    ["http://brain.example.com", "http://192.168.1.5:4747", "http://localhost.evil.com", "ftp://x"],
)
def test_plain_http_to_another_machine_is_refused(tmp_path, server):
    write_project(tmp_path, server=server)
    with pytest.raises(ConfigError, match="https"):
        find_project(tmp_path)


@pytest.mark.parametrize(
    "server", ["http://localhost:4747", "http://127.0.0.1:1", "http://[::1]:4747", "https://a.b"]
)
def test_safe_servers_are_accepted(server):
    assert config(server + "/").server == server


@pytest.mark.parametrize("project_id", ["../../../etc", "", "a/b", "ABCDEFGHIJ"])
def test_project_id_cannot_point_at_other_files(tmp_path, project_id):
    write_project(tmp_path, project_id=project_id)
    with pytest.raises(ConfigError):
        find_project(tmp_path)


def test_changed_server_address_gets_no_token():
    save_token(config(), "secret")
    assert get_token(config()) == "secret"
    assert get_token(config(server="https://evil.example.com")) is None
    assert get_token(config(project_id="9876543210")) is None


def test_saving_a_token_keeps_the_others(brain_home):
    save_token(config(), "one")
    save_token(config(project_id="9876543210"), "two")
    assert get_token(config()) == "one"
    if sys.platform != "win32":
        assert os.stat(brain_home / "credentials.json").st_mode & 0o077 == 0
