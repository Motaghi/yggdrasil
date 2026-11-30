"""v1.1.2: `ygg lane-check` and `ygg push-guard` run in read-only mode, in which every write helper refuses: no
folder made or re-moded, no durable write, no alert, no lock and no git config written. The two
`cli.main` rows run both verbs against a fault fixture that denies and records every write (M2)."""

import builtins
import io
import os
import stat
import tempfile

import pytest

from test_v111_clone_hooks import LANE, _git, tree  # noqa: F401  (shared fixture)

from yggdrasil import lanecheck, state, tracker, util


@pytest.fixture
def read_only(monkeypatch):
    monkeypatch.setattr(util, "_READ_ONLY", True)


def _refused(call):
    with pytest.raises(util.YggError) as caught:
        call()
    assert caught.value.code == util.EXIT_REFUSED
    return str(caught.value)


# ---------------------------------------------------------------- the state root

def test_a_missing_state_root_is_refused_and_not_made(tmp_path, monkeypatch, read_only):
    root = tmp_path / "state"
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    assert "does not exist" in _refused(util.state_root)
    assert not os.path.lexists(root)


@pytest.mark.parametrize("mode", [0o720, 0o702, 0o777])
def test_a_state_root_others_can_write_is_refused_and_left_as_it_is(tmp_path, monkeypatch, read_only, mode):
    root = tmp_path / "state"
    root.mkdir()
    root.chmod(mode)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    try:
        assert "writable by group or others" in _refused(util.state_root)
        assert stat.S_IMODE(root.stat().st_mode) == mode
    finally:
        root.chmod(0o700)


def test_a_private_state_root_is_read_without_a_chmod(tmp_path, monkeypatch, read_only):
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    monkeypatch.setattr(util.os, "chmod", lambda *args, **kwargs: pytest.fail("chmod in read-only mode"))
    assert util.state_root() == root


def test_the_linear_cache_root_is_refused_without_a_folder(tmp_path, monkeypatch, read_only):
    from yggdrasil.linear import adapter
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    _refused(adapter.cache_root)
    assert not os.path.lexists(tmp_path / "state")


# ---------------------------------------------------------------- every write helper refuses

def test_durable_writes_appends_folders_and_locks_refuse(tmp_path, read_only):
    _refused(lambda: util.atomic_write(tmp_path / "f", "x"))
    _refused(lambda: util.append_line(tmp_path / "log.jsonl", {"a": 1}))
    _refused(lambda: util.ensure_dir(tmp_path / "new" / "folder"))
    with pytest.raises(util.YggError):
        with util.locked():
            pytest.fail("a lock was taken in read-only mode")
    assert sorted(os.listdir(tmp_path)) == []


def test_an_existing_folder_needs_no_write(tmp_path, read_only):
    assert util.ensure_dir(tmp_path) == tmp_path


def test_an_alert_is_not_written(tmp_path, monkeypatch, read_only):
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    entry = state.alert("ygg-tracker-corrupt", "corrupt tracker record x", path="x")
    assert entry["kind"] == "ygg-tracker-corrupt"
    assert os.listdir(root) == []


def test_a_corrupt_record_is_refused_without_an_alert(tmp_path, monkeypatch, read_only):
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    error = tracker.corrupt(tmp_path / "record.json", "bad json")
    assert "corrupt tracker record" in str(error)
    assert os.listdir(root) == []


def test_git_runs_write_free_and_never_writes_the_global_config(tmp_path, monkeypatch, read_only):
    monkeypatch.delenv("YGG_RELAY", raising=False)
    monkeypatch.setattr(util, "_WRITE_FREE", {})
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    assert util.is_write_free()
    assert util.git_env()["GIT_CONFIG_GLOBAL"] == os.devnull
    assert os.listdir(root) == []


def test_without_read_only_mode_the_writes_go_ahead(tmp_path, monkeypatch):
    monkeypatch.setattr(util, "_READ_ONLY", False)
    monkeypatch.delenv("YGG_RELAY", raising=False)
    monkeypatch.setattr(util, "_WRITE_FREE", {})
    util.atomic_write(tmp_path / "f", "x")
    assert (tmp_path / "f").read_text() == "x" and not util.is_write_free()


# ---------------------------------------------------------------- cli.main against denied writes (M2)

class _Denied:
    """Every write, lock, folder or mode change outside the token search's private pattern folder is recorded
    and fails with EACCES, deterministically.

    The one exception is the signed spec's own: the token-pattern file's folder. Inside the sandbox the sync
    re-merge writes nothing, temporary folders included. AC-34's no-write rule
    covers the tracker, the state root, approvals, alerts, locks, git config and the checked repository."""

    def __init__(self, monkeypatch):
        self.attempts = []
        scratch = tuple(os.path.join(os.path.realpath(tempfile.gettempdir()), prefix)
                        for prefix in ("ygg-token-search-",))
        real_open, real_mkdir = builtins.open, os.mkdir

        def ours(path):
            return os.path.realpath(str(path)).startswith(scratch)

        def deny(what):
            def denied(*args, **kwargs):
                self.attempts.append((what, str(args[0]) if args else ""))
                raise PermissionError(13, "denied by the fault fixture")
            return denied

        def mkdir(path, *args, **kwargs):
            if ours(path):
                return real_mkdir(path, *args, **kwargs)
            return deny("mkdir")(path)

        def opener(file, mode="r", *args, **kwargs):
            if isinstance(file, (str, bytes, os.PathLike)) and any(c in mode for c in "wax+") and not ours(file):
                return deny("open " + mode)(file)
            return real_open(file, mode, *args, **kwargs)

        writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

        def low_open(path, flags, *args, **kwargs):
            if flags & writing and not ours(path):
                return deny("os.open")(path)
            return real_os_open(path, flags, *args, **kwargs)

        def guarded(name):
            real = getattr(os, name)

            def call(path, *args, **kwargs):
                if ours(path) and all(ours(other) for other in args if isinstance(other, (str, os.PathLike))):
                    return real(path, *args, **kwargs)
                return deny("os." + name)(path)
            return call
        real_os_open = os.open

        for module, name in ((util, "atomic_write"), (util, "append_line"), (util, "locked"),
                             (util, "trusted_global_config"), (tracker, "write_text"), (tracker, "write_json"),
                             (os, "chmod"), (os, "makedirs")):
            monkeypatch.setattr(module, name, deny(module.__name__ + "." + name))
        monkeypatch.setattr(os, "mkdir", mkdir)
        monkeypatch.setattr(builtins, "open", opener)
        monkeypatch.setattr(os, "open", low_open)
        for name in ("link", "symlink", "rename", "replace", "unlink", "rmdir"):
            monkeypatch.setattr(os, name, guarded(name))


@pytest.fixture
def lane_env(tree, monkeypatch):
    user_home = tree["tmp"] / "user-home"  # never the real home or the user's own config
    user_home.mkdir(exist_ok=True)
    (user_home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@t\n")
    config_file = tree["tmp"] / "config.yaml"
    config_file.write_text("tracker: files\n")
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("YGG_CONFIG", str(config_file))
    from yggdrasil import config
    for cached in (config.effective, config.file_layers, config.profile):
        cached.cache_clear()
    monkeypatch.setenv("YGG_NODE", "pm1tl1")
    monkeypatch.setenv("YGG_PROJECT", "alpha-p1")
    monkeypatch.delenv("YGG_ACTIVATION", raising=False)
    monkeypatch.chdir(tree["clone"])
    monkeypatch.setattr(lanecheck, "_packages", lambda project: [])
    yield tree
    for cached in (config.effective, config.file_layers, config.profile):
        cached.cache_clear()


@pytest.mark.parametrize("text, code", [("plain text\n", 0), ("sk-ant-" + "a" * 20 + "\n", 1)])
def test_cli_lane_check_pre_commit_writes_nothing(lane_env, monkeypatch, capsys, text, code):
    from yggdrasil import cli
    tree = lane_env
    (tree["clone"] / "a.txt").write_text(text)
    _git(tree["clone"], "add", "a.txt")
    denied = _Denied(monkeypatch)
    assert cli.main(["lane-check", "pre-commit"]) == code
    assert denied.attempts == []
    if code:
        assert "secret-shaped" in capsys.readouterr().err


def test_cli_push_guard_writes_nothing(lane_env, monkeypatch, capsys):
    from yggdrasil import cli
    tree = lane_env
    head = _git(tree["clone"], "rev-parse", "HEAD")
    monkeypatch.setattr("sys.stdin", io.StringIO("refs/heads/" + LANE + " " + head + " refs/heads/" + LANE +
                                                 " " + "0" * 40 + "\n"))
    denied = _Denied(monkeypatch)
    code = cli.main(["push-guard", str(tree["clone"]), "origin", str(tree["home"])])
    assert denied.attempts == []
    assert code in (0, util.EXIT_GUARD), capsys.readouterr().err


def test_cli_lane_check_on_a_corrupt_tracker_record_writes_no_alert(lane_env, monkeypatch, capsys):
    """Resolving the approved repo reads a corrupt `project.json`, whose alert a reader must not write; the check
    still fails or passes on its own evidence."""
    from yggdrasil import cli
    tree = lane_env
    record = tree["tmp"] / "files" / "projects" / "alpha-p1" / "project.json"
    record.parent.mkdir(parents=True)
    record.write_text("[]")
    (tree["clone"] / "a.txt").write_text("plain text\n")
    _git(tree["clone"], "add", "a.txt")
    denied = _Denied(monkeypatch)
    cli.main(["lane-check", "pre-commit"])
    assert denied.attempts == []
    assert not (tree["state"] / "alerts.jsonl").exists()


def _alias(tree, action):
    """The retained `ygg hook` lane aliases, run with no relay marker or write-free switch in the process."""
    if action == "lane-pre-commit":
        return ["hook", "lane-pre-commit"]
    message = tree["tmp"] / "COMMIT_EDITMSG"
    message.write_text("Add a.txt\n")
    return ["hook", "lane-commit-msg", str(message)]


@pytest.mark.parametrize("action", ["lane-pre-commit", "lane-commit-msg"])
def test_cli_hook_lane_aliases_switch_on_read_only_mode_and_write_nothing(lane_env, monkeypatch, capsys, action):
    from yggdrasil import cli
    tree = lane_env
    monkeypatch.delenv("YGG_RELAY", raising=False)
    (tree["clone"] / "a.txt").write_text("plain text\n")
    _git(tree["clone"], "add", "a.txt")
    argv = _alias(tree, action)
    assert not util.is_write_free()
    denied = _Denied(monkeypatch)
    assert cli.main(argv) == 0
    assert capsys.readouterr().err == ""
    assert denied.attempts == []
    assert util._READ_ONLY and "YGG_RELAY" not in os.environ


def _relay(tree, monkeypatch):
    """A Codex session's relay marker, naming a relay folder whose request folder stays empty."""
    relay = tree["tmp"] / "relay"
    for name in ("in", "taken", "out", "withdrawn", "files", "tmp"):
        (relay / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("YGG_RELAY", str(relay))
    monkeypatch.delenv("YGG_VIA_RELAY", raising=False)
    return relay


@pytest.mark.parametrize("action", ["lane-pre-commit", "lane-commit-msg"])
def test_cli_hook_lane_aliases_in_a_codex_session_run_locally_and_write_nothing(lane_env, monkeypatch, capsys,
                                                                                 action):
    """With the relay marker set, the two aliases are classified as local readers before the relay-client
    decision, so no request is published and the check runs here, writing nothing."""
    from yggdrasil import cli, relay as relay_module
    tree = lane_env
    relay = _relay(tree, monkeypatch)
    (tree["clone"] / "a.txt").write_text("plain text\n")
    _git(tree["clone"], "add", "a.txt")
    argv = _alias(tree, action)
    assert relay_module.client_wanted(argv) is False
    monkeypatch.setattr(relay_module, "client_main", lambda argv: pytest.fail("the alias was sent to the relay"))
    before = sorted(str(path.relative_to(relay)) for path in relay.rglob("*"))
    denied = _Denied(monkeypatch)
    assert cli.main(argv) == 0
    assert capsys.readouterr().err == ""
    assert denied.attempts == []
    assert sorted(str(path.relative_to(relay)) for path in relay.rglob("*")) == before
    assert list((relay / "in").iterdir()) == []


def test_other_hook_actions_keep_their_relay_policy(monkeypatch, tmp_path):
    from yggdrasil import relay
    monkeypatch.setenv("YGG_RELAY", str(tmp_path))
    monkeypatch.delenv("YGG_VIA_RELAY", raising=False)
    assert relay.client_wanted(["hook", "pretool"]) is True
    assert relay.client_wanted(["hook"]) is True
    assert not relay.is_relayable(["hook", "lane-pre-commit"])


@pytest.mark.parametrize("action", ["lane-pre-commit", "lane-commit-msg"])
@pytest.mark.parametrize("marker", [False, True], ids=["no-relay", "relay"])
def test_cli_hook_lane_aliases_on_a_corrupt_tracker_record_write_no_alert(lane_env, monkeypatch, capsys, action,
                                                                         marker):
    from yggdrasil import cli
    tree = lane_env
    monkeypatch.delenv("YGG_RELAY", raising=False)
    relay = _relay(tree, monkeypatch) if marker else None
    record = tree["tmp"] / "files" / "projects" / "alpha-p1" / "project.json"
    record.parent.mkdir(parents=True)
    record.write_text("[]")
    (tree["clone"] / "a.txt").write_text("plain text\n")
    _git(tree["clone"], "add", "a.txt")
    argv = _alias(tree, action)
    denied = _Denied(monkeypatch)
    cli.main(argv)
    assert denied.attempts == []
    assert not (tree["state"] / "alerts.jsonl").exists()
    assert relay is None or list((relay / "in").iterdir()) == []
