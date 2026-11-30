"""v1.1.2: every field the Linear adapter decodes from an issue's YAML is redacted right before it goes into a
mutation: the issue title, its labels and each record and comment posted as a Linear comment. A YAML-quoted value
(a doubled `'`) can hide a secret from the plain-text redaction of the serialized record, so the decoded text is
redacted again on its own."""

import pytest

from yggdrasil import tracker, util
from yggdrasil.linear import adapter

NAME = "REFRESH" + "_TOKEN"
TITLE, RECORD, COMMENT, LABEL = "a" * 20, "b" * 20, "c" * 20, "d" * 20
ISSUE = ("---\n"
         "kind: issue\n"
         "title: '''" + NAME + "'': ''" + TITLE + "'''\n"
         "labels:\n- '''" + NAME + "'': ''" + LABEL + "'''\n"
         "---\n\n## Records\n\n"
         "```yaml\nkind: criteria\nbody: '''" + NAME + "'': ''" + RECORD + "'''\n```\n\n"
         "## Comments\n\n"
         "```yaml\nkind: note\nby: pm1\nnote: '''" + NAME.lower() + "'': ''" + COMMENT + "'''\n```\n\n")


@pytest.fixture
def sent(pid_world, monkeypatch):
    calls = []

    def gql(operation, query, variables=None):
        calls.append((operation, variables))
        if operation == "YggIssueCreate":
            return {"issueCreate": {"success": True, "issue": {"id": "iss-9", "identifier": "P-9",
                                                               "updatedAt": "t1"}}}
        if operation == "YggComment":
            return {"commentCreate": {"success": True}}
        raise AssertionError(operation)
    labels = []
    monkeypatch.setattr(adapter, "gql", gql)
    monkeypatch.setattr(adapter, "pages", lambda *args: [])
    monkeypatch.setattr(adapter, "team_id", lambda: "team")
    monkeypatch.setattr(adapter, "project_id", lambda name, programme=None: "proj-1")
    monkeypatch.setattr(adapter, "label_id", lambda name: labels.append(name) or "label-" + str(len(labels)))
    monkeypatch.setattr(adapter, "_register", lambda *args: None)
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(tracker, "root", lambda: adapter.cache_root())
    return calls, labels


def test_the_example_passes_plain_text_redaction_unchanged():
    assert util.redact(ISSUE) == ISSUE  # the doubled quotes hide every value from the plain-text reading


def test_the_title_labels_and_comment_bodies_sent_to_linear_are_redacted(sent):
    calls, labels = sent
    path = adapter.cache_root() / "projects" / "p1" / "issues" / "WP-9.md"
    tracker.write_text(path, ISSUE)
    [(_, created)] = [call for call in calls if call[0] == "YggIssueCreate"]
    title = created["input"]["title"]
    assert TITLE not in title and title == "WP-9 '" + NAME + "': '[REDACTED]'"
    assert all(LABEL not in label for label in labels) and "'" + NAME + "': '[REDACTED]'" in labels
    bodies = [variables["input"]["body"] for operation, variables in calls if operation == "YggComment"]
    assert len(bodies) == 2
    assert RECORD not in bodies[0] and "'" + NAME + "': '[REDACTED]'" in bodies[0]
    assert COMMENT not in bodies[1] and "[REDACTED]" in bodies[1]
    assert util.read_text(path) == ISSUE  # the cache holds exactly what Linear was given as the description
