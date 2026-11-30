"""v1.1.2: a verb whose last positional takes the rest of the line (`ygg test alert <kind> <fields...>`, `ygg
lane-check <hook> <args...>`) hands every word from that positional on to it, an option-shaped word included. An
unknown or abbreviated option anywhere else is still a usage error."""

import pytest

from yggdrasil import cli, util


def _parse(*argv):
    return cli.build().parse_args(list(argv))


@pytest.mark.parametrize("fields", [["--node", "pm1tl1"], ["--node=pm1tl1", "--package", "WP-1"],
                                    ["-x", "--", "--y"]])
def test_alert_fields_may_start_with_a_dash(fields):
    parsed = _parse("test", "alert", "ygg-launch-refused", *fields)
    assert parsed.kind == "ygg-launch-refused" and parsed.fields == fields


@pytest.mark.parametrize("args", [["origin", "-x"], ["origin", "--force", "ssh://host/repo"], []])
def test_lane_hook_arguments_after_the_hook_name_may_start_with_a_dash(args):
    parsed = _parse("lane-check", "pre-push", *args)
    assert parsed.hook_args == ["pre-push", *args]


def test_an_unknown_option_before_the_rest_of_the_line_is_still_refused():
    with pytest.raises(util.YggError) as caught:
        _parse("test", "alert", "--bogus", "ygg-launch-refused")
    assert caught.value.code == util.EXIT_USAGE and "unrecognized arguments: --bogus" in caught.value.message


@pytest.mark.parametrize("argv", [["send", "--from", "pm1", "--to", "tl1", "--kind", "work", "--body-fi", "x"],
                                  ["tracker", "write", "p1", "--kind", "pid", "--body-fi", "x"]])
def test_an_abbreviated_option_is_still_a_usage_error(argv):
    with pytest.raises(util.YggError) as caught:
        _parse(*argv)
    assert caught.value.code == util.EXIT_USAGE and "--body-fi" in caught.value.message


def test_an_option_value_that_starts_with_a_dash_is_not_read_as_an_option():
    parsed = _parse("project", "close", "p1", "--note", "-a dash first")
    assert parsed.note == "-a dash first"
