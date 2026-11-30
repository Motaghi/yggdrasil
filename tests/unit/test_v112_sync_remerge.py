"""v1.1.2: a recorded sync merge is judged against the re-merge of its two parents. Inside the sandbox (a reader
in read-only mode: the lane check, the push guard and the hook aliases) the check writes nothing at all, no
object, ref or folder, temporary folders included. It reads listings only and runs no file merge, so a path both
sides changed, among the other cases listings can't settle, is refused with the condition named. On the host the
re-merge writes into a private temporary object folder, so no new object or ref reaches the checked repository;
the folder is removed afterwards, and a failure to make or remove it fails the check."""

import io
import os
import shutil
import stat
import subprocess
import tempfile

import pytest
from test_v111_token_rule_followups import ADDS, LANE, OTHER_JWT, _commit, _git, repo  # noqa: F401  (shared fixture)
from test_v112_read_only import _Denied

from yggdrasil import gitops, lanecheck, util


@pytest.fixture(autouse=True)
def _no_background_maintenance(request):
    """Newer git starts its auto maintenance in the background after a commit, and its lock files would race
    the `.git` snapshots these tests compare; the test repository turns it off."""
    if "repo" in request.fixturenames:
        path = request.getfixturevalue("repo")
        _git(path, "config", "maintenance.auto", "false")
        _git(path, "config", "gc.auto", "0")

def _refused(sync, condition):
    return [sync[:12] + ": this sync can't be checked inside the sandbox (" + condition + "); it is checked again "
            "when the work is received"]


def _plumb(repo, *args, stdin=None, index=None):
    environment = dict(os.environ, GIT_INDEX_FILE=str(index)) if index else None
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          input=stdin, capture_output=True, text=True, check=True, env=environment).stdout.strip()


def _sync(repo, monkeypatch, extra):
    """A lane, a main commit, and a recorded sync merge of the two whose tree is the lane's plus main's file plus
    `extra`. Built with plumbing, so the pure merge result is stored only when `extra` is empty."""
    base = _commit(repo, "L0", {"README.md": "x\n"})
    _git(repo, "checkout", "-q", "-b", LANE)
    lane = _commit(repo, "lane work", {"lane.txt": "lane\n"})
    _git(repo, "checkout", "-q", "main")
    main = _commit(repo, "main", {"main.txt": "m\n"})
    _git(repo, "checkout", "-q", LANE)
    index = repo.parent / "sync-index"
    _plumb(repo, "read-tree", lane, index=index)
    _plumb(repo, "update-index", "--add", "--cacheinfo", "100644," + _git(repo, "rev-parse", "main:main.txt") +
           ",main.txt", index=index)
    for name, text in extra.items():
        blob = _plumb(repo, "hash-object", "-w", "--stdin", stdin=text)
        _plumb(repo, "update-index", "--add", "--cacheinfo", "100644," + blob + "," + name, index=index)
    tree = _plumb(repo, "write-tree", index=index)
    sync = _plumb(repo, "commit-tree", tree, "-p", lane, "-p", main, "-m", "sync")
    _git(repo, "update-ref", "refs/heads/" + LANE, sync)
    _git(repo, "reset", "-q", "--hard", sync)
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {sync: {"lane": "pm1tl1", "main": main}})
    return base, lane, main, sync


def _pure_tree(repo, tmp_path, lane, main):
    """The pure merge result's id, computed with a throwaway object folder of the test's own."""
    scratch = tmp_path / "probe-objects"
    scratch.mkdir()
    environment = dict(os.environ, GIT_OBJECT_DIRECTORY=str(scratch),
                       GIT_ALTERNATE_OBJECT_DIRECTORIES=str(repo / ".git" / "objects"))
    found = subprocess.run(["git", "-C", str(repo), "merge-tree", "--write-tree", lane, main], capture_output=True,
                           text=True, check=True, env=environment)
    shutil.rmtree(scratch)
    return found.stdout.split("\n", 1)[0].strip()


def _stored(repo, name):
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", name], capture_output=True).returncode == 0


def _snapshot(repo):
    """The host route: every entry of the repository's object store with its size, so a new object file shows.
    Time stamps are left out: Git may refresh the time stamp of an object the repository already holds, which
    adds no object and changes no content."""
    objects = repo / ".git" / "objects"
    return sorted((str(path.relative_to(objects)), path.is_dir(), 0 if path.is_dir() else path.stat().st_size)
                  for path in objects.rglob("*"))


def _strict(repo):
    """The sandbox route: every entry under the repository's `.git` with its kind, size, content and
    modification time, so any write shows, a refreshed object time stamp included."""
    return _tree_snapshot(repo / ".git")


def _tree_snapshot(root):
    found = []
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        content = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        found.append((str(path.relative_to(root)), stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns,
                      content))
    return found


def _made_folders(monkeypatch):
    """The name of every folder made while the check runs, through any of Python's folder calls, with the
    reader's read-only mode on, as `ygg push-guard` and `ygg lane-check` turn it on."""
    monkeypatch.setattr(util, "_READ_ONLY", True)
    made = []
    real_mkdtemp, real_mkdir, real_makedirs = tempfile.mkdtemp, os.mkdir, os.makedirs

    def mkdtemp(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        made.append(os.path.basename(path))
        return path

    def mkdir(path, *args, **kwargs):
        made.append(os.path.basename(str(path)))
        return real_mkdir(path, *args, **kwargs)

    def makedirs(path, *args, **kwargs):
        made.append(os.path.basename(str(path)))
        return real_makedirs(path, *args, **kwargs)
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "makedirs", makedirs)
    return made


def _pattern_folders_only(made):
    """The token search's pattern folder is the signed spec's own; the sync check adds no folder of its own."""
    return all(name.startswith("ygg-token-search-") for name in made)


# ---------------------------------------------------------------- on the host: the private-folder re-merge

SMUGGLED = {"smuggled.txt": OTHER_JWT + "\n"}


def test_an_amended_sync_with_its_merge_result_absent_is_judged_without_writing_the_repo(repo, monkeypatch,
                                                                                        tmp_path):
    base, lane, main, sync = _sync(repo, monkeypatch, SMUGGLED)
    pure = _pure_tree(repo, tmp_path, lane, main)
    assert not _stored(repo, pure)  # the computed merge result is not in the repository
    before = _snapshot(repo)
    assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": smuggled.txt: line 1 " + ADDS]
    assert _snapshot(repo) == before and not _stored(repo, pure)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_an_unwritable_object_store_still_gets_the_right_decision(repo, monkeypatch, tmp_path):
    base, lane, main, sync = _sync(repo, monkeypatch, SMUGGLED)
    objects = repo / ".git" / "objects"
    folders = [objects] + [path for path in objects.rglob("*") if path.is_dir()]
    for folder in folders:
        folder.chmod(0o555)
    try:
        assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": smuggled.txt: line 1 " + ADDS]
    finally:
        for folder in folders:
            folder.chmod(0o755)


def test_a_sync_holding_nothing_extra_still_passes_and_writes_nothing(repo, monkeypatch):
    base, _lane, _main, sync = _sync(repo, monkeypatch, {})
    before = _snapshot(repo)
    assert lanecheck.range_problems(str(repo), base, sync) == []
    assert _snapshot(repo) == before


def _criss_cross(repo, monkeypatch, extra):
    """A sync whose two parents have two merge bases: the lane and main each merged the other's first commit, and
    the sync merges the two merges, holding `extra` beyond them."""
    base = _commit(repo, "L0", {"README.md": "x\n"})
    _git(repo, "checkout", "-q", "-b", LANE)
    lane = _commit(repo, "lane work", {"lane.txt": "lane\n"})
    _git(repo, "checkout", "-q", "main")
    main = _commit(repo, "main", {"main.txt": "m\n"})
    both = _plumb(repo, "write-tree", index=_index(repo, lane, {"main.txt": "m\n"}))
    on_lane = _plumb(repo, "commit-tree", both, "-p", lane, "-p", main, "-m", "lane takes main")
    on_main = _plumb(repo, "commit-tree", both, "-p", main, "-p", lane, "-m", "main takes the lane")
    assert len(_git(repo, "merge-base", "--all", on_lane, on_main).split()) == 2
    tree = _plumb(repo, "write-tree", index=_index(repo, on_lane, dict({"main.txt": "m\n"}, **extra)))
    sync = _plumb(repo, "commit-tree", tree, "-p", on_lane, "-p", on_main, "-m", "sync")
    _git(repo, "update-ref", "refs/heads/" + LANE, sync)
    _git(repo, "update-ref", "refs/heads/main", on_main)
    _git(repo, "checkout", "-q", LANE)
    _git(repo, "reset", "-q", "--hard", sync)
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {sync: {"lane": "pm1tl1", "main": on_main}})
    return base, sync


def _index(repo, start, files):
    index = repo.parent / ("index-" + os.urandom(4).hex())
    _plumb(repo, "read-tree", start, index=index)
    for name, text in files.items():
        blob = _plumb(repo, "hash-object", "-w", "--stdin", stdin=text)
        _plumb(repo, "update-index", "--add", "--cacheinfo", "100644," + blob + "," + name, index=index)
    return index


@pytest.mark.parametrize("extra", [SMUGGLED, {}], ids=["smuggled", "nothing-extra"])
def test_on_the_host_a_criss_cross_sync_is_judged_without_a_new_object_in_the_repo(repo, monkeypatch, extra):
    base, sync = _criss_cross(repo, monkeypatch, extra)
    before = _snapshot(repo)
    expected = [sync[:12] + ": smuggled.txt: line 1 " + ADDS] if extra else []
    assert lanecheck.range_problems(str(repo), base, sync) == expected
    assert _snapshot(repo) == before


def _merge_folders(monkeypatch):
    made = []
    real = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        path = real(*args, **kwargs)
        if os.path.basename(path).startswith("ygg-merge-objects-"):
            made.append(path)
        return path
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    return made


def test_the_private_object_folder_is_removed_after_the_check(repo, monkeypatch):
    base, _lane, _main, sync = _sync(repo, monkeypatch, SMUGGLED)
    made = _merge_folders(monkeypatch)
    lanecheck.range_problems(str(repo), base, sync)
    assert made and not any(os.path.lexists(path) for path in made)


def test_a_private_object_folder_that_cannot_be_made_fails_the_check(repo, monkeypatch):
    base, _lane, _main, sync = _sync(repo, monkeypatch, {})
    real = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        if str(kwargs.get("prefix", "")).startswith("ygg-merge-objects-"):
            raise PermissionError(13, "Permission denied")
        return real(*args, **kwargs)
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    with pytest.raises(lanecheck.CheckError) as error:
        lanecheck.range_problems(str(repo), base, sync)
    assert "private object folder" in str(error.value)


def test_a_private_object_folder_that_cannot_be_removed_fails_the_check(repo, monkeypatch):
    base, _lane, _main, sync = _sync(repo, monkeypatch, {})
    made = _merge_folders(monkeypatch)
    real = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if path in made:
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    try:
        with pytest.raises(lanecheck.CheckError) as error:
            lanecheck.range_problems(str(repo), base, sync)
        assert "cannot remove the sync re-merge object folder" in str(error.value)
    finally:
        for path in made:
            real(path, ignore_errors=True)


def test_in_the_sandbox_an_amended_sync_is_judged_without_writing(repo, monkeypatch, tmp_path):
    base, lane, main, sync = _sync(repo, monkeypatch, SMUGGLED)
    pure = _pure_tree(repo, tmp_path, lane, main)
    assert not _stored(repo, pure)  # the computed merge result is not in the repository
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": smuggled.txt: line 1 " + ADDS]
    assert _strict(repo) == before and not _stored(repo, pure) and _pattern_folders_only(made)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_in_the_sandbox_an_unwritable_object_store_still_gets_the_right_decision(repo, monkeypatch, tmp_path):
    base, lane, main, sync = _sync(repo, monkeypatch, SMUGGLED)
    objects = repo / ".git" / "objects"
    folders = [objects] + [path for path in objects.rglob("*") if path.is_dir()]
    for folder in folders:
        folder.chmod(0o555)
    monkeypatch.setattr(util, "_READ_ONLY", True)
    try:
        assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": smuggled.txt: line 1 " + ADDS]
    finally:
        for folder in folders:
            folder.chmod(0o755)


def test_in_the_sandbox_a_sync_holding_nothing_extra_passes_and_writes_nothing(repo, monkeypatch):
    base, _lane, _main, sync = _sync(repo, monkeypatch, {})
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == []
    assert _strict(repo) == before and _pattern_folders_only(made)


# ---------------------------------------------------------------- in the sandbox: syncs made by git's own merge

def _merged(repo, monkeypatch, start, lane, main, extra=None, resolve=None, moves=None, executable=()):
    """A recorded sync made by `git merge`: `start` on main, the lane's and main's changes (a None text deletes
    a file), `moves` renamed on main, `executable` made executable on the lane. A conflict takes `resolve`;
    `extra` is added before the merge is committed."""
    _change(repo, start)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "L0")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", LANE)
    _change(repo, lane)
    for name in executable:
        (repo / name).chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "lane work")
    _git(repo, "checkout", "-q", "main")
    _change(repo, main)
    for old, new in (moves or {}).items():
        _git(repo, "mv", old, new)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main")
    main_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", LANE)
    merge = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "-c", "core.hooksPath=/dev/null", "merge", "--no-ff", "--no-commit", "main"],
                           capture_output=True, text=True)
    assert (merge.returncode != 0) == (resolve is not None), merge.stdout + merge.stderr
    _change(repo, resolve or {})
    for name, text in (extra or {}).items():
        with open(repo / name, "a") as handle:
            handle.write(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "sync")
    sync = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {sync: {"lane": "pm1tl1", "main": main_sha}})
    return base, sync


def _change(repo, files):
    """Write each file: None deletes it, bytes are written as they are, and ("link", target) makes a link."""
    for name, text in files.items():
        path = repo / name
        if text is None or isinstance(text, tuple):
            if path.is_symlink() or path.exists():
                path.unlink()
            if text is not None:
                os.symlink(text[1], path)
        else:
            path.write_text(text) if isinstance(text, str) else path.write_bytes(text)


def _git_calls(monkeypatch):
    """Every git command the check starts, by its arguments."""
    calls = []
    real = lanecheck._git

    def recording(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    monkeypatch.setattr(lanecheck, "_git", recording)
    return calls


def _no_file_merge(calls):
    """No file merge and no attribute lookup: no command that could start a merge driver or read attributes."""
    return not any(word in call for call in calls for word in ("merge-tree", "merge-file", "check-attr", "merge"))


LINES = "".join("line %d\n" % number for number in range(1, 9))
EDITED_FIRST = LINES.replace("line 1\n", "line 1, main's\n")
EDITED_LAST = LINES.replace("line 8\n", "line 8, the lane's\n")


@pytest.mark.parametrize("case", ["one-side-each", "binary-one-side", "mode-one-side", "delete-one-side",
                                  "rename-one-side"])
def test_a_sync_where_each_path_changed_on_one_side_passes_and_writes_nothing(repo, monkeypatch, case):
    start, lane, main = {"f.txt": LINES, "g.txt": LINES}, {"f.txt": EDITED_LAST}, {"g.txt": EDITED_FIRST}
    executable, moves = (), None
    if case == "binary-one-side":
        start, main = dict(start, **{"blob.bin": b"\0start\n"}), {"blob.bin": b"\0\1binary\0data\n\0"}
    elif case == "mode-one-side":
        lane, executable = {}, ("f.txt",)
    elif case == "delete-one-side":
        main = {"g.txt": None}
    elif case == "rename-one-side":
        main, moves = {}, {"g.txt": "h.txt"}
    base, sync = _merged(repo, monkeypatch, start, lane, main, executable=executable, moves=moves)
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    calls = _git_calls(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == []
    assert _strict(repo) == before and _pattern_folders_only(made) and _no_file_merge(calls)


@pytest.mark.parametrize("case", ["edit", "addition", "link"])
def test_the_same_change_on_both_sides_passes(repo, monkeypatch, case):
    """Both sides made the same change and the recorded merge holds
    it, so the result is exact without a merge and nothing is refused."""
    start, change = {"f.txt": LINES}, {"f.txt": EDITED_LAST}
    if case == "addition":
        change = {"new.txt": "the same new file\n"}
    elif case == "link":
        start, change = {"f.txt": LINES, "link": ("link", "a")}, {"link": ("link", "b")}
    base, sync = _merged(repo, monkeypatch, start, change, dict(change))
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    calls = _git_calls(monkeypatch)
    assert lanecheck._sandbox_sync_extra(str(repo), sync) == ""
    assert lanecheck.range_problems(str(repo), base, sync) == []
    assert _strict(repo) == before and _pattern_folders_only(made) and _no_file_merge(calls)


# Names git keeps apart that a text-mode listing would fold together: a carriage return beside a line
# feed, and a CRLF beside an LF.
CR_NAMES = [("a\rb.txt", "a\nb.txt"), ("c\r\nd.txt", "c\nd.txt")]


@pytest.mark.parametrize("first, second", CR_NAMES, ids=["cr-beside-lf", "crlf-beside-lf"])
def test_names_differing_in_a_line_break_stay_distinct(repo, monkeypatch, first, second):
    """Each side changes a different one of the two names: two one-side changes, never one path both changed."""
    base, sync = _merged(repo, monkeypatch, {first: LINES, second: LINES}, {first: EDITED_LAST},
                         {second: EDITED_FIRST})
    before = _strict(repo)
    _made_folders(monkeypatch)
    ours, theirs = (lanecheck._changes(str(repo), base, _git(repo, "rev-parse", sync + "^" + side), True)
                    for side in "12")
    assert list(ours) == [first.encode()] and list(theirs) == [second.encode()]
    assert lanecheck._sandbox_sync_extra(str(repo), sync) == ""
    problems = lanecheck.range_problems(str(repo), base, sync)
    # The sync holds nothing of its own; the commits that touch the CR name are refused by the CR rule.
    assert [problem for problem in problems if problem.startswith(sync[:12])] == []
    assert any(problem.endswith(": a path name holding a carriage return can't be checked; rename it")
               for problem in problems)
    assert _strict(repo) == before


@pytest.mark.parametrize("first, second", CR_NAMES, ids=["cr-beside-lf", "crlf-beside-lf"])
def test_a_token_added_to_one_of_two_such_names_is_found(repo, monkeypatch, first, second):
    """The lane changes one name and the merge alone adds a token to the other: both entries reach the
    comparison, so the merge's own change is judged under its own name."""
    base, sync = _merged(repo, monkeypatch, {first: LINES, second: LINES}, {first: EDITED_LAST},
                         {"g.txt": "main\n"}, extra={second: OTHER_JWT + "\n"})
    _made_folders(monkeypatch)
    extra = lanecheck._sandbox_sync_extra(str(repo), sync)
    assert extra.split("\0")[1:-1] == [second]
    problems = lanecheck.range_problems(str(repo), base, sync)
    assert [problem for problem in problems if problem.startswith(sync[:12])] == \
        [sync[:12] + ": " + second + ": line 9 " + ADDS]


def test_a_path_listed_twice_is_refused_with_its_condition(repo, monkeypatch):
    line = ":100644 100644 " + "1" * 40 + " " + "2" * 40 + " M\0dup.txt\0"
    monkeypatch.setattr(lanecheck, "_git", lambda *args, **kwargs: (line + line).encode())
    with pytest.raises(lanecheck.NotVerified) as refused:
        lanecheck._changes(str(repo), "b" * 40, "c" * 40, False)
    assert str(refused.value) == "dup.txt is listed twice by git diff-tree"


def test_a_name_that_is_not_utf8_is_refused_with_its_condition():
    with pytest.raises(lanecheck.NotVerified) as refused:
        lanecheck._exact_name(b"caf\xe9.txt")
    assert str(refused.value) == "a path name that isn't UTF-8 changed"
    assert lanecheck._exact_name("a\rb.txt".encode()) == "a\rb.txt"


def test_a_token_added_to_a_file_one_side_changed_is_found(repo, monkeypatch):
    base, sync = _merged(repo, monkeypatch, {"f.txt": LINES, "g.txt": LINES}, {"f.txt": EDITED_LAST},
                         {"g.txt": EDITED_FIRST}, extra={"f.txt": OTHER_JWT + "\n"})
    before = _strict(repo)
    _made_folders(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": f.txt: line 9 " + ADDS]
    assert _strict(repo) == before


def test_a_sync_that_reverts_one_sides_change_is_judged_as_holding_the_revert(repo, monkeypatch):
    """The merge keeps the base's text where main changed it: the entry differs from the side that changed it,
    so it is judged as the merge's own content (here clean, so nothing is reported)."""
    base, sync = _merged(repo, monkeypatch, {"f.txt": LINES, "g.txt": LINES}, {"f.txt": EDITED_LAST},
                         {"g.txt": EDITED_FIRST}, extra=None)
    _git(repo, "checkout", "-q", "HEAD^1", "--", "g.txt")
    _git(repo, "commit", "-q", "--amend", "--no-edit")
    sync = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {
        sync: {"lane": "pm1tl1", "main": _git(repo, "rev-parse", "HEAD^2")}})
    _made_folders(monkeypatch)
    extra = lanecheck._sandbox_sync_extra(str(repo), sync)
    assert extra.endswith("\0g.txt\0") and extra.count("\0") == 2
    assert lanecheck.range_problems(str(repo), base, sync) == []


BOTH = "f.txt changed on both sides"


@pytest.mark.parametrize("case, reason", [
    ("both-edit-one-file", BOTH),
    ("no-final-newline", BOTH),
    ("mode-and-content", BOTH),
    ("conflict", BOTH),
    ("delete-and-edit", "f.txt deleted or renamed on one side and changed on the other"),
    ("rename-and-edit", "f.txt deleted or renamed on one side and changed on the other"),
    ("added-on-both", "new.txt added on both sides"),
    ("binary-both", "blob.bin changed on both sides"),
    ("link-both", "link is a link or a submodule changed on both sides"),
])
def test_a_path_both_sides_changed_is_refused_without_writing(repo, monkeypatch, case, reason):
    start, lane, main, resolve, moves, executable = {"f.txt": LINES}, {"f.txt": EDITED_LAST}, {}, None, None, ()
    if case == "both-edit-one-file":
        main = {"f.txt": EDITED_FIRST}
    elif case == "no-final-newline":
        start, lane, main = ({"f.txt": text.rstrip("\n")} for text in (LINES, EDITED_FIRST, EDITED_LAST))
    elif case == "mode-and-content":
        lane, main, executable = {}, {"f.txt": EDITED_FIRST}, ("f.txt",)
    elif case == "conflict":
        main, resolve = {"f.txt": LINES.replace("line 8\n", "line 8, main's\n")}, {"f.txt": EDITED_LAST}
    elif case == "delete-and-edit":
        main, resolve = {"f.txt": None}, {"f.txt": EDITED_LAST}
    elif case == "rename-and-edit":
        moves = {"f.txt": "g.txt"}
    elif case == "added-on-both":
        lane, main, resolve = {"new.txt": "lane\n"}, {"new.txt": "main\n"}, {"new.txt": "both\n"}
    elif case == "binary-both":
        start = {"blob.bin": b"\0start\n"}
        lane, main, resolve = {"blob.bin": b"\0lane\n"}, {"blob.bin": b"\0main\n"}, {"blob.bin": b"\0both\n"}
    else:
        start = {"link": ("link", "a")}
        lane, main, resolve = {"link": ("link", "b")}, {"link": ("link", "c")}, {"link": ("link", "b")}
    base, sync = _merged(repo, monkeypatch, start, lane, main, resolve=resolve, moves=moves, executable=executable)
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    calls = _git_calls(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == _refused(sync, reason)
    assert _strict(repo) == before and _pattern_folders_only(made) and _no_file_merge(calls)


@pytest.mark.parametrize("attribute", ["merge=binary", "conflict-marker-size=3"])
def test_a_file_whose_attributes_choose_its_merge_is_refused_like_any_file_both_sides_changed(repo, monkeypatch,
                                                                                            attribute):
    """The attributes are never read. A text file both sides changed is refused whatever its attributes
    say, here the built-in binary driver (a resolved sync keeping the lane's text) or a short conflict marker."""
    start = {"f.txt": LINES, ".gitattributes": "f.txt " + attribute + "\n"}
    main = {"f.txt": EDITED_FIRST if attribute == "merge=binary" else LINES.replace("line 8\n", "line 8, m\n")}
    base, sync = _merged(repo, monkeypatch, start, {"f.txt": EDITED_LAST}, main, resolve={"f.txt": EDITED_LAST})
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    calls = _git_calls(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == _refused(sync, BOTH)
    assert _strict(repo) == before and _pattern_folders_only(made) and _no_file_merge(calls)


def test_a_recording_custom_merge_driver_is_never_run(repo, monkeypatch, tmp_path):
    """A clone configured with a custom merge driver for the file both sides changed. The check starts no
    file merge, so the driver never runs: its record file never appears, and nothing in the repository, work tree
    or `.git`, changes."""
    base, sync = _merged(repo, monkeypatch, {"f.txt": LINES}, {"f.txt": EDITED_LAST}, {"f.txt": EDITED_FIRST})
    record = tmp_path / "driver-ran"
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("* merge=recording\n")
    _git(repo, "config", "merge.recording.name", "a driver that records each run")
    _git(repo, "config", "merge.recording.driver", "touch " + str(record) + " && cp %B %A")
    before = _tree_snapshot(repo)  # the work tree too, where git's driver inputs would be made
    made = _made_folders(monkeypatch)
    calls = _git_calls(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == _refused(sync, BOTH)
    assert not record.exists() and _no_file_merge(calls)
    assert _tree_snapshot(repo) == before and _pattern_folders_only(made)


@pytest.mark.parametrize("case", ["both-edit-one-file", "rename-and-edit", "conflict"])
def test_on_the_host_a_sync_the_sandbox_refuses_is_settled(repo, monkeypatch, case):
    """The host route keeps `merge-tree --write-tree` in a private folder: an honest sync where both sides edited
    one file passes, so does an honest rename-and-edit sync, and a resolved conflict is still a sync that can't be
    re-merged, as in v1.1.1."""
    resolve = {"f.txt": EDITED_LAST} if case == "conflict" else None
    main = {"f.txt": LINES.replace("line 8\n", "line 8, main's\n")} if case == "conflict" else \
        {"f.txt": EDITED_FIRST} if case == "both-edit-one-file" else {}
    base, sync = _merged(repo, monkeypatch, {"f.txt": LINES}, {"f.txt": EDITED_LAST}, main, resolve=resolve,
                         moves={"f.txt": "g.txt"} if case == "rename-and-edit" else None)
    expected = [sync[:12] + ": a recorded sync merge can't be re-merged"] if case == "conflict" else []
    assert lanecheck.range_problems(str(repo), base, sync) == expected


# ---------------------------------------------------------------- in the sandbox a criss-cross sync is refused

@pytest.mark.parametrize("extra", [SMUGGLED, {}], ids=["smuggled", "nothing-extra"])
def test_in_the_sandbox_a_criss_cross_sync_is_refused_without_writing(repo, monkeypatch, extra):
    base, sync = _criss_cross(repo, monkeypatch, extra)
    before = _strict(repo)
    made = _made_folders(monkeypatch)
    assert lanecheck.range_problems(str(repo), base, sync) == _refused(
        sync, "criss-cross merge base: its parents have 2 merge bases")
    assert _strict(repo) == before and _pattern_folders_only(made)


# ---------------------------------------------------------------- the recorded-sync case through the CLI

@pytest.fixture
def guard_env(repo, tmp_path, monkeypatch):
    """`ygg push-guard` on `repo` with its approval checks passed, and every root it could write made and
    private: the state root, the tracker root, a home folder and a config file of the test's own."""
    for name in ("state", "files", "user-home"):
        (tmp_path / name).mkdir(mode=0o700, exist_ok=True)
    (tmp_path / "user-home" / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@t\n")
    (tmp_path / "config.yaml").write_text("tracker: files\n")
    monkeypatch.setenv("HOME", str(tmp_path / "user-home"))
    monkeypatch.setenv("YGG_CONFIG", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("YGG_FILES_ROOT", str(tmp_path / "files"))
    for name in ("YGG_RELAY", "YGG_ACTIVATION", "YGG_NODE"):
        monkeypatch.delenv(name, raising=False)
    from yggdrasil import config
    for cached in (config.effective, config.file_layers, config.profile):
        cached.cache_clear()
    monkeypatch.setattr(util, "_READ_ONLY", False)  # the CLI turns it on; teardown puts it back
    monkeypatch.setattr(gitops, "_repo_entry", lambda project, repo_: {"path": str(repo)})
    monkeypatch.setattr(gitops, "check_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(gitops, "check_caller", lambda *args, **kwargs: None)
    yield repo
    for cached in (config.effective, config.file_layers, config.profile):
        cached.cache_clear()


def _scratch_folders(monkeypatch):
    """Each private folder the lane check makes, with its mode and owner as made."""
    made = []
    real = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        path = real(*args, **kwargs)
        info = os.lstat(path)
        made.append((os.path.basename(path), path, stat.S_IMODE(info.st_mode), info.st_uid))
        return path
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    return made


@pytest.mark.parametrize("extra", [SMUGGLED, {}], ids=["smuggled", "nothing-extra"])
def test_the_cli_push_guard_judges_a_recorded_sync_and_writes_nothing(guard_env, monkeypatch, tmp_path, capsys,
                                                                      extra):
    from yggdrasil import cli
    repo = guard_env
    base, _lane, _main, sync = _sync(repo, monkeypatch, extra)
    roots = [repo / ".git", tmp_path / "state", tmp_path / "files", tmp_path / "user-home"]
    before = [_tree_snapshot(root) for root in roots]
    made = _scratch_folders(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("refs/heads/" + LANE + " " + sync + " refs/heads/" + LANE + " " +
                                                 base + "\n"))
    denied = _Denied(monkeypatch)
    code = cli.main(["push-guard", str(repo), "origin"])
    err = capsys.readouterr().err
    assert denied.attempts == []
    if extra:
        assert (code, err) == (util.EXIT_GUARD, "DENIED: lane check: " + sync[:12] + ": smuggled.txt: line 1 " +
                               ADDS + "\n")
    else:
        assert (code, err) == (0, "")
    assert [_tree_snapshot(root) for root in roots] == before  # no object, ref, time stamp or root write
    assert _pattern_folders_only([name for name, _, _, _ in made])  # only the token search's pattern folder
    assert all(mode == 0o700 and uid == os.getuid() for _, _, mode, uid in made)
    assert not any(os.path.lexists(path) for _, path, _, _ in made)


def test_the_cli_push_guard_refuses_a_criss_cross_sync_and_writes_nothing(guard_env, monkeypatch, tmp_path,
                                                                          capsys):
    from yggdrasil import cli
    repo = guard_env
    base, sync = _criss_cross(repo, monkeypatch, {})
    roots = [repo / ".git", tmp_path / "state", tmp_path / "files", tmp_path / "user-home"]
    before = [_tree_snapshot(root) for root in roots]
    monkeypatch.setattr("sys.stdin", io.StringIO("refs/heads/" + LANE + " " + sync + " refs/heads/" + LANE + " " +
                                                 base + "\n"))
    denied = _Denied(monkeypatch)
    code = cli.main(["push-guard", str(repo), "origin"])
    assert (code, capsys.readouterr().err) == (util.EXIT_GUARD, "DENIED: lane check: " + _refused(
        sync, "criss-cross merge base: its parents have 2 merge bases")[0] + "\n")
    assert denied.attempts == []
    assert [_tree_snapshot(root) for root in roots] == before


WORKFLOW = {".github/workflows/ci.yml": "on: push\n"}


def test_the_cli_push_guard_refuses_a_sync_that_adds_a_workflow_file_and_writes_nothing(guard_env, monkeypatch,
                                                                                       tmp_path, capsys):
    """The workflow scan reads a recorded sync by the same write-free route as the lane check, so inside the
    sandbox it makes no folder and still finds the workflow file the sync adds beyond its parents."""
    from yggdrasil import cli
    repo = guard_env
    base, _lane, _main, sync = _sync(repo, monkeypatch, WORKFLOW)
    roots = [repo / ".git", tmp_path / "state", tmp_path / "files", tmp_path / "user-home"]
    before = [_tree_snapshot(root) for root in roots]
    made = _scratch_folders(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("refs/heads/" + LANE + " " + sync + " refs/heads/" + LANE + " " +
                                                 base + "\n"))
    denied = _Denied(monkeypatch)
    code = cli.main(["push-guard", str(repo), "origin"])
    assert (code, capsys.readouterr().err) == (util.EXIT_GUARD, "DENIED: workflow-change: the pushed range to "
                                               "refs/heads/" + LANE + " touches .github/workflows/\n")
    assert denied.attempts == []
    assert [_tree_snapshot(root) for root in roots] == before
    assert made == []


def test_the_cli_push_guard_refuses_a_criss_cross_sync_holding_a_workflow_file_by_its_named_condition(
        guard_env, monkeypatch, tmp_path, capsys):
    """A sync the sandbox can't settle is refused by the lane check's named condition, whatever it holds, so a
    workflow file inside it is never pushed and the message says why."""
    from yggdrasil import cli
    repo = guard_env
    base, sync = _criss_cross(repo, monkeypatch, WORKFLOW)
    made = _scratch_folders(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("refs/heads/" + LANE + " " + sync + " refs/heads/" + LANE + " " +
                                                 base + "\n"))
    denied = _Denied(monkeypatch)
    code = cli.main(["push-guard", str(repo), "origin"])
    assert (code, capsys.readouterr().err) == (util.EXIT_GUARD, "DENIED: lane check: " + _refused(
        sync, "criss-cross merge base: its parents have 2 merge bases")[0] + "\n")
    assert denied.attempts == []
    assert made == []


def test_on_the_host_the_workflow_scan_keeps_the_private_folder_re_merge(repo, monkeypatch):
    """Outside the sandbox the scan settles a criss-cross sync by the host re-merge and finds the workflow
    file it adds."""
    from yggdrasil import gitops
    base, sync = _criss_cross(repo, monkeypatch, WORKFLOW)
    monkeypatch.setattr(util, "_READ_ONLY", False)
    assert gitops._workflow_touched(str(repo), "alpha-p1", base, sync, None) is True
