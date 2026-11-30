"""v1.1.2: an issue is redacted as it is rendered, each string of its header, records and comments on its own
before the YAML dump, so a secret YAML would quote (a doubled `'`) is hidden in the issue Linear holds and in the
local copy alike. The rendered text is written and pushed as it is, so the two are equal. An issue with no
secret-shaped value renders exactly as before."""

import pytest
import yaml

from yggdrasil import tracker, util
from yggdrasil.linear import adapter

NAME = "REFRESH" + "_TOKEN"
TITLE, LABEL, RECORD, COMMENT = "a" * 20, "d" * 20, "b" * 20, "c" * 20
SECRETS = (TITLE, LABEL, RECORD, COMMENT)


def _quoted(value):
    return "'" + NAME + "': '" + value + "'"


def _issue():
    return tracker.Issue("p1", "WP-9", {"kind": "issue", "title": _quoted(TITLE), "labels": [_quoted(LABEL)]},
                         [{"kind": "criteria", "body": _quoted(RECORD)}],
                         [{"kind": "note", "by": "pm1", "note": _quoted(COMMENT.lower())}])


def _old_render(issue):
    """The rendering before v1.1.2 redacted values first."""
    text = "---\n" + util.dump_yaml(issue.header) + "---\n"
    if issue.body.strip():
        text += "\n" + util.escape_sections(issue.body.strip("\n")) + "\n"
    text += "\n## Records\n\n"
    for record in issue.records:
        text += "```yaml\n" + util.dump_yaml(record) + "```\n\n"
    text += "## Comments\n\n"
    for comment in issue.comments:
        text += "```yaml\n" + util.dump_yaml(comment) + "```\n\n"
    return text


def test_the_yaml_quoted_form_hides_every_value_from_a_plain_text_reading():
    old = _old_render(_issue())
    assert "title: '''" + NAME + "'': ''" + TITLE + "'''" in old  # the QA's example form
    assert util.redact(old) == old


def test_the_rendered_issue_holds_no_unredacted_value(pid_world):
    text = _issue().render()
    assert not any(secret in text for secret in SECRETS)
    parsed = tracker.parse_issue("p1", "WP-9", text)
    assert parsed.header["title"] == _quoted("[REDACTED]") and parsed.header["labels"] == [_quoted("[REDACTED]")]
    assert parsed.records == [{"kind": "criteria", "body": _quoted("[REDACTED]")}]
    assert parsed.comments == [{"kind": "note", "by": "pm1", "note": _quoted("[REDACTED]")}]


def test_the_text_pushed_to_linear_and_the_local_copy_are_equal(pid_world, monkeypatch):
    sent = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, text: sent.append((relative, text)) or {})
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    issue = _issue()
    issue.save()
    [(relative, pushed)] = sent
    assert relative == "projects/p1/issues/WP-9.md"
    assert pushed == issue.render() and issue.path.read_text() == pushed
    assert not any(secret in pushed for secret in SECRETS)


@pytest.mark.parametrize("body", ["", "Plain notes.\n## Records\nnot a section\n", "Ünïcode, a list:\n- one\n"])
def test_an_ordinary_issue_renders_byte_for_byte_as_before(pid_world, body):
    issue = tracker.Issue("p1", "WP-3", {"kind": "decision", "title": "Pick the merge order", "labels": ["std:v1"],
                                         "milestone": 2, "standard_version": 1, "parent": "WP-1",
                                         "question": "Merge 'alpha' before \"beta\"?"},
                          [{"kind": "criteria", "at": "2026-11-28T10:00:00Z", "body": "two lines\nof text"}],
                          [{"kind": "note", "by": "pm1", "text": "ok: done, see WP-2"}], body)
    assert issue.render() == _old_render(issue)
    assert yaml.safe_load(issue.render().split("---\n")[1])["question"] == "Merge 'alpha' before \"beta\"?"


# ---------------------------------------------------------------- shared and recursive YAML values

SHARED = ("---\nid: WP-5\nkind: issue\ntitle: Pick one\noptions: &choices [alpha, beta]\noptions_copy: *choices\n"
          "---\n\n## Records\n\n## Comments\n\n")


def test_a_shared_yaml_list_renders_as_one_anchor_and_alias_byte_for_byte_as_before(pid_world):
    issue = tracker.parse_issue("p1", "WP-5", SHARED)
    assert issue.header["options"] is issue.header["options_copy"]
    rendered = issue.render()
    assert rendered == _old_render(issue)
    assert "&id001" in rendered and "*id001" in rendered


def test_a_shared_mapping_across_records_keeps_its_identity(pid_world):
    shared = {"by": "pm1", "note": "same"}
    issue = tracker.Issue("p1", "WP-6", {"kind": "issue", "title": "t", "a": shared, "b": shared})
    assert issue.render() == _old_render(issue)
    copied = util.redact_data(issue.header)
    assert copied["a"] is copied["b"] and copied["a"] is not shared


def test_a_recursive_yaml_mapping_renders_without_a_recursion_error(pid_world):
    text = SHARED.replace("options_copy: *choices\n", "options_copy: *choices\nmetadata: &m {self: *m}\n")
    issue = tracker.parse_issue("p1", "WP-5", text)
    assert issue.header["metadata"]["self"] is issue.header["metadata"]
    rendered = issue.render()
    assert rendered == _old_render(issue)
    again = tracker.parse_issue("p1", "WP-5", rendered)
    assert again.header["metadata"]["self"] is again.header["metadata"]


def test_a_recursive_list_is_copied_once(pid_world):
    loop = ["x"]
    loop.append(loop)
    copied = util.redact_data(loop)
    assert copied[0] == "x" and copied[1] is copied
