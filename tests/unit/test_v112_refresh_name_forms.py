"""v1.1.2: redaction reads a `refresh_token` name in any letter case in every form it covers, the double-quoted JSON
name, its escaped form and a single-quoted name included, and replaces only the value. The lane check keeps its
narrow reading: only the lowercase JSON form."""

import pytest

from yggdrasil import util

VALUE = "v" * 12 + "-" + "w" * 12
SHORT = "v" * 19
NAMES = ["refresh_token", "REFRESH_TOKEN", "Refresh_Token"]

FORMS = {
    "json": lambda name, value: '{"' + name + '": "' + value + '"}',
    "json-tight": lambda name, value: '{"' + name + '":"' + value + '"}',
    "escaped-json": lambda name, value: '{"note": "{\\"' + name + '\\": \\"' + value + '\\"}"}',
    "python-repr": lambda name, value: "{'" + name + "': '" + value + "'}",
    "yaml-flow-double": lambda name, value: "{'" + name + "': \"" + value + "\"}",
    "yaml-single-name-plain": lambda name, value: "'" + name + "': " + value + "\n",
    "yaml": lambda name, value: name + ": " + value + "\n",
    "env": lambda name, value: name + "=" + value + "\n",
    "env-quoted": lambda name, value: name + "='" + value + "'\n",
}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("form", sorted(FORMS))
def test_every_name_form_in_any_case_has_its_value_redacted(form, name):
    shape = FORMS[form]
    assert util.redact(shape(name, VALUE)) == shape(name, "[REDACTED]")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_value_under_20_characters_is_kept_in_every_form(form, name):
    text = FORMS[form](name, SHORT)
    assert util.redact(text) == text


@pytest.mark.parametrize("name", ["REFRESH_TOKEN", "Refresh_Token"])
@pytest.mark.parametrize("form", ["json", "escaped-json", "python-repr"])
def test_the_lane_check_reading_stays_lowercase_json_only(form, name):
    assert list(util.secret_spans(FORMS[form](name, VALUE), keys=False, wide=False)) == []
    assert list(util.secret_spans(FORMS["python-repr"]("refresh_token", VALUE), keys=False, wide=False)) == []
    assert len(list(util.secret_spans(FORMS["json"]("refresh_token", VALUE), keys=False, wide=False))) == 1


def test_another_quoted_name_ending_in_refresh_token_is_left_alone():
    text = "{'my_refresh_token': '" + VALUE + "'}"
    assert util.redact(text) == text
