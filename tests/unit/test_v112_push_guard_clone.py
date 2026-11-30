"""v1.1.2: `ygg push-guard` runs in the client, so a registered lane clone named to it is checked against its
registered home, as the pre-push hook does; a repo that is not a registered clone is checked as named."""

import io

from test_v111_clone_hooks import LANE, _git, tree  # noqa: F401  (shared fixture)

from yggdrasil import gitops, lanecheck


def _capture(monkeypatch):
    seen = []
    monkeypatch.setattr(gitops, "push_guard", lambda repo, remote, text, url=None: seen.append(repo) or (0, ""))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    return seen


def test_a_registered_clone_is_checked_against_its_home(tree, monkeypatch):
    seen = _capture(monkeypatch)
    assert gitops.main_push_guard(str(tree["clone"]), "origin", "/x/remote.git") == 0
    [repo] = seen
    assert lanecheck.clone_home(repo) == str(tree["home"])
    assert gitops.repo_home(repo) == str(tree["home"].resolve())


def test_a_worktree_lane_is_checked_as_named(tree, monkeypatch):
    worktree = tree["tmp"] / "wt"
    _git(tree["home"], "worktree", "add", "-q", str(worktree), LANE)
    seen = _capture(monkeypatch)
    gitops.main_push_guard(str(worktree), "origin")
    assert seen == [str(worktree)] and lanecheck._CLONES == {}


def test_a_path_that_is_no_repo_is_passed_on_unchanged(tree, monkeypatch):
    seen = _capture(monkeypatch)
    gitops.main_push_guard(str(tree["tmp"] / "missing"), "origin")
    assert seen == [str(tree["tmp"] / "missing")]
