"""A real merge check, held in a recording setup command, keeps its ownership while its identity can't be read:
no signal, one setup run, the same record, and a normal finish once the lookup works again (v1.1.2, AC-19)."""

import os
import shlex
import signal
import subprocess
import time

import pytest

from test_fixes_02 import world  # noqa: F401  (shared fixture)

from yggdrasil import mergecheck, state, tracker, util

KILLPG, KILL = os.killpg, os.kill  # the real ones, for cleanup


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True, text=True)


def _home(root):
    """A home with a main and an integration head that differ, the integration head not yet in main."""
    repo = root / "merge-home"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "main")
    _git(repo, "switch", "-q", "-c", "ygg/p1/_integration")
    (repo / "b.txt").write_text("b\n")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", "integration")
    _git(repo, "switch", "-q", "main")
    return repo


def _wait(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def held_check(world, monkeypatch):  # noqa: F811
    """The AC-19 row 3 shape: an executing git project with one approved home, every stage approved, every
    package merged, heads that differ, and an approved `merge_check_setup` that records each run and then waits
    for a release file."""
    root = world
    repo = _home(root)
    runs, release = root / "setup-runs", root / "setup-release"
    setup = root / "setup"
    setup.write_text("#!/bin/sh\necho run >> " + shlex.quote(str(runs)) + "\n"
                     "while ! test -e " + shlex.quote(str(release)) + "; do sleep 0.02; done\n")
    setup.chmod(0o755)
    approved_file = tracker.project_dir("p1") / "pid-approved.json"
    approved = util.read_json(approved_file)
    approved.setdefault("guarded", {})["merge_check_setup"] = [str(setup)]
    util.write_json(approved_file, approved)
    assert mergecheck.approved_setup("p1") == [str(setup)]
    project = tracker.project("p1")
    project["state"] = "executing"
    tracker.save_project(project)
    monkeypatch.setattr(mergecheck, "is_git_project", lambda project: True)
    monkeypatch.setattr(mergecheck, "approved_repo_paths", lambda project_id: [str(repo)])
    monkeypatch.setattr(mergecheck, "last_stage_approved", lambda project_id: True)
    monkeypatch.setattr(mergecheck, "packages_merged", lambda project_id: True)
    held = {"runs": runs, "release": release, "pids": []}
    yield held
    release.write_text("release\n")
    for pid in held["pids"]:
        try:
            KILLPG(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _setup_runs(held):
    return len(held["runs"].read_text().splitlines()) if held["runs"].exists() else 0


def _tick():
    mergecheck._project_step(tracker.project("p1"))


def test_a_held_real_check_keeps_ownership_while_its_identity_cant_be_read(held_check, monkeypatch):
    _tick()  # starts the real background check
    first = mergecheck.record("p1")
    assert first.get("state") == "running" and first.get("pid")
    held_check["pids"].append(first["pid"])
    assert _wait(lambda: _setup_runs(held_check) == 1), "the check's setup never ran"

    sent = []
    real_killpg, real_kill = os.killpg, os.kill

    def killpg(pgid, sig):
        sent.append(("group", pgid, sig))
        return real_killpg(pgid, sig)

    def kill(pid, sig):
        if sig != 0:
            sent.append(("process", pid, sig))
        return real_kill(pid, sig)
    monkeypatch.setattr(os, "killpg", killpg)
    monkeypatch.setattr(os, "kill", kill)

    real_lookup = util.process_start
    monkeypatch.setattr(util, "process_start", lambda pid: None if pid == first["pid"] else real_lookup(pid))
    _tick()
    _tick()  # two ticks while the identity can't be read
    during = mergecheck.record("p1")
    assert sent == []
    assert util.pid_state(first["pid"]) is True
    assert _setup_runs(held_check) == 1
    assert {key: during.get(key) for key in ("id", "pid", "process_started_at", "revision", "state")} == \
        {key: first.get(key) for key in ("id", "pid", "process_started_at", "revision", "state")}
    assert len([row for row in state.alerts() if row.get("kind") == mergecheck.UNCERTAIN_KIND]) == 1

    monkeypatch.setattr(util, "process_start", real_lookup)
    _tick()  # the lookup works again: verifiably running, within the timeout, so left to run
    assert mergecheck.record("p1").get("id") == first["id"] and mergecheck.record("p1").get("pid") == first["pid"]

    held_check["release"].write_text("release\n")
    result = mergecheck.result_path(first["id"])
    assert _wait(result.exists), "the held check wrote no result after its release"
    _tick()
    record = mergecheck.record("p1")
    assert record.get("id") == first["id"] and record.get("state") == "passed"
    assert "pid" not in record and "process_started_at" not in record
    assert _setup_runs(held_check) == 1 and sent == []
