"""The push guard's workflow scan leaves out what a recorded lane sync brought in from main, as the lane check's
range scan does; the lane's own workflow changes and a sync merge's own extra are still caught (v1.1.2, AC-13)."""

import subprocess

import pytest

from yggdrasil import gitops, lanecheck

LANE = "ygg/alpha-p1/lane/pm1tl1"
CI = ".github/workflows/ci.yml"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def _commit(repo, name, text, message):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", "--", name)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def synced(tmp_path, monkeypatch):
    """Main from L0 gains a workflow change M; the lane, from L0, syncs M in. Returns the repo, L0, M and the
    sync merge, with no sync recorded yet."""
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    repo = tmp_path / "home"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    base = _commit(repo, "src/x.py", "x\n", "L0")
    main = _commit(repo, CI, "on: push\n", "main changes CI")
    _git(repo, "checkout", "-q", "-b", LANE, base)
    _git(repo, "merge", "-q", "--no-ff", "-m", "sync", main)
    merge = _git(repo, "rev-parse", "HEAD")
    return repo, base, main, merge


def _record(monkeypatch, syncs):
    monkeypatch.setattr(lanecheck, "recorded_syncs", lambda project: dict(syncs))


def _touched(repo, base, tip):
    return gitops._workflow_touched(str(repo), "alpha-p1", base, tip, None)


def test_a_recorded_sync_of_mains_workflow_change_is_left_out(synced, monkeypatch):
    repo, base, main, merge = synced
    _record(monkeypatch, {merge: {"lane": "pm1tl1", "main": main}})
    tip = _commit(repo, "src/a.py", "a\n", "lane work")
    assert _touched(repo, base, tip) is False


def test_the_lanes_own_workflow_change_after_a_sync_is_caught(synced, monkeypatch):
    repo, base, main, merge = synced
    _record(monkeypatch, {merge: {"lane": "pm1tl1", "main": main}})
    tip = _commit(repo, CI, "on: [push, pull_request]\n", "lane changes CI")
    assert _touched(repo, base, tip) is True


def test_a_sync_merge_that_changes_a_workflow_beyond_both_parents_is_caught(synced, monkeypatch):
    repo, base, main, merge = synced
    (repo / ".github/workflows/extra.yml").write_text("on: push\n")
    _git(repo, "add", "--", ".github/workflows/extra.yml")
    _git(repo, "commit", "-q", "--amend", "--no-edit")
    amended = _git(repo, "rev-parse", "HEAD")
    _record(monkeypatch, {amended: {"lane": "pm1tl1", "main": main}})
    tip = _commit(repo, "src/a.py", "a\n", "lane work")
    assert _touched(repo, base, tip) is True


def test_an_unrecorded_merge_of_main_still_counts(synced, monkeypatch):
    repo, base, main, merge = synced
    _record(monkeypatch, {})
    tip = _commit(repo, "src/a.py", "a\n", "lane work")
    assert _touched(repo, base, tip) is True


def test_a_sync_of_a_main_the_homes_main_does_not_hold_still_counts(synced, monkeypatch):
    repo, base, main, merge = synced
    _record(monkeypatch, {merge: {"lane": "pm1tl1", "main": main}})
    _git(repo, "update-ref", "refs/heads/main", base)  # the home's main no longer holds the synced commit
    tip = _commit(repo, "src/a.py", "a\n", "lane work")
    assert _touched(repo, base, tip) is True


def test_a_workflow_change_added_then_reverted_is_still_caught(synced, monkeypatch):
    repo, base, main, merge = synced
    _record(monkeypatch, {merge: {"lane": "pm1tl1", "main": main}})
    _commit(repo, ".github/workflows/new.yml", "on: push\n", "add")
    _git(repo, "rm", "-q", "--", ".github/workflows/new.yml")
    _git(repo, "commit", "-q", "-m", "remove")
    tip = _git(repo, "rev-parse", "HEAD")
    assert _touched(repo, base, tip) is True


def test_a_range_without_workflow_changes_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    repo = tmp_path / "home"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    base = _commit(repo, "src/x.py", "x\n", "L0")
    _record(monkeypatch, {})
    tip = _commit(repo, "src/a.py", "a\n", "lane work")
    assert _touched(repo, base, tip) is False
