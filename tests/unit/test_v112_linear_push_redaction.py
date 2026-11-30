"""v1.1.2: with the Linear tracker, every tracker write is redacted before it is pushed, so the copy Linear holds is
as redacted as the local cache, whichever command wrote the text. A write the caller marked verbatim is pushed as
given."""

import json

import pytest

from yggdrasil import tracker
from yggdrasil.linear import adapter

KEY = "lin_" + "api_" + "k" * 30
REFRESH = "r" * 12 + "-" + "s" * 12


@pytest.fixture
def pushed(pid_world, monkeypatch):
    sent = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, text: sent.append((relative, text)) or {})
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    return sent


def test_write_text_redacts_a_frontmatter_value_before_the_push(pushed):
    path = tracker.project_dir("p1") / "routemap.md"
    text = "---\nowner: pm1\nnote: " + KEY + "\n---\n# Route map\nrefresh_token: " + REFRESH + "\n"
    tracker.write_text(path, text)
    [(relative, sent)] = pushed
    assert relative == "projects/p1/routemap.md"
    assert KEY not in sent and REFRESH not in sent and "owner: pm1" in sent and "# Route map" in sent
    assert path.read_text() == sent


def test_write_json_redacts_before_the_push(pushed):
    path = tracker.project_dir("p1") / "note.json"
    tracker.write_json(path, {"id": "n1", "body": "use " + KEY, "tokens": {"refresh_token": REFRESH}})
    [(_, sent)] = pushed
    assert KEY not in sent and REFRESH not in sent and json.loads(sent)["id"] == "n1"
    assert path.read_text() == sent


def test_a_verbatim_write_is_pushed_as_given(pushed):
    path = tracker.project_dir("p1") / "kept.json"
    text = json.dumps({"id": "k1", "kept": KEY}) + "\n"
    tracker.write_text(path, text, verbatim=True)
    assert pushed == [("projects/p1/kept.json", text)]
    assert path.read_text() == text


def test_the_files_tracker_still_redacts_the_stored_file(pid_world):
    path = tracker.project_dir("p1") / "plain.md"
    tracker.write_text(path, "note: " + KEY + "\n")
    assert KEY not in path.read_text()


def test_the_cache_stores_exactly_the_text_linear_accepted(pushed):
    # 19 characters before redaction; the key prefix's replacement makes the value 21 long. Redaction runs to its
    # fixed point, so the value is hidden whole once, and the cache holds exactly that.
    original = '{"REFRESH_TOKEN": "' + "lin_" + "api_" + " " + "!" * 10 + '"}\n'
    path = tracker.project_dir("p1") / "token.json"
    tracker.write_text(path, original)
    [(_, sent)] = pushed
    assert sent == '{"REFRESH_TOKEN": "[REDACTED]"}\n'
    assert path.read_text() == sent
