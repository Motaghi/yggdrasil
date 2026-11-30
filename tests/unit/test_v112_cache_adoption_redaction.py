"""v1.1.2: a cache rebuilt or recovered from Linear holds exactly what Linear holds for text Yggdrasil wrote, and
never malformed JSON. Redaction is idempotent on each path a writer uses (as text, and one JSON value at a time),
and an adopted document is redacted the way its writer redacted it, so a second pass changes nothing. An issue
is adopted only as the text the app wrote and is cached as it is."""

import json

import pytest

from yggdrasil import tracker, util
from yggdrasil.linear import adapter

NAME = "REFRESH" + "_TOKEN"
KEY = "lin_" + "api_"
BACKSLASHES = "'" + NAME + "': " + "a" * 17 + "\\" * 2  # A8-02: 19 characters, longer once serialized
PREFIX = KEY + " " + "!" * 10  # A8-04: 19 characters, longer after its key prefix is replaced
DATA = {"id": "n1", "body": BACKSLASHES, NAME: PREFIX, "note": NAME + ": " + PREFIX, "next": 1}
TEXT = "---\nrevision: 1\n---\n\nnote " + BACKSLASHES + "\n" + NAME + ": " + PREFIX + "\n\"" + NAME + '": "' + \
    PREFIX + '"\n'


# ---------------------------------------------------------------- idempotence

@pytest.mark.parametrize("text", [BACKSLASHES, NAME + ": " + PREFIX, '{"' + NAME + '": "' + PREFIX + '"}', TEXT,
                                  json.dumps(DATA)])
def test_text_redaction_twice_is_redaction_once(text):
    once = util.redact(text)
    assert util.redact(once) == once


def test_value_redaction_twice_is_redaction_once():
    once = util.redact_data(DATA)
    assert util.redact_data(once) == once
    assert once["body"] == BACKSLASHES and once[NAME] == "[REDACTED]"


def test_a_short_quoted_refresh_value_holding_a_key_is_hidden_whole():
    # Unquoted, the value ends at the space, so only the key goes; quoted, the whole value is one value.
    assert util.redact(NAME + ": " + PREFIX) == NAME + ": [REDACTED] " + "!" * 10
    assert util.redact('{"' + NAME + '": "' + PREFIX + '"}') == '{"' + NAME + '": "[REDACTED]"}'


@pytest.mark.parametrize("relative", ["projects/p1/note.json", "_ygg/counters.json"])
def test_written_json_comes_back_byte_for_byte(relative):
    written = util.json_text(DATA, indent=2) + "\n"
    assert adapter.cache_text(relative, written) == written
    assert json.loads(written)["body"] == BACKSLASHES


def test_written_text_comes_back_byte_for_byte():
    written = util.redact(TEXT)
    assert adapter.cache_text("initiatives/alpha/documents/journal.md", written) == written


def test_written_jsonl_comes_back_byte_for_byte():
    written = util.json_text(DATA) + "\n" + util.json_text({"id": "n2"})
    assert adapter.cache_text("projects/p1/log.jsonl", written) == written


def test_a_json_value_yggdrasil_did_not_write_is_redacted_without_cutting_an_escape():
    raw = json.dumps({"id": "n1", "token": KEY + "x" * 30, "body": BACKSLASHES}, indent=4) + "\n"
    cached = adapter.cache_text("projects/p1/note.json", raw)
    assert json.loads(cached) == {"id": "n1", "token": "[REDACTED]", "body": BACKSLASHES}
    assert adapter.cache_text("projects/p1/note.json", cached) == cached


# ---------------------------------------------------------------- what Linear holds, through the tracker

def _as_linear_holds(monkeypatch, write):
    """The text a tracker write pushes to Linear, as Linear gives it back (`decode`)."""
    sent = []
    monkeypatch.setattr(tracker, "selected", lambda: "linear")
    monkeypatch.setattr(adapter, "push", lambda relative, text: sent.append(text) or {})
    monkeypatch.setattr(adapter, "synced", lambda after: None)
    write()
    monkeypatch.undo()
    [text] = sent
    return adapter.decode(adapter.encode(text))


def _node(identifier, title, text):
    return {"id": identifier, "title": title, "content": adapter.encode(text), "updatedAt": "t1",
            "creator": {"id": "app"}, "updatedBy": {"id": "app"}}


@pytest.fixture
def linear_world(pid_world, monkeypatch):
    """What Linear holds for one programme `alpha` and one project `p1`: a project JSON document, the programme
    journal and an issue, each written by the tracker, plus the registry naming them."""
    note = _as_linear_holds(monkeypatch, lambda: tracker.write_json(tracker.project_dir("p1") / "note.json", DATA))
    journal = _as_linear_holds(monkeypatch, lambda: tracker.write_text(
        util.files_root() / "initiatives" / "alpha" / "documents" / "journal.md", TEXT))
    issue = tracker.Issue("p1", "WP-7", {"id": "WP-7", "kind": "issue", "title": BACKSLASHES,
                                         "note": NAME + ": " + PREFIX},
                          [{"kind": "criteria", "body": "'" + NAME + "': '" + PREFIX + "'"}],
                          body='"' + NAME + '": "' + PREFIX + '"\n')
    issue_text = _as_linear_holds(monkeypatch, issue.save)
    registry = {"initiatives": {"alpha": "init-1"}, "projects": {"p1": "proj-1"},
                "issues": {"p1/WP-7": {"linear": "iss-7", "sha256": adapter._sha(issue_text), "updated_at": "t1"}}}
    held = {"note": note, "journal": journal, "issue": issue_text}

    def gql(operation, query, variables=None):
        if operation == "YggViewer":
            return {"viewer": {"id": "app"}}
        if operation == "YggIssueRead":
            return {"issue": {"id": "iss-7", "updatedAt": "t2", "description": adapter.encode(issue_text)}}
        raise AssertionError(operation)

    def pages(operation, query, variables, path):
        if operation == "YggPullDocuments" and variables["id"] == "control":
            return [_node("reg", "_ygg/linear-registry.json", json.dumps(registry) + "\n")]
        if operation == "YggPullDocuments" and variables["id"] == "init-1":
            return [_node("d-j", "journal", journal)]
        if operation == "YggPullDocuments" and variables["id"] == "proj-1":
            return [_node("d-n", "note.json", note)]
        if operation == "YggPullInitiatives":
            return [{"id": "init-1", "name": "alpha", "creator": {"id": "app"}}]
        if operation == "YggPullProjects":
            return [{"id": "proj-1", "name": "p1", "creator": {"id": "app"}}]
        if operation == "YggPullIssues":
            return [{"id": "iss-7", "description": adapter.encode(issue_text), "updatedAt": "t1",
                     "creator": {"id": "app"}}]
        return []
    monkeypatch.setattr(adapter, "gql", gql)
    monkeypatch.setattr(adapter, "pages", pages)
    monkeypatch.setattr(adapter, "project_id", lambda name, programme=None: "control")
    monkeypatch.setattr(adapter, "team_id", lambda: "team")
    return held


def test_the_written_texts_still_hold_the_short_values(linear_world):
    assert json.loads(linear_world["note"])["body"] == BACKSLASHES
    assert "a" * 17 + "\\" * 2 in linear_world["journal"]


def test_a_pull_caches_exactly_what_linear_holds(linear_world):
    counts = adapter.pull()
    assert counts["skipped"] == 0 and counts["issues"] == 1
    cache = adapter.cache_root()
    assert (cache / "projects/p1/note.json").read_text() == linear_world["note"]
    assert json.loads((cache / "projects/p1/note.json").read_text())["body"] == BACKSLASHES
    assert (cache / "initiatives/alpha/documents/journal.md").read_text() == linear_world["journal"]
    assert (cache / "projects/p1/issues/WP-7.md").read_text() == linear_world["issue"]


def test_a_second_pull_changes_nothing(linear_world):
    adapter.pull()
    cache = adapter.cache_root()
    before = {path: path.read_text() for path in cache.rglob("*") if path.is_file() and "_ygg" not in str(path)}
    adapter.pull()
    assert {path: path.read_text() for path in before} == before


def test_recovery_adopts_the_issue_exactly_as_linear_holds_it(linear_world, monkeypatch):
    monkeypatch.setattr(adapter, "_register", lambda *args: None)
    adapter.pull()
    path = adapter.cache_root() / "projects/p1/issues/WP-7.md"
    path.write_text("stale\n")
    with pytest.raises(util.YggError):
        adapter._resolve_issue("p1", "WP-7", "iss-7", "p1/WP-7")
    assert path.read_text() == linear_world["issue"]


@pytest.mark.parametrize("relative, key", [("initiatives/alpha/documents/journal.md", "journal"),
                                           ("projects/p1/note.json", "note")])
def test_adoption_caches_exactly_what_linear_holds(linear_world, relative, key):
    assert adapter._adopt("d-x", relative, _node("d-x", relative, linear_world[key]))
    assert (adapter.cache_root() / relative).read_text() == linear_world[key]


# ---------------------------------------------------------------- a key repeated in a document from Linear

SECRET = "s" * 12 + "-" + "t" * 12  # 25 characters, not a key shape: only the field name marks it


def _no_long_value(cached):
    """No string of 20 or more characters, key or value, survives in the cached JSON text, at any depth."""
    def strings(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)
        elif isinstance(value, str):
            yield value
    return all(len(text) < 20 for text in strings(json.loads(cached)))


@pytest.mark.parametrize("name", ["refresh_token", "REFRESH_TOKEN"])
def test_a_repeated_key_at_the_top_never_keeps_the_raw_text(name):
    raw = '{"id": "n1", "' + name + '": "' + SECRET + '", "' + name + '": "x"}\n'
    assert util.redact_data(json.loads(raw)) == json.loads(raw)  # the parsed reading alone looks clean
    cached = adapter.cache_text("projects/p1/note.json", raw)
    assert SECRET not in cached and _no_long_value(cached)
    assert json.loads(cached) == {"id": "n1", name: "x"}
    assert adapter.cache_text("projects/p1/note.json", cached) == cached


def test_a_repeated_key_nested_never_keeps_the_raw_text():
    raw = ('{"id": "n1", "items": [{"auth": {"refresh_token": "' + SECRET + '", "refresh_token": "x"}}], '
           '"next": 1}\n')
    assert util.redact_data(json.loads(raw)) == json.loads(raw)
    cached = adapter.cache_text("projects/p1/note.json", raw)
    assert SECRET not in cached and _no_long_value(cached)
    assert json.loads(cached)["items"][0]["auth"] == {"refresh_token": "x"}


def test_a_repeated_key_in_a_jsonl_line_never_keeps_that_line():
    clean = util.json_text({"id": "n0", "body": BACKSLASHES})
    raw = clean + '\n{"id": "n1", "refresh_token": "' + SECRET + '", "refresh_token": "x"}\n'
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached and _no_long_value(cached.splitlines()[1])
    assert cached.splitlines()[0] == clean  # a line Yggdrasil wrote is kept byte for byte
    assert json.loads(cached.splitlines()[1]) == {"id": "n1", "refresh_token": "x"}


def test_a_repeated_key_pulled_from_linear_leaves_no_secret_in_the_cache(linear_world, monkeypatch):
    raw = '{"id": "n1", "refresh_token": "' + SECRET + '", "refresh_token": "x"}\n'
    real = adapter.pages

    def pages(operation, query, variables, path):
        if operation == "YggPullDocuments" and variables["id"] == "proj-1":
            return [_node("d-n", "note.json", raw)]
        return real(operation, query, variables, path)
    monkeypatch.setattr(adapter, "pages", pages)
    adapter.pull()
    cached = (adapter.cache_root() / "projects/p1/note.json").read_text()
    assert SECRET not in cached and _no_long_value(cached)


@pytest.mark.parametrize("raw", ['{"id": "n1", "v": "\\ud800", "n": 1e400, "m": 123456789012345678901234567890}\n',
                                 '{"id": "n1", "v": NaN}\n'])
def test_other_shapes_the_parser_accepts_never_hide_a_value(raw):
    cached = adapter.cache_text("projects/p1/note.json", raw)
    assert set(json.loads(cached)) == set(json.loads(raw))
    assert cached == raw  # nothing the parser accepts here can hold a value the reading misses


# ---------------------------------------------------------------- JSONL records end at LF only

LS = " "


def test_a_jsonl_record_holding_a_line_separator_stays_whole_and_unchanged():
    record = util.json_text({"id": "n1", "body": LS + BACKSLASHES, "next": 1}, ensure_ascii=False)
    assert LS in record and record.count("\n") == 0
    text = record + "\n" + util.json_text({"id": "n2"}, ensure_ascii=False) + "\r\n"
    cached = adapter.cache_text("projects/p1/log.jsonl", text)
    assert cached == text
    assert json.loads(cached.split("\n")[0])["body"] == LS + BACKSLASHES


def test_a_jsonl_record_holding_a_line_separator_next_to_a_secret_is_redacted_as_json():
    raw = json.dumps({"id": "n1", "body": "note" + LS + KEY + "x" * 30, "next": 1}, ensure_ascii=False)
    cached = adapter.cache_text("projects/p1/log.jsonl", raw + "\r\n")
    assert cached.endswith("\r\n") and cached.count("\n") == 1
    assert json.loads(cached) == {"id": "n1", "body": "note" + LS + "[REDACTED]", "next": 1}
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


def _read_lines(text):
    """`util.read_lines`' reading: a record per `\n` line; None when a line does not parse."""
    try:
        return [json.loads(line) for line in text.split("\n") if line.strip()]
    except ValueError:
        return None


def _journal_lines(text):
    """The journal reader's reading (`util.normalise_newlines`): a record per CRLF, CR or LF line."""
    try:
        return [json.loads(line) for line in util.normalise_newlines(text).split("\n") if line.strip()]
    except ValueError:
        return None


def test_a_cr_joined_pair_of_records_is_redacted_as_records_and_read_as_before():
    # The second record names the field through a JSON escape, so only its parsed reading shows the field.
    raw = '{"a": "x"}\r{"refresh\\u005ftoken": "' + SECRET + '"}\n'
    assert SECRET in util.redact(raw)  # a plain-text pass misses it
    assert _read_lines(raw) is None and _journal_lines(raw)[1] == {"refresh_token": SECRET}
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached and cached.startswith('{"a": "x"}\r') and cached.endswith("}\n")
    assert _read_lines(cached) is None  # still one invalid line for `read_lines`, as in Linear's text
    assert _journal_lines(cached) == [{"a": "x"}, {"refresh_token": "[REDACTED]"}]
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


@pytest.mark.parametrize("separator", ["\r\n", "\n"])
def test_records_ending_in_crlf_or_lf_are_redacted_as_records(separator):
    raw = '{"a": "x"}' + separator + '{"refresh\\u005ftoken": "' + SECRET + '"}' + separator
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached and cached.startswith('{"a": "x"}' + separator) and cached.endswith(separator)
    assert _read_lines(cached) == _journal_lines(cached) == [{"a": "x"}, {"refresh_token": "[REDACTED]"}]


def test_a_line_without_a_cr_that_does_not_parse_keeps_the_plain_text_reading():
    raw = "not json " + KEY + "x" * 30 + " {broken\n" + util.json_text({"id": "n2"}) + "\n"
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    first, rest = raw.split("\n", 1)
    assert cached == util.redact(first) + "\n" + rest
    assert KEY + "x" * 30 not in cached


def test_a_line_mixing_good_and_bad_cr_pieces_redacts_each_piece_on_its_own():
    good = '{"refresh\\u005ftoken": "' + SECRET + '"}'
    bad = "{broken " + KEY + "x" * 30
    raw = bad + "\r" + good + "\r\r" + bad + "\n"
    assert SECRET in util.redact(raw)  # the whole-line plain-text pass misses the escaped field name
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    pieces = cached[:-1].split("\r")
    assert len(pieces) == 4 and pieces[2] == "" and cached.endswith("\n")
    assert pieces[0] == pieces[3] == util.redact(bad) and KEY + "x" * 30 not in cached
    assert json.loads(pieces[1]) == {"refresh_token": "[REDACTED]"} and SECRET not in cached
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


def test_jsonl_written_with_lf_only_is_cached_unchanged():
    text = "".join(util.json_text({"id": "n" + str(n), "body": BACKSLASHES}) + "\n" for n in range(3))
    assert adapter.cache_text("projects/p1/log.jsonl", text) == text


def test_a_record_with_a_cr_between_its_tokens_is_redacted_as_one_record():
    # Valid JSON for `read_lines` (CR is whitespace between JSON tokens); cut at the CR, neither piece parses.
    raw = '{"refresh\\u005ftoken":\r"' + SECRET + '"}\n'
    assert _read_lines(raw) == [{"refresh_token": SECRET}]
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached and _read_lines(cached) == [{"refresh_token": "[REDACTED]"}]


# ---------------------------------------------------------------- a name or value that spans a CR

def test_a_refresh_token_name_split_by_a_cr_is_hidden():
    raw = '{"a": "x"}\r{"refresh_tok\ren": "' + SECRET + '"}\n' + util.json_text({"id": "n2"}) + "\n"
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached and SECRET not in cached.replace("\r", "")
    assert cached.startswith('{"a": "x"}\r') and cached.endswith(util.json_text({"id": "n2"}) + "\n")
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


def test_a_refresh_token_value_split_by_a_cr_is_hidden():
    raw = '{"refresh_token": "' + SECRET[:10] + "\r" + SECRET[10:] + '"}\n'
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET[:10] not in cached and SECRET[10:] not in cached
    assert cached == '{"refresh_token": "[REDACTED]"}\n'
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


def test_a_key_split_by_a_cr_is_hidden():
    raw = '{"note": "' + KEY + "\r" + "x" * 30 + '"}\n'
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert "x" * 30 not in cached
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


def test_a_name_and_value_split_across_lines_by_a_bad_line_are_hidden():
    raw = '{"a": 1}\n"refresh_token":\n"' + SECRET + '"\n'
    cached = adapter.cache_text("projects/p1/log.jsonl", raw)
    assert SECRET not in cached
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached


# ---------------------------------------------------------------- the passes settle

def _keys_unique(line):
    keys = []
    json.loads(line, object_pairs_hook=lambda items: keys.append([k for k, _ in items]) or dict(items))
    return all(len(set(group)) == len(group) for group in keys)


def test_a_record_whose_reserialized_key_collides_after_the_text_pass_settles():
    name = "refresh_" + "token"
    record = ('{"' + name + ": " + "é" * 19 + '": 1, "' + name + ': [REDACTED]": 2, '
              '"refresh\\u005ftoken": "' + "a" * 20 + '"}')
    text = record + "\n!\n"
    cached = adapter.cache_text("projects/p1/log.jsonl", text)
    assert adapter.cache_text("projects/p1/log.jsonl", cached) == cached
    first = cached.split("\n")[0]
    assert _keys_unique(first) and "a" * 20 not in cached
    assert cached.split("\n")[1:] == ["!", ""]


def test_a_document_that_never_settles_fails_closed_to_marker_lines(monkeypatch):
    calls = []

    def once(text):  # a pass that changes its input every time
        calls.append(text)
        return text + "x"
    monkeypatch.setattr(adapter, "_jsonl_once", once)
    cached = adapter._jsonl_cache_text('{"a": 1}\n\n{"b": 2}')
    assert cached == "\n".join([adapter.SETTLED_MARKER, "", adapter.SETTLED_MARKER])
    assert len(calls) <= adapter.JSONL_PASSES + 3


def test_the_marker_line_is_stable():
    assert adapter.cache_text("projects/p1/log.jsonl", adapter.SETTLED_MARKER + "\n") == adapter.SETTLED_MARKER + "\n"
