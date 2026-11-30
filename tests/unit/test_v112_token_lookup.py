"""v1.1.2: the lane check finds inherited tokens without putting token text on any git command line, and checking
many inherited values costs the same git work as checking one."""

import json
import os
import stat
import subprocess
import sys

import pytest

from yggdrasil import lanecheck

# Sample tokens, each built from parts so that no scanner reads this file as holding one.
FIELD = "refresh_" + "token"
VALUE = "rt-" + "abcdefghijklmnopqrstuv"
JWT = "eyJ" + "hbGciOiJSUzI1NiJ9" + "." + "eyJzdWIiOiJ1c2VyLTEyMyJ9" + "." + "c2lnbmF0dXJlLXBhcnQ"
ADDS = "adds a token-shaped string"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


class _NoConfig:
    @staticmethod
    def get(key, default=None):
        return default


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("YGG_SAFETY_ROOT", raising=False)
    monkeypatch.delenv("YGG_PROJECT", raising=False)
    monkeypatch.setattr(lanecheck, "config", _NoConfig)
    monkeypatch.setattr(lanecheck, "denylist", lambda: [])
    monkeypatch.setattr(lanecheck, "_repo_entry", lambda project, repo_: None)
    monkeypatch.setattr(lanecheck, "_packages", lambda project: [])
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {})
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    return path


@pytest.fixture
def argv_log(tmp_path, monkeypatch):
    """A `git` first on PATH that logs each argv (one JSON list per line) and runs the real git."""
    real = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
    folder = tmp_path / "wrapper"
    folder.mkdir()
    log = tmp_path / "git-argv.log"
    wrapper = folder / "git"
    wrapper.write_text("#!" + sys.executable + "\nimport json, os, sys\n"
                       "open(" + repr(str(log)) + ", 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                       "os.execv(" + repr(real) + ", [" + repr(real) + "] + sys.argv[1:])\n")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])
    return log


def _logged(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _auth(values):
    return json.dumps({"tokens": [{FIELD: value, "id": index} for index, value in enumerate(values)]}, indent=2)


def _reordered(values):
    return json.dumps({"tokens": [{"id": index, FIELD: value} for index, value in enumerate(values)][::-1]},
                      indent=1)


def _commit(repo, files):
    for name, text in files.items():
        (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")


def test_a_moved_inherited_token_passes_and_never_reaches_a_git_argv(repo, argv_log):
    _commit(repo, {"auth.json": _auth([VALUE])})
    (repo / "auth.json").write_text(_reordered([VALUE]))
    _git(repo, "add", "-A")
    argv_log.unlink(missing_ok=True)
    assert lanecheck.staged_problems(str(repo)) == []
    logged = _logged(argv_log)
    assert any("grep" in argv for argv in logged)
    assert not any(VALUE in arg for argv in logged for arg in argv)


def test_a_new_jwt_is_refused_and_never_reaches_a_git_argv(repo, argv_log):
    _commit(repo, {"a.txt": "plain\n"})
    (repo / "new.txt").write_text("token " + JWT + "\n")
    _git(repo, "add", "-A")
    argv_log.unlink(missing_ok=True)
    problems = lanecheck.staged_problems(str(repo))
    assert any(ADDS in problem for problem in problems)
    assert not any(JWT in arg for argv in _logged(argv_log) for arg in argv)


def _spy_pattern_files(monkeypatch, exit_code=None):
    """Record each `-f` pattern file: its mode, its folder's mode and owner, and its text. With `exit_code`,
    the grep is not run and returns that code instead."""
    seen = []
    real = lanecheck._git

    def spy(*args, **kwargs):
        if "grep" in args and "-f" in args:
            path = args[args.index("-f") + 1]
            folder = os.lstat(os.path.dirname(path))
            seen.append({"path": path, "mode": stat.S_IMODE(os.lstat(path).st_mode),
                         "folder_mode": stat.S_IMODE(folder.st_mode), "owner": folder.st_uid,
                         "text": open(path).read()})
            if exit_code is not None:
                return subprocess.CompletedProcess(args, exit_code, "", "fatal: grep broke")
        return real(*args, **kwargs)
    monkeypatch.setattr(lanecheck, "_git", spy)
    return seen


def test_the_pattern_file_is_private_and_removed(repo, monkeypatch):
    _commit(repo, {"auth.json": _auth([VALUE])})
    seen = _spy_pattern_files(monkeypatch)
    head = _git(repo, "rev-parse", "HEAD")
    present = lanecheck.parents_hold(str(repo), [head])
    assert present(VALUE, True) is True
    [record] = seen
    assert (record["mode"], record["folder_mode"], record["owner"]) == (0o600, 0o700, os.getuid())
    assert record["text"] == VALUE + "\n"
    assert not os.path.exists(record["path"]) and not os.path.exists(os.path.dirname(record["path"]))


def test_the_pattern_file_is_removed_after_a_refusal(repo, monkeypatch):
    _commit(repo, {"a.txt": "plain\n"})
    (repo / "new.json").write_text('{"' + FIELD + '": "' + VALUE + '"}\n')
    _git(repo, "add", "-A")
    seen = _spy_pattern_files(monkeypatch)
    assert any(ADDS in problem for problem in lanecheck.staged_problems(str(repo)))
    assert seen and not any(os.path.exists(os.path.dirname(record["path"])) for record in seen)


def test_a_failed_grep_gives_no_inherited_exemption_and_leaves_no_file(repo, monkeypatch):
    _commit(repo, {"auth.json": _auth([VALUE])})
    (repo / "auth.json").write_text(_reordered([VALUE]))
    _git(repo, "add", "-A")
    seen = _spy_pattern_files(monkeypatch, exit_code=2)
    assert lanecheck._guarded(lambda: lanecheck.staged_problems(str(repo))) == 1
    with pytest.raises(lanecheck.CheckError) as error:
        lanecheck.staged_problems(str(repo))
    assert "git grep failed" in str(error.value) and VALUE not in str(error.value)
    assert seen and not any(os.path.exists(os.path.dirname(record["path"])) for record in seen)


def test_the_push_guards_range_check_fails_closed_when_grep_fails(repo, monkeypatch):
    _commit(repo, {"auth.json": _auth([VALUE])})
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, {"auth.json": _reordered([VALUE])})
    seen = _spy_pattern_files(monkeypatch, exit_code=2)
    with pytest.raises(lanecheck.CheckError):
        lanecheck.range_problems(str(repo), base, _git(repo, "rev-parse", "HEAD"))
    assert seen and not any(os.path.exists(os.path.dirname(record["path"])) for record in seen)


def test_the_pattern_file_is_created_exclusively_and_without_following_links(monkeypatch):
    flags = []
    real = os.open

    def recording(path, flag, *rest):
        flags.append(flag)
        return real(path, flag, *rest)
    monkeypatch.setattr(lanecheck.os, "open", recording)
    with lanecheck._pattern_file({VALUE}) as path:
        assert open(path).read() == VALUE + "\n"
    [flag] = flags
    assert flag & os.O_EXCL and flag & os.O_CREAT and flag & os.O_NOFOLLOW


@pytest.mark.parametrize("broken", ["open", "write"])
def test_a_creation_or_write_failure_is_a_check_error_and_removes_the_folder(monkeypatch, tmp_path, broken):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", None)
    if broken == "open":
        def refuse(*args, **kwargs):
            raise FileExistsError(17, "File exists")
        monkeypatch.setattr(lanecheck.os, "open", refuse)
    else:
        real = os.fdopen

        class Broken:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.handle.close()

            def fileno(self):
                return self.handle.fileno()

            def write(self, text):
                raise OSError(28, "No space left on device")
        monkeypatch.setattr(lanecheck.os, "fdopen", lambda *args, **kwargs: Broken(real(*args, **kwargs)))
    with pytest.raises(lanecheck.CheckError) as error:
        with lanecheck._pattern_file({VALUE}):
            pass
    assert VALUE not in str(error.value)
    assert [entry for entry in tmp_path.iterdir() if entry.name.startswith("ygg-token-search-")] == []


def test_a_hundred_values_in_one_parent_blob_are_parsed_once(repo, monkeypatch):
    values = [VALUE + "-" + str(index) for index in range(100)]
    _commit(repo, {"auth.json": _auth(values)})
    (repo / "auth.json").write_text(_reordered(values))
    _git(repo, "add", "-A")
    parsed = []
    real = lanecheck._parse_blob
    monkeypatch.setattr(lanecheck, "_parse_blob", lambda data: parsed.append(data) or real(data))
    assert lanecheck.staged_problems(str(repo)) == []
    assert len(parsed) == 1 and all(value.encode() in parsed[0] for value in values)


def test_each_of_several_parent_blobs_is_parsed_once(repo, monkeypatch):
    first = [VALUE + "-a" + str(index) for index in range(20)]
    second = [VALUE + "-b" + str(index) for index in range(20)]
    _commit(repo, {"auth.json": _auth(first), "other.json": _auth(second)})
    (repo / "auth.json").write_text(_reordered(first))
    (repo / "other.json").write_text(_reordered(second))
    _git(repo, "add", "-A")
    parsed = []
    real = lanecheck._parse_blob
    monkeypatch.setattr(lanecheck, "_parse_blob", lambda data: parsed.append(data) or real(data))
    assert lanecheck.staged_problems(str(repo)) == []
    assert len(parsed) == 2


@pytest.mark.parametrize("count", [1, 100])
def test_reordering_n_inherited_values_runs_one_grep_and_one_batch_read(repo, argv_log, count):
    values = [VALUE + "-" + str(index) for index in range(count)]
    _commit(repo, {"auth.json": _auth(values)})
    (repo / "auth.json").write_text(_reordered(values))
    _git(repo, "add", "-A")
    argv_log.unlink(missing_ok=True)
    assert lanecheck.staged_problems(str(repo)) == []
    logged = _logged(argv_log)
    assert len([argv for argv in logged if "grep" in argv]) == 1
    assert len([argv for argv in logged if "cat-file" in argv and "--batch" in argv]) == 1


def test_one_and_a_hundred_values_cost_the_same_git_processes(repo, argv_log, tmp_path):
    def run(values, folder):
        folder.mkdir()
        _git(folder, "init", "-q", "-b", "main")
        _commit(folder, {"auth.json": _auth(values)})
        (folder / "auth.json").write_text(_reordered(values))
        _git(folder, "add", "-A")
        argv_log.unlink(missing_ok=True)
        assert lanecheck.staged_problems(str(folder)) == []
        return [argv for argv in _logged(argv_log)]
    run([VALUE], tmp_path / "warm")  # the first check in a process reads Yggdrasil's own git setup once
    one = run([VALUE], tmp_path / "one")
    many = run([VALUE + "-" + str(index) for index in range(100)], tmp_path / "many")
    assert len(one) == len(many)


def test_a_value_held_only_as_loose_text_is_still_refused_inside_a_field(repo):
    _commit(repo, {"notes.txt": "loose " + VALUE + "\n"})
    (repo / "auth.json").write_text(_auth([VALUE]))
    _git(repo, "add", "-A")
    assert any(ADDS in problem for problem in lanecheck.staged_problems(str(repo)))


def test_a_name_with_a_line_break_is_read_on_its_own(repo):
    _commit(repo, {"odd\nname.json": _auth([VALUE])})
    (repo / "auth.json").write_text(_reordered([VALUE]))
    _git(repo, "add", "-A")
    assert lanecheck.staged_problems(str(repo)) == []


# ---------------------------------------------------------------- a pattern file that stays fails the check

def _unlink_fails(monkeypatch, error):
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if os.path.basename(str(path)) == lanecheck.PATTERN_FILE:
            raise error
        return real(path, *args, **kwargs)
    monkeypatch.setattr(lanecheck.os, "unlink", unlink)
    return real


def test_a_pattern_file_that_cannot_be_removed_is_a_check_error_without_its_contents(monkeypatch):
    real = _unlink_fails(monkeypatch, PermissionError(13, "Permission denied"))
    seen = []
    with pytest.raises(lanecheck.CheckError) as error:
        with lanecheck._pattern_file({VALUE}) as path:
            seen.append(path)
    [path] = seen
    try:
        assert "cannot remove the token search pattern file" in str(error.value) and path in str(error.value)
        assert VALUE not in str(error.value)
        assert os.path.exists(path)
    finally:
        real(path)
        os.rmdir(os.path.dirname(path))


def _inspection_fails(monkeypatch, error):
    real = os.lstat

    def lstat(path, *args, **kwargs):
        if os.path.basename(str(path)) == lanecheck.PATTERN_FILE:
            raise error
        return real(path, *args, **kwargs)
    monkeypatch.setattr(lanecheck.os, "lstat", lstat)


def test_a_failed_unlink_and_a_failed_inspection_are_a_check_error_without_its_contents(monkeypatch):
    real = _unlink_fails(monkeypatch, PermissionError(13, "Permission denied"))
    _inspection_fails(monkeypatch, PermissionError(13, "Permission denied"))
    seen = []
    with pytest.raises(lanecheck.CheckError) as error:
        with lanecheck._pattern_file({VALUE}) as path:
            seen.append(path)
    [path] = seen
    try:
        assert "cannot remove the token search pattern file" in str(error.value) and path in str(error.value)
        assert VALUE not in str(error.value)
    finally:
        real(path)
        os.rmdir(os.path.dirname(path))


def test_a_failed_unlink_whose_file_is_confirmed_gone_is_no_error(monkeypatch):
    _unlink_fails(monkeypatch, PermissionError(13, "Permission denied"))
    with lanecheck._pattern_file({VALUE}) as path:
        os.remove(path)
    assert not os.path.exists(os.path.dirname(path))


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_a_pattern_folder_that_loses_search_permission_fails_the_check(monkeypatch):
    """The QA fault on the real filesystem: the folder loses its search bit while the file is in use, so the
    unlink fails and the follow-up inspection cannot see whether the file is there."""
    seen = []
    with pytest.raises(lanecheck.CheckError) as error:
        with lanecheck._pattern_file({VALUE}) as path:
            seen.append(path)
            os.chmod(os.path.dirname(path), 0o600)
    [path] = seen
    folder = os.path.dirname(path)
    try:
        assert path in str(error.value) and VALUE not in str(error.value)
    finally:
        os.chmod(folder, 0o700)
        os.unlink(path)
        os.rmdir(folder)


def test_the_lane_check_fails_closed_when_the_pattern_file_cannot_be_inspected(repo, monkeypatch):
    _commit(repo, {"auth.json": _auth([VALUE])})
    (repo / "auth.json").write_text(_reordered([VALUE]))
    _git(repo, "add", "-A")
    real = _unlink_fails(monkeypatch, PermissionError(13, "Permission denied"))
    _inspection_fails(monkeypatch, PermissionError(13, "Permission denied"))
    seen = _spy_pattern_files(monkeypatch)
    try:
        assert lanecheck._guarded(lambda: lanecheck.staged_problems(str(repo))) == 1
    finally:
        for record in seen:
            if os.path.exists(record["path"]):
                real(record["path"])
                os.rmdir(os.path.dirname(record["path"]))


def test_a_pattern_file_already_gone_is_no_error(monkeypatch):
    _unlink_fails(monkeypatch, FileNotFoundError(2, "No such file or directory"))
    with lanecheck._pattern_file({VALUE}) as path:
        os.remove(path)
    assert not os.path.exists(os.path.dirname(path))


def test_the_lane_check_fails_closed_when_the_pattern_file_stays(repo, monkeypatch):
    _commit(repo, {"auth.json": _auth([VALUE])})
    (repo / "auth.json").write_text(_reordered([VALUE]))
    _git(repo, "add", "-A")
    assert not any(ADDS in problem for problem in lanecheck.staged_problems(str(repo)))  # exempt as inherited
    real = _unlink_fails(monkeypatch, PermissionError(13, "Permission denied"))
    seen = _spy_pattern_files(monkeypatch)
    try:
        assert lanecheck._guarded(lambda: lanecheck.staged_problems(str(repo))) == 1
    finally:
        for record in seen:
            if os.path.exists(record["path"]):
                real(record["path"])
                os.rmdir(os.path.dirname(record["path"]))


# ---------------------------------------------------------------- the blob header is read strictly (n1)

SHA = "a" * 40


def _batch(monkeypatch, output):
    monkeypatch.setattr(lanecheck, "_git", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, output, b""))


def test_a_well_formed_batch_entry_is_parsed(monkeypatch):
    blobs = {}
    _batch(monkeypatch, (SHA + " blob 5\n").encode() + b"hello\n")
    lanecheck._read_blobs("/r", ["c:auth.json"], blobs, False)
    assert blobs["c:auth.json"][0] == b"hello"


@pytest.mark.parametrize("size", ["+5", "5_0", "-1", "٥", "50"])
def test_a_size_that_is_not_plain_ascii_digits_or_overruns_is_a_check_error(monkeypatch, size):
    _batch(monkeypatch, (SHA + " blob " + size + "\n").encode() + b"hello\n")
    with pytest.raises(lanecheck.CheckError):
        lanecheck._read_blobs("/r", ["c:auth.json"], {}, False)


# ---------------------------------------------------------------- parent reads counted through stdin (AC-06 note)

def _read_names(monkeypatch):
    """Every parent file name (`<commit>:<path>`) the check asks git for: `cat-file --batch` names arrive on
    stdin, which an argv counter cannot see, and `cat-file blob` names on the argv. A staged blob, read by its id
    alone, is not a parent file."""
    names = []
    real = lanecheck._git

    def spy(*args, **kwargs):
        if "cat-file" in args and "--batch" in args:
            names.extend(line for line in (kwargs.get("stdin") or b"").decode().split("\n") if line)
        elif "cat-file" in args and "blob" in args:
            names.append(args[-1])
        return real(*args, **kwargs)
    monkeypatch.setattr(lanecheck, "_git", spy)
    return names


@pytest.mark.parametrize("count", [1, 100])
def test_each_parent_file_is_read_through_git_once(repo, monkeypatch, count):
    values = [VALUE + "-" + str(index) for index in range(count)]
    _commit(repo, {"auth.json": _auth(values), "other.json": _auth([VALUE + "-other"])})
    (repo / "auth.json").write_text(_reordered(values))
    (repo / "other.json").write_text(_reordered([VALUE + "-other"]))
    _git(repo, "add", "-A")
    names = _read_names(monkeypatch)
    assert lanecheck.staged_problems(str(repo)) == []
    names = [name for name in names if ":" in name]
    assert len(names) == len(set(names)) == 2
    assert {name.split(":", 1)[1] for name in names} == {"auth.json", "other.json"}
