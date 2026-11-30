"""An unreadable config or profile file is an error that names it; a missing one is still no config (v1.1.2, AC-16)."""

import os

import pytest
from test_fixes_02 import clear_caches, world  # noqa: F401  (shared fixture)

from yggdrasil import util

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")


@pytest.fixture
def locked(world):
    path = world / "locked.yaml"
    path.write_text("tracker: files\n")
    path.chmod(0)
    yield path
    path.chmod(0o600)


@pytest.mark.parametrize("variable", ["YGG_CONFIG", "YGG_PROFILE"])
def test_an_unreadable_file_is_a_broken_file_error(world, locked, monkeypatch, capsys, variable):
    from yggdrasil import cli
    monkeypatch.setenv(variable, str(locked))
    clear_caches()
    assert cli.main(["status"]) == util.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(str(locked) + ": cannot be read")


def test_the_loader_raises_broken_file_error(world, locked):
    from yggdrasil import config
    with pytest.raises(config.BrokenFileError) as caught:
        config._load_strict(locked)
    assert caught.value.problem == "cannot be read"


def test_stop_gives_the_fix_the_file_next_step(world, locked, monkeypatch, capsys):
    from yggdrasil import cli
    monkeypatch.setenv("YGG_CONFIG", str(locked))
    clear_caches()
    assert cli.main(["stop"]) == util.EXIT_USAGE
    assert "fix the file and run the command again." in capsys.readouterr().err


def test_a_missing_config_file_is_still_no_config(world, monkeypatch, capsys):
    from yggdrasil import cli
    monkeypatch.setenv("YGG_CONFIG", str(world / "missing.yaml"))
    clear_caches()
    assert cli.main(["status"]) == 0
    assert "cannot be read" not in capsys.readouterr().err


def _snapshot(root):
    """Every file under the state root and the tracker, with its bytes."""
    found = {}
    for top in ("state", "tracker"):
        for dirpath, _, files in os.walk(root / top):
            for name in files:
                path = os.path.join(dirpath, name)
                with open(path, "rb") as handle:
                    found[path] = handle.read()
    return found


def _unreadable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("tracker: files\n")
    path.chmod(0)
    return path


@pytest.mark.parametrize("where", ["local", "home"])
def test_a_discovered_config_that_cannot_be_read_stops_status_and_changes_nothing(world, monkeypatch, capsys, where):
    from pathlib import Path
    from yggdrasil import cli
    monkeypatch.delenv("YGG_CONFIG")
    folder = world / "fresh"
    folder.mkdir()
    monkeypatch.chdir(folder)
    path = _unreadable(folder / "yggdrasil.yaml" if where == "local" else
                       Path(os.environ["HOME"]) / ".config" / "yggdrasil" / "config.yaml")
    clear_caches()
    before = _snapshot(world)
    try:
        assert cli.main(["status"]) == util.EXIT_USAGE
        assert capsys.readouterr().err.startswith(str(path.resolve()) + ": cannot be read")
        assert _snapshot(world) == before
    finally:
        path.chmod(0o600)


def test_an_unreadable_profile_stops_a_launch_before_any_run(world, locked, monkeypatch, capsys):
    from yggdrasil import cli
    monkeypatch.setenv("YGG_PROFILE", str(locked))
    clear_caches()
    before = _snapshot(world)
    assert cli.main(["launch", "tl1"]) == util.EXIT_USAGE
    assert capsys.readouterr().err.startswith(str(locked) + ": cannot be read")
    assert not (world / "agent.log").exists()
    assert _snapshot(world) == before


def test_no_config_file_anywhere_keeps_the_fallback(world, monkeypatch):
    from yggdrasil import cli
    monkeypatch.delenv("YGG_CONFIG")
    folder = world / "fresh"
    folder.mkdir()
    monkeypatch.chdir(folder)
    clear_caches()
    assert cli.main(["status"]) == 0


def test_a_home_config_in_a_folder_that_cant_be_searched_stops_status(world, monkeypatch, capsys):
    """Rework 1, B03: the candidate's stat fails, so whether it exists can't be established; never skipped."""
    from pathlib import Path
    from yggdrasil import cli
    monkeypatch.delenv("YGG_CONFIG")
    folder = world / "fresh"
    folder.mkdir()
    monkeypatch.chdir(folder)
    path = Path(os.environ["HOME"]) / ".config" / "yggdrasil" / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("tracker: files\n")
    path.parent.chmod(0o600)  # readable listing, no search: stat of the file inside fails
    clear_caches()
    before = _snapshot(world)
    try:
        assert cli.main(["status"]) == util.EXIT_USAGE
        assert capsys.readouterr().err.startswith(str(path) + ": cannot be read")
        assert _snapshot(world) == before
    finally:
        path.parent.chmod(0o700)


@pytest.mark.parametrize("where", ["local", "home"])
def test_a_candidate_whose_stat_fails_is_a_broken_file_error(world, monkeypatch, where):
    from pathlib import Path
    from yggdrasil import config
    monkeypatch.delenv("YGG_CONFIG")
    folder = world / "fresh"
    folder.mkdir()
    monkeypatch.chdir(folder)
    target = (Path.cwd() / "yggdrasil.yaml") if where == "local" else \
        Path.home() / ".config" / "yggdrasil" / "config.yaml"
    real = os.stat

    def stat(path, *args, **kwargs):
        if Path(path) == target:
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)
    monkeypatch.setattr(config.os, "stat", stat)
    with pytest.raises(config.BrokenFileError) as caught:
        config.user_config_path()
    assert caught.value.problem == "cannot be read" and caught.value.message.startswith(str(target) + ":")


def test_a_missing_candidate_or_a_folder_in_its_place_is_still_skipped(world, monkeypatch):
    from yggdrasil import config
    monkeypatch.delenv("YGG_CONFIG")
    folder = world / "fresh"
    folder.mkdir()
    monkeypatch.chdir(folder)
    (folder / "yggdrasil.yaml").mkdir()
    assert config._discovered(folder / "yggdrasil.yaml") is False
    assert config._discovered(folder / "absent.yaml") is False
    assert config._discovered(folder / "absent" / "config.yaml") is False
