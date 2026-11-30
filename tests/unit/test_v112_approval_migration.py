"""v1.1.2: an approval recorded before v1.1.2 whose `remote_at_approval` holds credentials is stripped in memory by
every reader, and rewritten (that field only, atomically, under the journal lock, through the selected tracker)
by the first trusted, writable user or conductor command. Sandbox-local readers write nothing and take no lock."""

import json

import pytest

from yggdrasil import clones, commands, gitops, tracker, util

SECRET = "s3cret-" + "tok"
CREDENTIALED = "https://bob:" + SECRET + "@example.test/org/repo.git"
STRIPPED = "https://example.test/org/repo.git"
HOME = "/homes/repo-a"


@pytest.fixture
def world(pid_world):
    return pid_world  # conftest's small world


def _record():
    return {"schema": "ygg.pid-approved.v1", "project": "old-p1", "approved_at": "2026-11-01T10:00:00Z",
            "actor": "user", "standard_version": "x", "guarded": {"repos": [{"path": HOME}]},
            "main_at_approval": {HOME: "a" * 40},
            "remote_at_approval": {HOME: {"origin": [CREDENTIALED], "mirror": ["git@example.test:org/repo.git"]}}}


@pytest.fixture
def approval(world):
    path = tracker.project_dir("old-p1") / "pid-approved.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_record(), indent=2) + "\n")
    return path


def _remotes(path):
    return json.loads(path.read_text())["remote_at_approval"]


def test_every_reader_strips_in_memory_and_writes_nothing(approval):
    before = approval.read_bytes()
    found = commands.approved_pid("old-p1")
    assert found["remote_at_approval"][HOME]["origin"] == [STRIPPED]
    assert SECRET not in json.dumps(found)
    assert approval.read_bytes() == before


def test_a_trusted_user_command_rewrites_only_that_field(approval):
    assert commands.migrate_approved_remotes("status") == ["old-p1"]
    data = json.loads(approval.read_text())
    expected = _record()
    expected["remote_at_approval"][HOME]["origin"] = [STRIPPED]
    assert data == expected
    assert SECRET not in approval.read_text()


def test_ygg_status_by_the_user_rewrites_the_record(approval):
    from yggdrasil import cli
    cli.main(["status"])
    assert _remotes(approval)[HOME]["origin"] == [STRIPPED]


def test_a_second_run_changes_nothing(approval):
    commands.migrate_approved_remotes("status")
    after = approval.read_bytes()
    assert commands.migrate_approved_remotes("status") == []
    assert approval.read_bytes() == after


def test_the_rewrite_holds_the_journal_lock_and_writes_atomically(approval, monkeypatch):
    seen = []
    real_locked, real_write = util.locked, util.atomic_write

    def locked(*args, **kwargs):
        seen.append(("lock", args[0] if args else kwargs.get("name", "journal")))
        return real_locked(*args, **kwargs)

    def atomic(path, text, *rest, **kwargs):
        seen.append(("write", str(path), util._held()[0].get("journal", 0) > 0))
        return real_write(path, text, *rest, **kwargs)
    monkeypatch.setattr(util, "locked", locked)
    monkeypatch.setattr(util, "atomic_write", atomic)
    commands.migrate_approved_remotes("status")
    assert ("lock", "journal") in seen
    assert ("write", str(approval), True) in seen


def test_a_linear_tracker_gets_the_rewrite_through_linear(approval, monkeypatch):
    from yggdrasil.linear import adapter
    pushed = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, text: pushed.append((relative, text)) or "rev-2")
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    assert commands.migrate_approved_remotes("status") == ["old-p1"]
    [(relative, text)] = pushed
    assert relative == "projects/old-p1/pid-approved.json" and SECRET not in text and STRIPPED in text


def test_a_failed_write_leaves_the_record_and_readers_still_strip(approval, monkeypatch):
    before = approval.read_bytes()

    def broken(path, text, **kwargs):
        raise util.YggError(util.EXIT_TRACKER, "tracker write failed: disk full")
    monkeypatch.setattr(tracker, "write_text", broken)
    assert commands.migrate_approved_remotes("status") == []
    assert approval.read_bytes() == before
    assert commands.approved_pid("old-p1")["remote_at_approval"][HOME]["origin"] == [STRIPPED]


def test_a_read_only_tracker_leaves_the_record_for_later(approval, monkeypatch):
    before = approval.read_bytes()
    monkeypatch.setattr(tracker, "ensure_writable",
                        lambda: (_ for _ in ()).throw(util.YggError(util.EXIT_TRACKER, "not writable")))
    assert commands.migrate_approved_remotes("launch") == []
    assert approval.read_bytes() == before


# ---------------------------------------------------------------- sandbox-local readers (AC-34)

@pytest.mark.parametrize("command", ["lane-check", "push-guard", "hook"])
def test_sandbox_readers_never_rewrite(approval, monkeypatch, command):
    monkeypatch.setattr(commands, "_rewrite_approved_remote", lambda path: pytest.fail("a sandbox reader wrote"))
    assert commands.migrate_approved_remotes(command) == []


def test_an_agent_or_a_relayed_call_never_rewrites(approval, monkeypatch):
    monkeypatch.setattr(commands, "_rewrite_approved_remote", lambda path: pytest.fail("an agent call wrote"))
    monkeypatch.setenv("YGG_NODE", "pm1tl1")
    assert commands.migrate_approved_remotes("status") == []
    monkeypatch.delenv("YGG_NODE")
    monkeypatch.setenv("YGG_VIA_RELAY", "act-0001")
    assert commands.migrate_approved_remotes("status") == []


@pytest.mark.parametrize("command", ["stop", "pause", "resume"])
def test_the_safety_commands_never_wait_on_the_lock_for_it(approval, monkeypatch, command):
    monkeypatch.setattr(commands, "_rewrite_approved_remote", lambda path: pytest.fail("a safety command wrote"))
    assert commands.migrate_approved_remotes(command) == []


def _deny_writes(monkeypatch):
    """A deterministic denied-write fault: any write or lock attempt fails the test."""
    def denied(*args, **kwargs):
        pytest.fail("a lane-local reader attempted a write or a lock")
    for module, name in ((util, "atomic_write"), (util, "write_json"), (util, "locked"), (tracker, "write_text"),
                         (tracker, "write_json"), (tracker, "ensure_writable")):
        monkeypatch.setattr(module, name, denied)


def test_the_push_guard_comparison_keeps_the_allowance_and_writes_nothing(approval, monkeypatch):
    before = approval.read_bytes()
    monkeypatch.setattr(gitops, "repo_home", lambda repo: HOME)
    _deny_writes(monkeypatch)
    assert gitops.check_url("old-p1", HOME, STRIPPED) is None
    assert gitops.check_url("old-p1", HOME, CREDENTIALED) is None
    problem = gitops.check_url("old-p1", HOME, "https://example.test/org/other.git")
    assert "is not the approved remote" in problem and SECRET not in problem
    assert approval.read_bytes() == before


def test_the_box_config_and_the_recorded_base_are_read_without_a_write(approval, monkeypatch):
    before = approval.read_bytes()
    monkeypatch.setattr(gitops, "repo_home", lambda repo: HOME)
    _deny_writes(monkeypatch)
    assert clones.approved_remote("old-p1", HOME) == STRIPPED
    assert gitops.trusted_base("old-p1", HOME) == "a" * 40
    assert approval.read_bytes() == before


def test_a_sandbox_reader_neither_makes_nor_re_modes_the_state_root(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    root.chmod(0o555)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    monkeypatch.setattr(util, "_READ_ONLY", True)
    attempts = []
    monkeypatch.setattr(util.os, "chmod", lambda *args, **kwargs: attempts.append(("chmod", args)))
    try:
        assert util.state_root() == root
        assert attempts == []
    finally:
        root.chmod(0o700)


def test_a_trusted_command_still_makes_the_state_root_private(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    root.chmod(0o755)
    monkeypatch.setenv("YGG_STATE_ROOT", str(root))
    monkeypatch.setattr(util, "_READ_ONLY", False)
    util.state_root()
    assert root.stat().st_mode & 0o777 == 0o700


# ---------------------------------------------------------------- managed sessions

def test_an_activation_marker_alone_blocks_the_rewrite(approval, monkeypatch):
    monkeypatch.setattr(commands, "_rewrite_approved_remote", lambda path: pytest.fail("a managed session wrote"))
    monkeypatch.setenv("YGG_ACTIVATION", "act-0001")
    assert commands.migrate_approved_remotes("status") == []


def test_a_managed_worktree_alone_blocks_the_rewrite(approval, monkeypatch, tmp_path):
    from yggdrasil import state
    monkeypatch.setattr(commands, "_rewrite_approved_remote", lambda path: pytest.fail("a managed session wrote"))
    worktree = tmp_path / "lane"
    (worktree / "src").mkdir(parents=True)
    (worktree / state.MANAGED_MARKER).write_text("")
    monkeypatch.chdir(worktree / "src")
    assert state.managed_session() and commands.migrate_approved_remotes("status") == []


def test_a_user_verb_refused_as_managed_migrates_nothing_first(approval, monkeypatch, capsys):
    from yggdrasil import cli
    before = approval.read_bytes()
    monkeypatch.setenv("YGG_ACTIVATION", "act-0001")
    assert cli.main(["agents", "allow-standard"]) == util.EXIT_REFUSED
    assert "user-only" in capsys.readouterr().err
    assert approval.read_bytes() == before


# ---------------------------------------------------------------- other fields kept

# A value the v1.1.2 redactor now recognises (`refresh_token=` with 20 characters) that an older version stored.
RECOGNISED = "refresh_" + "token=" + "a" * 20


def _with_setup(path):
    record = _record()
    record["guarded"]["merge_check_setup"] = ["printf", "%s", RECOGNISED]
    text = json.dumps(record, indent=2) + "\n"
    path.write_text(text)
    return text


def test_the_rewrite_keeps_every_other_field_byte_for_byte(approval):
    text = _with_setup(approval)
    assert util.redact(RECOGNISED) != RECOGNISED  # the wider redactor would change it
    assert commands.migrate_approved_remotes("status") == ["old-p1"]
    assert approval.read_text() == text.replace(CREDENTIALED, STRIPPED)
    assert json.loads(approval.read_text())["guarded"]["merge_check_setup"][2] == RECOGNISED


def test_the_linear_rewrite_keeps_every_other_field_byte_for_byte(approval, monkeypatch):
    from yggdrasil.linear import adapter
    text = _with_setup(approval)
    pushed = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, sent: pushed.append(sent) or "rev-2")
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    assert commands.migrate_approved_remotes("status") == ["old-p1"]
    assert pushed == [text.replace(CREDENTIALED, STRIPPED)]
    assert approval.read_text() == text.replace(CREDENTIALED, STRIPPED)


def test_other_tracker_writes_are_still_redacted(world):
    path = tracker.project_dir("p1") / "note.json"
    tracker.write_json(path, {"setup": RECOGNISED})
    assert RECOGNISED not in path.read_text()


def test_a_remote_still_holding_a_credential_after_stripping_is_not_written(approval, monkeypatch):
    before = approval.read_bytes()
    monkeypatch.setattr(commands, "_stripped_remotes", lambda remotes: {HOME: {"origin": ["sk-" + "a" * 40]}})
    assert commands.migrate_approved_remotes("status") == []
    assert approval.read_bytes() == before


# ---------------------------------------------------------------- a failed rewrite says so once (m2)

def test_a_failed_rewrite_prints_one_line_naming_the_project_only(approval, monkeypatch, capsys):
    monkeypatch.setattr(tracker, "write_text", lambda path, text, **kwargs: (_ for _ in ()).throw(
        util.YggError(util.EXIT_TRACKER, "tracker write failed: disk full at " + CREDENTIALED)))
    assert commands.migrate_approved_remotes("status") == []
    err = capsys.readouterr().err
    assert err.splitlines() == ["ygg: the approval record of project old-p1 was not rewritten; it is retried on "
                                "the next command"]
    assert SECRET not in err and "disk full" not in err


def _pull_approval(adapter, monkeypatch, text, updater="app"):
    """One pull of project `old-p1`'s documents, with Linear holding `text` as its approval."""
    node = {"id": "d-a", "title": "pid-approved.json", "content": adapter.encode(text), "updatedAt": "t1",
            "creator": {"id": "app"}, "updatedBy": {"id": updater}}
    monkeypatch.setattr(adapter, "pages", lambda *args: [node])
    monkeypatch.setattr(adapter, "_viewer", lambda: "app")
    skipped = []
    assert adapter._pull_documents("project", "proj-1", "projects/old-p1/", {"app", "authority"}, skipped) == 1
    assert skipped == []
    return (adapter.cache_root() / "projects/old-p1/pid-approved.json").read_bytes()


def test_a_pull_keeps_a_migrated_approval_byte_for_byte_every_time(approval, monkeypatch):
    from yggdrasil.linear import adapter
    _with_setup(approval)
    pushed = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, sent: pushed.append(sent) or "rev-2")
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    assert commands.migrate_approved_remotes("status") == ["old-p1"]
    held = adapter.decode(adapter.encode(pushed[0]))  # what Linear gives back
    first = _pull_approval(adapter, monkeypatch, held)
    second = _pull_approval(adapter, monkeypatch, held)
    assert first == second == held.encode()
    assert json.loads(first)["guarded"]["merge_check_setup"][2] == RECOGNISED
    assert SECRET not in first.decode()


def test_an_approval_an_authority_actor_changed_last_is_still_redacted(approval, monkeypatch):
    from yggdrasil.linear import adapter
    text = _with_setup(approval).replace(CREDENTIALED, STRIPPED)
    cached = _pull_approval(adapter, monkeypatch, text, updater="authority").decode()
    assert RECOGNISED not in cached
    assert json.loads(cached)["guarded"]["merge_check_setup"][2] == "refresh_token=[REDACTED]"
