"""v1.1.2: a relayed `ygg doctor` reports the sign-in route of the conductor's own environment, judged by the relay
in the supervisor, and never a key."""

import json

from test_v111_codex_signin_launch import DATA, _login, home  # noqa: F401  (shared fixture)

from yggdrasil import codexsignin, doctor, launcher, relay

KEY = "k-" + "1"


def _server():
    server = relay.Server.__new__(relay.Server)
    server.data = dict(DATA, cli="codex", role="tl")
    server.activation = "act-0018"
    server.sequence = 0
    return server


def _as_relayed_child(monkeypatch, environment):
    """This process as the relayed child: the environment the relay built, nothing else of the conductor's."""
    for name in ("CODEX_API_KEY", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("YGG_VIA_RELAY", environment["YGG_VIA_RELAY"])
    monkeypatch.setenv(codexsignin.RELAY_SIGN_IN, environment[codexsignin.RELAY_SIGN_IN])


def test_the_relay_hands_a_doctor_the_conductors_api_key_route_and_never_the_key(home, monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_API_KEY", KEY)
    environment = _server()._child_environment("r-1", tmp_path / "req", ["doctor", "--json"])
    assert "CODEX_API_KEY" not in environment
    assert json.loads(environment[codexsignin.RELAY_SIGN_IN])["route"] == "api key"
    assert KEY not in json.dumps(environment)
    _as_relayed_child(monkeypatch, environment)
    sign_in = doctor.report()["codex_sign_in"]
    assert sign_in["route"] == "api key"
    assert KEY not in json.dumps(doctor.report())


def test_without_a_key_and_with_a_login_the_route_is_the_login(home, monkeypatch, tmp_path):
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    _login(home)
    environment = _server()._child_environment("r-2", tmp_path / "req", ["doctor", "--json"])
    _as_relayed_child(monkeypatch, environment)
    assert doctor.report()["codex_sign_in"]["route"] == "yggdrasil login"


def test_only_a_relayed_doctor_gets_the_route(home, monkeypatch, tmp_path):
    environment = _server()._child_environment("r-3", tmp_path / "req", ["status"])
    assert codexsignin.RELAY_SIGN_IN not in environment


def test_outside_the_relay_the_variable_is_ignored(home, monkeypatch):
    monkeypatch.delenv("YGG_VIA_RELAY", raising=False)
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setenv(codexsignin.RELAY_SIGN_IN, json.dumps({"route": "api key", "detail": ""}))
    assert codexsignin.relayed_report() is None
    assert doctor.report()["codex_sign_in"]["route"] == "none"


def test_a_malformed_relayed_route_falls_back_to_the_childs_own_judgement(home, monkeypatch):
    monkeypatch.setenv("YGG_VIA_RELAY", "act-0018")
    for value in ("not json", "[]", json.dumps({"route": 1, "detail": ""})):
        monkeypatch.setenv(codexsignin.RELAY_SIGN_IN, value)
        assert codexsignin.relayed_report() is None


def test_a_relayed_detail_is_redacted_again(home, monkeypatch):
    monkeypatch.setenv("YGG_VIA_RELAY", "act-0018")
    token = "sk-" + "a" * 40
    monkeypatch.setenv(codexsignin.RELAY_SIGN_IN, json.dumps({"route": "none", "detail": "x " + token}))
    assert codexsignin.relayed_report() == {"route": "none", "detail": "x [REDACTED]"}


def test_agents_never_inherit_the_relayed_route(home, monkeypatch):
    monkeypatch.setenv(codexsignin.RELAY_SIGN_IN, json.dumps({"route": "api key", "detail": ""}))
    environment = launcher.child_env(dict(DATA, cli="claude-code", role="tl"))
    assert codexsignin.RELAY_SIGN_IN not in environment
