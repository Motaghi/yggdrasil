"""Every git path reads the repository's object format: a SHA-256 home passes home validation, the zero id in
pre-push and reference-transaction lines has the format's length, and the cancel preview's blob ids are computed
in the repository's format. A SHA-1 home behaves as before (v1.1.2, AC-17 and AC-35)."""

import subprocess

import pytest

from yggdrasil import cancel, gitops, hooks, util


def _git(*args, cwd=None, data=None):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=E",
                           "-c", "user.email=e@example.invalid", *args], cwd=cwd, capture_output=True,
                          input=data, check=True).stdout.decode().strip()


@pytest.fixture(params=["sha1", "sha256"])
def repo(request, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "user-home"))
    (tmp_path / "user-home").mkdir()
    path = tmp_path / "home"
    _git("init", "-q", "--initial-branch=main", "--object-format=" + request.param, str(path))
    (path / "a.txt").write_text("a\n")
    _git("add", "a.txt", cwd=path)
    _git("commit", "-q", "-m", "a", cwd=path)
    return str(path), request.param


def test_the_format_and_its_zero_id_are_read_from_the_repository(repo):
    path, fmt = repo
    assert util.object_format(path) == fmt
    assert util.zero_id(path) == "0" * {"sha1": 40, "sha256": 64}[fmt]


def test_home_validation_allows_the_object_format_extension(repo):
    path, _ = repo
    assert util.repository_helpers(path) == []
    assert util.repository_helpers(path, agents=True) == []


def test_any_other_extension_is_still_refused(repo):
    path, _ = repo
    _git("config", "extensions.partialclone", "origin", cwd=path)
    assert "extensions.partialclone" in util.repository_helpers(path)


def test_an_unknown_object_format_value_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "odd"
    _git("init", "-q", str(path))
    (path / ".git" / "config").write_text("[core]\n\trepositoryformatversion = 1\n[extensions]\n"
                                          "\tobjectformat = md5\n")
    found = util.repository_helpers(str(path))
    assert len(found) == 1 and "extensions.objectformat" in found[0]


def test_a_deletion_with_the_formats_zero_id_is_denied(repo):
    path, _ = repo
    zero = util.zero_id(path)
    head = _git("rev-parse", "HEAD", cwd=path)
    assert gitops.check_ref(path, "refs/heads/x", zero, "refs/heads/ygg/p/lane/tl1", head) == \
        "deletion of refs/heads/ygg/p/lane/tl1 is denied"
    assert gitops.check_ref(path, "(delete)", zero, "refs/heads/ygg/p/lane/tl1", head) == \
        "deletion of refs/heads/ygg/p/lane/tl1 is denied"


def test_a_sha1_zero_id_in_a_sha256_repository_is_still_a_denied_deletion(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "h"
    _git("init", "-q", "--object-format=sha256", str(path))
    assert gitops.check_ref(str(path), "refs/heads/x", "0" * 40, "refs/heads/ygg/p/lane/tl1", "0" * 64) == \
        "deletion of refs/heads/ygg/p/lane/tl1 is denied"


@pytest.mark.parametrize("text", [b"", b"hello\n", bytes(range(256)) * 3])
def test_cancel_blob_ids_match_git_in_the_repositorys_format(repo, text, tmp_path):
    path, fmt = repo
    expected = _git("hash-object", "--stdin", cwd=path, data=text)
    assert cancel._blob(text, fmt) == expected
    assert util.blob_id(text, fmt) == expected


def test_a_file_state_in_a_sha256_checkout_matches_its_index(repo):
    path, fmt = repo
    from pathlib import Path
    staged = _git("ls-files", "-s", "a.txt", cwd=path).split()[1]
    assert cancel._file_state(Path(path), "a.txt", fmt) == ("100644", staged)


def test_a_full_sha256_commit_id_is_a_revision_word():
    assert hooks.REVISION.match("a" * 64)
    assert hooks.REVISION.match("a" * 40)
    assert not hooks.REVISION.match("a" * 65)


def test_a_format_git_cannot_read_fails_closed(tmp_path, monkeypatch):
    with pytest.raises(util.YggError) as error:
        util.object_format(tmp_path)
    assert error.value.code == util.EXIT_REFUSED
    with pytest.raises(util.YggError):
        util.zero_id(tmp_path)
    monkeypatch.setattr(gitops, "_repo_entry", lambda project, repo: {"path": str(tmp_path)})  # an approved repo
    assert gitops.check_ref(str(tmp_path), "refs/heads/x", "1" * 40, "refs/heads/ygg/p/lane/tl1", "0" * 40) == \
        "the object format of " + str(tmp_path) + " can't be read"


def test_a_repo_no_approved_pid_names_is_denied_before_its_format_is_read(tmp_path, monkeypatch):
    """`ygg push-guard / origin` with GIT_DIR pointing elsewhere: `/` is named by no approved PID, and that is the
    denial, before any read of its object format."""
    monkeypatch.setattr(gitops, "_repo_entry", lambda project, repo: None)
    monkeypatch.setattr(util, "zero_id", lambda repo: pytest.fail("the format was read first"))
    assert gitops.check_ref("/", "refs/heads/x", "1" * 40, "refs/heads/ygg/p/lane/tl1", "0" * 40) == \
        "destination refs/heads/ygg/p/lane/tl1 belongs to project p, which has no approved PID naming this repo"


@pytest.mark.parametrize("zero", ["0" * 40, "0" * 64])
def test_a_deletion_is_denied_before_anything_else_in_either_format(zero, monkeypatch):
    monkeypatch.setattr(gitops, "_repo_entry", lambda project, repo: None)
    monkeypatch.setattr(util, "zero_id", lambda repo: pytest.fail("the format was read first"))
    assert gitops.check_ref("/", "refs/heads/x", zero, "refs/heads/ygg/p/lane/tl1", "0" * 40) == \
        "deletion of refs/heads/ygg/p/lane/tl1 is denied"


def test_a_new_branch_range_in_an_envelope_starts_with_the_formats_zero_id(repo):
    from yggdrasil import envelopes
    path, fmt = repo
    head = _git("rev-parse", "HEAD", cwd=path)
    snapshot = {"ref_snapshot": [{"repo": path, "branch": "main", "sha": head}]}
    _git("branch", "ygg/p1/lane/tl1", cwd=path)
    ranges, flags = envelopes.commit_ranges({"id": "p1"}, snapshot)
    zero = "0" * {"sha1": 40, "sha256": 64}[fmt]
    assert {"repo": path, "branch": "ygg/p1/lane/tl1", "range": zero + ".." + head} in ranges
    assert "created-since-snapshot: ygg/p1/lane/tl1 in " + path in flags
