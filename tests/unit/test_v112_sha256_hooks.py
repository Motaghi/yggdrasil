"""The reference-transaction check reads the zero id in the repository's format, for a new lane ref and for a
deleted one, and the managed read-only grammar takes full SHA-256 commit ids; SHA-1 lanes behave as before
(v1.1.2, AC-38 and AC-39)."""

import json
import subprocess

import pytest

from yggdrasil import hooks, lanecheck

IDENT = ("-c", "user.name=Example Builder", "-c", "user.email=builder@example.invalid", "-c", "core.hooksPath=/dev/null")
LANE = "ygg/alpha-p1/lane/pm1tl1"
LENGTH = {"sha1": 40, "sha256": 64}


def _git(repo, *args, input=None):
    return subprocess.run(["git", "-C", str(repo), *IDENT, *args], capture_output=True, text=True, check=True,
                          input=input).stdout.strip()


def _commit(repo, name, text, message):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture(params=["sha1", "sha256"])
def lane(request, tmp_path, monkeypatch):
    """A home in the given format with a lane branch, and a registered clone of it assembled in the same format."""
    fmt = request.param
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    monkeypatch.setenv("YGG_STATE_ROOT", str(state))
    monkeypatch.setenv("YGG_FILES_ROOT", str(tmp_path / "files"))
    (tmp_path / "files").mkdir()
    for name in ("YGG_SAFETY_ROOT", "YGG_RELAY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(lanecheck, "denylist", lambda: ["zebra-orchid-7"])
    monkeypatch.setattr(lanecheck, "_packages", lambda project: [])
    monkeypatch.setattr(lanecheck, "_repo_entry", lambda project, repo: None)
    home = tmp_path / "home"
    home.mkdir()
    _git(home, "init", "-q", "-b", "main", "--object-format=" + fmt)
    base = _commit(home, "README.md", "x\n", "L0")
    _git(home, "branch", LANE, base)
    box = home / ".ygg-worktrees" / "alpha-p1" / "lane" / "pm1tl1.g000001"
    box.mkdir(parents=True, mode=0o700)
    (box / ".git").mkdir(mode=0o500)
    checkout = box / "checkout"
    subprocess.run(["git", "init", "-q", "--template=", "--object-format=" + fmt, str(checkout)], check=True)
    pack = subprocess.run(["git", "-C", str(home), "pack-objects", "-q", "--revs", "--stdout"],
                          input=(base + "\n").encode(), capture_output=True, check=True).stdout
    subprocess.run(["git", "-C", str(checkout), "index-pack", "--strict", "--stdin"], input=pack,
                   capture_output=True, check=True)
    _git(checkout, "update-ref", "refs/heads/" + LANE, base)
    _git(checkout, "symbolic-ref", "HEAD", "refs/heads/" + LANE)
    _git(checkout, "read-tree", "-m", "-u", "HEAD")
    folder = state / "lane-clones" / "alpha-p1"
    folder.mkdir(parents=True)
    (folder / "pm1tl1.json").write_text(json.dumps({
        "kind": "lane", "generation": 1, "box": str(box), "path": str(checkout), "home": str(home),
        "branch": LANE, "state": "ready", "given_head": base, "given_ref": base}))
    lanecheck._CLONES.clear()
    yield {"fmt": fmt, "home": home, "clone": checkout, "base": base, "zero": "0" * LENGTH[fmt]}
    lanecheck._CLONES.clear()


def _transaction(lane, old, new):
    return lanecheck.transaction_problems(old + " " + new + " refs/heads/" + LANE + "\n", str(lane["clone"]))


def test_a_new_lane_ref_from_the_formats_zero_id_runs_the_lane_checks(lane):
    assert len(lane["base"]) == LENGTH[lane["fmt"]]
    clean = _commit(lane["clone"], "a.txt", "fine\n", "clean")
    assert _transaction(lane, lane["zero"], clean) == []
    bad = _commit(lane["clone"], "b.txt", "zebra-orchid-7\n", "control")
    problems = _transaction(lane, lane["zero"], bad)
    assert any(bad[:12] in p and "zebra-orchid-7" in p for p in problems), problems


def test_a_lane_ref_deleted_before_any_acceptance_is_allowed(lane, monkeypatch):
    monkeypatch.setattr(lanecheck, "newest_accepted", lambda project, lane_name, root: None)
    assert _transaction(lane, lane["base"], lane["zero"]) == []


def test_a_lane_ref_deleted_after_an_acceptance_is_refused(lane, monkeypatch):
    monkeypatch.setattr(lanecheck, "newest_accepted", lambda project, lane_name, root: ("WP-1", lane["base"]))
    assert _transaction(lane, lane["base"], lane["zero"]) == ["the lane must keep WP-1's accepted commit"]


def test_the_other_formats_zero_id_is_not_taken_for_a_deletion(lane, monkeypatch):
    monkeypatch.setattr(lanecheck, "newest_accepted", lambda project, lane_name, root: ("WP-1", lane["base"]))
    other = "0" * LENGTH["sha256" if lane["fmt"] == "sha1" else "sha1"]
    with pytest.raises(lanecheck.CheckError):  # the hook reports it as a refusal
        _transaction(lane, lane["base"], other)
    assert lanecheck._guarded(lambda: _transaction(lane, lane["base"], other)) != 0


def test_full_commit_ids_pass_the_read_only_grammar(lane):
    clone = str(lane["clone"])
    parent = lane["base"]
    child = _commit(lane["clone"], "c.txt", "c\n", "child")
    for command in ("git show " + child, "git rev-parse " + child, "git diff " + parent + ".." + child,
                    "git diff " + parent + " " + child, "git log --oneline " + parent + ".." + child,
                    "git show " + child[:12]):
        assert hooks.read_git_refusal(command, clone, clone) is None, command


def test_ids_of_no_known_length_and_suffixed_ids_stay_refused(lane):
    clone = str(lane["clone"])
    child = _commit(lane["clone"], "c.txt", "c\n", "child")
    for command in ("git show " + child + "a" * (65 - len(child)), "git show " + "a" * 6,
                    "git diff " + child + "^.." + child):
        assert hooks.read_git_refusal(command, clone, clone) == hooks.READ_ONLY_MESSAGE, command


def test_a_sha1_lane_refuses_ids_of_41_to_64_characters(lane):
    """Rework 1, B06: the accepted width follows the repository's verified format, so SHA-1 keeps 7 to 40."""
    clone = str(lane["clone"])
    child = _commit(lane["clone"], "c.txt", "c\n", "child")
    for width in range(41, 65):
        word = (child * 2)[:width]
        expected = None if lane["fmt"] == "sha256" else hooks.READ_ONLY_MESSAGE
        assert hooks.read_git_refusal("git show " + word, clone, clone) == expected, (lane["fmt"], width)
        assert hooks.read_git_refusal("git diff " + lane["base"][:12] + ".." + word, clone, clone) == expected


def test_long_ids_are_refused_where_the_format_cant_be_read(lane, monkeypatch):
    from yggdrasil import util

    def unreadable(repo):
        raise util.refuse("git couldn't read the object format of " + str(repo))
    monkeypatch.setattr(util, "object_format", unreadable)
    clone = str(lane["clone"])
    assert hooks.read_git_refusal("git show " + "a" * 41, clone, clone) == hooks.READ_ONLY_MESSAGE
    assert hooks.read_git_refusal("git show " + "a" * 40, clone, clone) is None
