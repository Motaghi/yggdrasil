"""v1.1.2: a path name holding a carriage return. Git keeps it, but a listing read in text mode turns it into a
line feed, so the freeze once looked up another path and the file left its accepted package. Every listing the
lane check reads is now read as bytes, so names keep their exact spelling, and a touched or changed name holding
a carriage return is refused with its condition named, at commit time, at the push guard, in a recorded sync
and at the trusted re-check. Names holding only a line feed work as before."""

import subprocess

import pytest
from test_v111_token_rule_followups import repo  # noqa: F401  (shared fixture)
from test_v112_sync_remerge import _sync

from yggdrasil import lanecheck, util

CR = "notes\rdraft.txt"
LF = "memo\nlist.txt"
PLAIN = "plain.txt"
LANE = "ygg/alpha-p1/lane/pm1tl1"


def _refused(name):
    return name.replace("\r", "\\r").replace("\n", "\\n") + \
        ": a path name holding a carriage return can't be checked; rename it"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def _commit(repo, files, message):
    for name, text in files.items():
        (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class _Issue:
    def __init__(self, identifier, base):
        self.id, self.records = identifier, [{"kind": "review", "base": base}]

    def get(self, key, default=None):
        return default


class _NoConfig:
    @staticmethod
    def get(key, default=None):
        return default


@pytest.fixture
def accepted(tmp_path, monkeypatch):
    """WP-1, reviewed from base B and accepted at S, edits a CR-named file, an LF-named file and an ordinary
    file, all three made at B."""
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("YGG_SAFETY_ROOT", raising=False)
    monkeypatch.setattr(lanecheck, "config", _NoConfig)
    monkeypatch.setattr(lanecheck, "denylist", list)
    monkeypatch.setattr(lanecheck, "_repo_entry", lambda project, repo_: None)
    monkeypatch.setattr(lanecheck, "_packages", lambda project: [])
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: {})
    home = tmp_path / "home"
    home.mkdir()
    _git(home, "init", "-q", "-b", "main")
    _commit(home, {"README.md": "x\n"}, "L0")
    _git(home, "checkout", "-q", "-b", LANE)
    base = _commit(home, {CR: "v1\n", LF: "v1\n", PLAIN: "v1\n"}, "the three files")
    sha = _commit(home, {CR: "v2\n", LF: "v2\n", PLAIN: "v2\n"}, "WP-1")
    issue = _Issue("WP-1", base)
    monkeypatch.setattr(lanecheck, "accepted_packages", lambda project, repo_: [("WP-1", "pm1tl1", sha, issue)])
    return home, base, sha


def test_a_cr_named_file_accepted_after_a_recorded_base_stays_owned(accepted):
    """A CR-named file: the name keeps its spelling through the listing and the tree lookups, so it is in
    the package's frozen set beside the LF-named and the ordinary file."""
    home, _, _ = accepted
    assert lanecheck.frozen_files("alpha-p1", str(home)) == {CR: "WP-1", LF: "WP-1", PLAIN: "WP-1"}


def test_at_the_re_check_a_later_edit_of_the_cr_named_file_is_refused_by_the_cr_rule(accepted):
    home, _, sha = accepted
    later = _commit(home, {CR: "v3\n", LF: "v3\n", PLAIN: "v3\n"}, "a later edit")
    problems = lanecheck.recheck_problems("alpha-p1", "pm1tl1", str(home), ["WP-1"], later)
    mine = [problem for problem in problems if problem.startswith(later[:12] + ": ")]
    assert later[:12] + ": " + _refused(CR) in mine
    # The LF-named and the ordinary file keep the freeze they had.
    assert later[:12] + ": " + lanecheck.frozen_message(LF, "WP-1") in mine
    assert later[:12] + ": " + lanecheck.frozen_message(PLAIN, "WP-1") in mine
    # The accepted commit itself touched the CR name too, and is refused the same way.
    assert sha[:12] + ": " + _refused(CR) in problems


def test_at_commit_time_a_later_edit_of_the_cr_named_file_is_refused_by_the_cr_rule(accepted, monkeypatch):
    home, _, _ = accepted
    monkeypatch.setattr(lanecheck, "checked_packages", lambda project, lane: [])
    for name in (CR, LF, PLAIN):
        (home / name).write_text("v3\n")
    _git(home, "add", "-A")
    problems = lanecheck.staged_problems(str(home))
    assert _refused(CR) in problems
    assert lanecheck.frozen_message(LF, "WP-1") in problems and lanecheck.frozen_message(PLAIN, "WP-1") in problems


# ---------------------------------------------------------------- a CR-named file in a plain commit

@pytest.mark.parametrize("name", [CR, "a\r\nb.txt", "dir\r/inside.txt"])
def test_a_cr_named_file_in_a_plain_commit_is_refused_at_commit_time(repo, name):
    (repo / name.split("/")[0]).mkdir() if "/" in name else None
    (repo / name).write_text("plain prose\n")
    _git(repo, "add", "-A")
    assert lanecheck.staged_problems(str(repo)) == [_refused(name)]


def test_a_cr_named_file_in_a_pushed_range_is_refused(repo):
    base = _commit(repo, {"README.md": "x\n"}, "L0")
    tip = _commit(repo, {CR: "plain prose\n"}, "a CR name")
    assert lanecheck.range_problems(str(repo), base, tip) == [tip[:12] + ": " + _refused(CR)]


def test_a_secret_shaped_cr_name_is_still_masked(repo):
    key = "sk-" + "a" * 40  # built from parts; a key-shaped name, never a real key
    name = key + "\r.txt"
    (repo / name).write_text("plain prose\n")
    _git(repo, "add", "-A")
    problems = lanecheck.staged_problems(str(repo))
    assert all(key not in problem for problem in problems)
    assert "(a path shaped like a secret): a path name holding a carriage return can't be checked; rename it" \
        in problems


@pytest.mark.parametrize("read_only", [False, True], ids=["host", "sandbox"])
def test_a_cr_named_file_a_recorded_sync_adds_is_refused(repo, monkeypatch, read_only):
    base, _lane, _main, sync = _sync(repo, monkeypatch, {CR: "plain prose\n"})
    monkeypatch.setattr(util, "_READ_ONLY", read_only)
    assert lanecheck.range_problems(str(repo), base, sync) == [sync[:12] + ": " + _refused(CR)]


# ---------------------------------------------------------------- LF-named and ordinary files are unchanged

@pytest.mark.parametrize("name", [LF, PLAIN, "dir/with space.txt"])
def test_lf_named_and_ordinary_files_pass_as_before(repo, name):
    if "/" in name:
        (repo / name.split("/")[0]).mkdir()
    (repo / name).write_text("plain prose\n")
    _git(repo, "add", "-A")
    assert lanecheck.staged_problems(str(repo)) == []
    base = _commit(repo, {"README.md": "x\n"}, "L0")
    tip = _commit(repo, {name: "more plain prose\n"}, "an edit")
    assert lanecheck.range_problems(str(repo), base, tip) == []


def test_the_exact_names_reach_the_entry_checks(repo):
    base = _commit(repo, {"README.md": "x\n"}, "L0")
    tip = _commit(repo, {CR: "a\n", LF: "b\n", "a\r\nb.txt": "c\n"}, "three names")
    names = lanecheck._raw_names(lanecheck._commit_entries(str(repo), tip))
    assert sorted(names) == sorted([CR, LF, "a\r\nb.txt"])
    assert lanecheck._raw_names(lanecheck._commit_entries(str(repo), base)) == ["README.md"]
