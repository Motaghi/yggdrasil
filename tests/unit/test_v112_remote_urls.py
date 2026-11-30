"""v1.1.2: approved remote URLs carry no password; approval, the box's config and the push guard all use and
compare the stripped forms."""

import subprocess

import pytest

from yggdrasil import clones, gitops
from yggdrasil.gitops import normal_url, remote_urls, strip_userinfo

SECRET = "s3cret-" + "tok"


@pytest.mark.parametrize("given,stripped", [
    ("https://bob:" + SECRET + "@example.test/org/repo.git", "https://example.test/org/repo.git"),
    ("https://bob@example.test/org/repo.git", "https://example.test/org/repo.git"),
    ("HTTP://bob:" + SECRET + "@example.test:8443/org/repo", "HTTP://example.test:8443/org/repo"),
    ("https://example.test/org/repo.git", "https://example.test/org/repo.git"),
    ("https://example.test/a@b/repo.git", "https://example.test/a@b/repo.git"),
    ("ssh://git:" + SECRET + "@example.test/org/repo.git", "ssh://git@example.test/org/repo.git"),
    ("ssh://git@example.test/org/repo.git", "ssh://git@example.test/org/repo.git"),
    ("ssh://:" + SECRET + "@example.test/org/repo.git", "ssh://example.test/org/repo.git"),
    ("git@example.test:org/repo.git", "git@example.test:org/repo.git"),
    ("https://bob:p@ss@example.test/org/repo.git", "https://example.test/org/repo.git"),
])
def test_a_network_url_loses_its_password(given, stripped):
    assert strip_userinfo(given) == stripped
    assert normal_url(given) == stripped.rstrip("/")


def test_remote_urls_record_the_stripped_origin(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                    "https://bob:" + SECRET + "@example.test/org/repo.git"], check=True)
    found = remote_urls(repo)
    assert found == {"origin": ["https://example.test/org/repo.git"]}
    assert SECRET not in repr(found)


def _approved(monkeypatch, urls):
    monkeypatch.setattr(gitops, "_recorded_for", lambda project, repo, field: {"origin": urls})
    monkeypatch.setattr(gitops, "repo_home", lambda repo: repo)


@pytest.mark.parametrize("recorded", [["https://example.test/org/repo.git"],
                                      ["https://bob:" + SECRET + "@example.test/org/repo.git"]])
def test_the_guard_compares_the_stripped_forms(monkeypatch, recorded):
    _approved(monkeypatch, recorded)
    assert gitops.check_url("p1", "/home", "https://bob:" + SECRET + "@example.test/org/repo.git") is None
    assert gitops.check_url("p1", "/home", "https://example.test/org/repo.git") is None
    assert gitops.check_url("p1", "/home", "https://alice:other@example.test/org/repo.git") is None


def test_a_refused_destination_never_shows_its_password(monkeypatch):
    _approved(monkeypatch, ["https://example.test/org/repo.git"])
    problem = gitops.check_url("p1", "/home", "https://bob:" + SECRET + "@elsewhere.test/org/repo.git")
    assert "is not the approved remote" in problem and SECRET not in problem
    assert "https://elsewhere.test/org/repo.git" in problem


@pytest.mark.parametrize("recorded,written", [
    ("https://bob:" + SECRET + "@example.test/org/repo.git", "https://example.test/org/repo.git"),
    ("git@example.test:org/repo.git", "git@example.test:org/repo.git"),
])
def test_the_box_config_gets_the_stripped_url(monkeypatch, recorded, written):
    monkeypatch.setattr(gitops, "_recorded_for", lambda project, home, field: {"origin": [recorded]})
    assert clones.approved_remote("p1", "/home") == written


# ---------------------------------------------------------------- a recorded local path is not resolved again (n8)

def test_a_recorded_local_path_is_compared_as_recorded(tmp_path, monkeypatch):
    approved = tmp_path / "approved.git"
    approved.mkdir()
    elsewhere = tmp_path / "elsewhere.git"
    elsewhere.mkdir()
    recorded = str(approved.resolve())
    _approved(monkeypatch, [recorded])
    assert gitops.check_url("p1", "/home", recorded) is None
    # The recorded path is replaced by a link to another folder after the approval.
    approved.rmdir()
    approved.symlink_to(elsewhere)
    problem = gitops.check_url("p1", "/home", str(elsewhere))
    assert problem is not None and "is not the approved remote" in problem


def test_a_recorded_network_url_keeps_its_stripped_form(monkeypatch):
    _approved(monkeypatch, ["https://bob:" + SECRET + "@example.test/org/repo.git/"])
    assert gitops.check_url("p1", "/home", "https://example.test/org/repo.git") is None
