"""v1.1.2: JSON written by Yggdrasil is redacted one string value at a time before it is serialized, and the
serialized text is written and pushed as it is. A plain-text pass over the serialized form could read across a
JSON escape: it would hide a value under 20 characters that only serialization lengthened, and could leave a
backslash before a closing quote, which breaks the JSON."""

import json

import pytest

from yggdrasil import lifecycle, tracker, util
from yggdrasil.linear import adapter

NAME = "'REFRESH_TOKEN': "
# Each value has 19 literal characters, so it is kept; serialized, each is 20 or more characters long.
SHORT = {
    "two-backslashes": "a" * 17 + "\\" * 2,
    "tab": "a" * 18 + "\t",
    "accent": "a" * 18 + "é",
}
LONG = "a" * 18 + "\\" * 2


def _data(value):
    return {"id": "n1", "body": NAME + value, "next": 1}


def test_the_values_have_the_lengths_they_claim():
    assert {len(value) for value in SHORT.values()} == {19}
    assert all(len(json.dumps(value)) - 2 >= 20 for value in SHORT.values())
    assert len(LONG) == 20


@pytest.mark.parametrize("case", sorted(SHORT))
def test_util_write_json_keeps_a_short_value_and_valid_json(pid_world, tmp_path, case):
    path = tmp_path / "record.json"
    util.write_json(path, _data(SHORT[case]))
    assert json.loads(path.read_text()) == _data(SHORT[case])


@pytest.mark.parametrize("case", sorted(SHORT))
def test_util_append_line_keeps_a_short_value_and_valid_json(pid_world, tmp_path, case):
    path = tmp_path / "log.jsonl"
    util.append_line(path, _data(SHORT[case]))
    assert json.loads(path.read_text()) == _data(SHORT[case])


@pytest.mark.parametrize("case", sorted(SHORT))
def test_a_local_json_record_keeps_a_short_value_and_valid_json(pid_world, tmp_path, case):
    path = tmp_path / "local.json"
    lifecycle.write_local(path, _data(SHORT[case]))
    assert json.loads(path.read_text()) == _data(SHORT[case])


@pytest.mark.parametrize("case", sorted(SHORT))
def test_the_files_tracker_keeps_a_short_value_and_valid_json(pid_world, case):
    path = tracker.project_dir("p1") / "note.json"
    tracker.write_json(path, _data(SHORT[case]))
    assert json.loads(path.read_text()) == _data(SHORT[case])


@pytest.mark.parametrize("case", sorted(SHORT))
def test_the_linear_tracker_pushes_and_caches_a_short_value_as_valid_json(pid_world, monkeypatch, case):
    sent = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, text: sent.append(text) or {})
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    path = tracker.project_dir("p1") / "note.json"
    tracker.write_json(path, _data(SHORT[case]))
    [pushed] = sent
    assert json.loads(pushed) == _data(SHORT[case])
    assert path.read_text() == pushed


def test_a_value_of_20_characters_is_still_hidden_and_the_json_stays_valid(pid_world, tmp_path):
    path = tmp_path / "record.json"
    util.write_json(path, _data(LONG))
    assert json.loads(path.read_text()) == _data("[REDACTED]")
    tracker.write_json(tracker.project_dir("p1") / "long.json", _data(LONG))
    assert json.loads((tracker.project_dir("p1") / "long.json").read_text()) == _data("[REDACTED]")

