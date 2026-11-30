"""A lane box and a test clone are initialised with the home repository's object format (v1.1.2, AC-15)."""

import subprocess

import pytest

from yggdrasil import clones


def _git(*args, cwd=None):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=E",
                           "-c", "user.email=e@example.invalid", *args], cwd=cwd, capture_output=True,
                          text=True, check=True).stdout.strip()


@pytest.fixture(params=["sha1", "sha256"])
def home(request, tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_TEST_MODE", "1")
    monkeypatch.setenv("YGG_FILES_ROOT", str(tmp_path / "files"))
    for name in ("YGG_TEST_CODEX_VERSION", "YGG_TEST_PLATFORM", "YGG_FAULT_AT", "YGG_TEST_ASSEMBLY_HOLD"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "home"
    _git("init", "-q", "--initial-branch=main", "--object-format=" + request.param, str(path))
    (path / "a.txt").write_text("a")
    _git("add", "a.txt", cwd=path)
    _git("commit", "-q", "-m", "a", cwd=path)
    _git("branch", "ygg/p/lane/tl1", cwd=path)
    monkeypatch.setattr(clones, "lane_alive", lambda *a, **k: False)
    monkeypatch.setattr(clones, "report", lambda *a, **k: {"result": "unavailable"})
    return str(path), request.param


def _format(checkout):
    return _git("-C", str(checkout), "rev-parse", "--show-object-format")


def test_the_object_format_is_read_from_the_home(home):
    path, expected = home
    assert clones._object_format(path) == expected


def test_a_lane_box_has_the_homes_object_format(home):
    path, expected = home
    record = clones.assemble("p", "tl1", path)
    assert record["state"] == "ready"
    assert _format(record["path"]) == expected
    assert _git("-C", record["path"], "cat-file", "-t", "HEAD") == "commit"


def test_a_test_clone_has_the_homes_object_format(home):
    path, expected = home
    record = clones.assemble_test("p", "su1", "a-1", path, "ygg/p/lane/tl1", programme="g")
    assert _format(record["path"]) == expected


def test_a_folder_whose_format_cannot_be_read_refuses_the_assembly(tmp_path):
    from yggdrasil import util
    with pytest.raises(util.YggError) as error:
        clones._object_format(tmp_path)
    assert error.value.code == util.EXIT_REFUSED and "object format" in error.value.message


# ---------------------------------------------------------------- rework 1, M1: the format comes from config


def _record_git(monkeypatch):
    from yggdrasil import util
    calls = []
    real = util.trusted_git

    def trusted_git(*args, **kwargs):
        calls.append([str(arg) for arg in args])
        return real(*args, **kwargs)
    monkeypatch.setattr(util, "trusted_git", trusted_git)
    return calls


def test_the_format_is_read_from_config_without_show_object_format(home, monkeypatch):
    from yggdrasil import util
    path, expected = home
    calls = _record_git(monkeypatch)
    assert util.object_format(path) == expected
    assert calls and not any("--show-object-format" in call for call in calls)


def test_a_sha1_box_is_made_without_the_object_format_option(home, monkeypatch):
    path, expected = home
    calls = _record_git(monkeypatch)
    clones.assemble("p", "tl1", path)
    inits = [call for call in calls if "init" in call]
    assert inits
    if expected == "sha1":
        assert not any(arg.startswith("--object-format") for call in inits for arg in call)
    else:
        assert all("--object-format=sha256" in call for call in inits)


def _repo(tmp_path, *config):
    path = tmp_path / "r"
    _git("init", "-q", str(path))
    for key, value in config:
        _git("-C", str(path), "config", "--local", key, value)
    return path


@pytest.mark.parametrize("config", [
    [("core.repositoryformatversion", "0"), ("extensions.objectformat", "sha256")],
    [("core.repositoryformatversion", "1"), ("extensions.objectformat", "SHA256")],
    [("core.repositoryformatversion", "1"), ("extensions.objectformat", "md5")],
])
def test_a_format_that_isnt_verifiably_known_refuses(tmp_path, config):
    from yggdrasil import util
    path = _repo(tmp_path, *config)
    with pytest.raises(util.YggError) as error:
        util.object_format(path)
    assert error.value.code == util.EXIT_REFUSED


def test_two_format_values_refuse(tmp_path):
    from yggdrasil import util
    path = _repo(tmp_path, ("core.repositoryformatversion", "1"))
    _git("-C", str(path), "config", "--local", "--add", "extensions.objectformat", "sha1")
    _git("-C", str(path), "config", "--local", "--add", "extensions.objectformat", "sha256")
    with pytest.raises(util.YggError):
        util.object_format(path)


def test_no_format_setting_is_sha1(tmp_path):
    from yggdrasil import util
    path = _repo(tmp_path)
    subprocess.run(["git", "-C", str(path), "config", "--local", "--unset-all", "extensions.objectformat"],
                   capture_output=True)  # whatever the local git's default made, the setting is now absent
    assert util.object_format(path) == "sha1"


@pytest.mark.skipif(__import__("os").geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_repository_config_fails_closed(tmp_path):
    from yggdrasil import util
    path = _repo(tmp_path)
    config = path / ".git" / "config"
    config.chmod(0)
    try:
        with pytest.raises(util.YggError):
            util.object_format(path)
    finally:
        config.chmod(0o600)


def test_a_box_whose_format_differs_from_the_home_refuses_the_assembly(home, monkeypatch):
    path, expected = home
    other = "sha256" if expected == "sha1" else "sha1"
    real = clones.util.object_format
    monkeypatch.setattr(clones.util, "object_format",
                        lambda repo: other if str(repo).endswith("checkout") else real(repo))
    from yggdrasil import util
    with pytest.raises(util.YggError) as error:
        clones.assemble("p", "tl1", path)
    assert "object format" in error.value.message
