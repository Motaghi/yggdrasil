"""Abbreviated long options are a usage error on every parser (v1.1.2, AC-14)."""

import argparse

import pytest
from test_fixes_02 import clear_caches, world  # noqa: F401  (shared fixture)

from yggdrasil import cli, util


def _parsers(parser):
    yield parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from _parsers(child)


def test_every_parser_refuses_abbreviations():
    parsers = list(_parsers(cli.build()))
    assert len(parsers) > 50
    assert all(p.allow_abbrev is False for p in parsers)


def test_an_abbreviated_option_is_named_as_unrecognised(capsys):
    assert cli.main(["status", "--js"]) == util.EXIT_USAGE
    assert "--js" in capsys.readouterr().err


def test_an_abbreviated_body_file_writes_no_message(world, tmp_path, capsys):
    from yggdrasil import state
    path = tmp_path / "notes.md"
    path.write_text("hello\n")
    before = len(state.inbox("tl1"))
    code = cli.main(["send", "--from", "pm1", "--to", "tl1", "--kind", "note", "--body-fi", str(path)])
    assert code == util.EXIT_USAGE
    assert "unrecognized arguments: --body-fi" in capsys.readouterr().err
    assert len(state.inbox("tl1")) == before


def test_the_full_option_still_parses():
    args = cli.build().parse_args(["status", "--json"])
    assert args.json is True


def test_the_reprobe_script_refuses_abbreviations_too():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[2] / "scripts" / "codex-reprobe").read_text()
    assert "argparse.ArgumentParser(allow_abbrev=False" in text


# ---------------------------------------------------------------- rework 1, n5: argparse's private parser

SUPPORTED = [(3, 12), (3, 13), (3, 14)]


@pytest.mark.skipif(tuple(__import__("sys").version_info[:2]) not in SUPPORTED,
                    reason="the private argparse answer is pinned for the supported Python versions only")
def test_the_private_option_parser_answers_in_a_known_shape_on_this_python():
    import sys
    parser = cli.Parser(prog="t")
    parser.add_argument("--body-file")
    unknown = parser._parse_optional("--body-fi")
    known = parser._parse_optional("--body-file")
    # 3.12 patch releases moved from one tuple to a list of them (3.12.13 answers with a list), so both shapes count.
    if isinstance(unknown, tuple):
        assert sys.version_info[:2] == (3, 12) and unknown[0] is None
        assert isinstance(known, tuple) and known[0] is not None
    else:
        assert isinstance(unknown, list) and len(unknown) == 1 and unknown[0][0] is None
        assert isinstance(known, list) and known[0][0] is not None
    assert parser._unknown_option("--body-fi") is True
    assert parser._unknown_option("--body-file") is False
    assert parser._unknown_option("plain") is False


@pytest.mark.parametrize("answer", [AttributeError("gone"), TypeError("new signature"), "text", [], (), [1, 2]])
def test_an_unknown_private_answer_falls_back_to_argparse(monkeypatch, answer):
    def changed(self, value):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(cli.Parser, "_parse_optional", changed, raising=False)
    parser = cli.Parser(prog="t")
    assert parser._unknown_option("--body-fi") is False
    monkeypatch.undo()
    monkeypatch.setattr(cli.Parser, "_unknown_option", lambda self, value: False)
    with pytest.raises(util.YggError) as error:
        cli.build().parse_args(["send", "--to", "tl1", "--body-fi", "x"])
    assert error.value.code == util.EXIT_USAGE


def test_a_value_with_a_space_or_after_equals_is_still_a_value():
    args = cli.build().parse_args(["send", "--to", "tl1", "--body", "--note: hi there"])
    assert args.body == "--note: hi there"
    assert cli.build().parse_args(["send", "--to", "tl1", "--body=--x"]).body == "--x"
