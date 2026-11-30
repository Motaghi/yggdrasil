"""v1.1.2: a Codex session (builder or reviewer) whose provider has its own `base_url` gets no login links and,
after every overlay, none of CODEX_API_KEY, OPENAI_API_KEY or CODEX_ACCESS_TOKEN except those the provider names
as its own `env_key` or `env_http_headers` variable. The provider's variables stay out of the commands Codex runs
for the agent."""

import os
import tomllib

import pytest
from test_codex_signin import _clear, _ygg, world  # noqa: F401  (shared fixture)

from yggdrasil import codexlaunch, launcher

SIGN_IN = ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN")


def _provider(world, *, env_key=None, headers=None, base_url=True):
    home = world / "codex-home"
    home.mkdir(exist_ok=True)
    text = 'model_provider = "hub"\n[model_providers.hub]\nname = "hub"\n'
    if base_url:
        text += 'base_url = "http://127.0.0.1:18080/v1"\n'
    if env_key:
        text += 'env_key = "' + env_key + '"\n'
    if headers:
        text += "env_http_headers = { " + ", ".join(k + ' = "' + v + '"' for k, v in headers.items()) + " }\n"
    (home / "config.toml").write_text(text)
    os.environ["CODEX_HOME"] = str(home)


def _values(monkeypatch, world, passthrough, launch_env=None):
    for name, value in {"CODEX_API_KEY": "k-1", "OPENAI_API_KEY": "o-1", "CODEX_ACCESS_TOKEN": "c-1",
                        "HUB_KEY": "h-1", "HUB_HEADER": "hh-1"}.items():
        monkeypatch.setenv(name, value)
    text = "schema: ygg.config.v1\nagent_env_passthrough: [" + ", ".join(passthrough) + "]\n"
    (world / "config.yaml").write_text(text)
    if launch_env:
        profile = world / "profile.yaml"
        profile.write_text("launch_env:\n" + "".join("  " + k + ": " + v + "\n" for k, v in launch_env.items()))
        monkeypatch.setenv("YGG_PROFILE", str(profile))
    _clear()


def _session(role):
    data = {"node": "pm1tl1" if role == "tl" else "pm1rv1", "activation": "", "role": role, "cli": "codex",
            "pinned": {}}
    if role == "reviewer":
        data["codex_pin"] = {"probed": True}
    return data


def _held(environment):
    return {name for name in SIGN_IN if name in environment}


ROLES = ["tl", "reviewer"]


@pytest.mark.parametrize("role", ROLES)
def test_a_provider_key_session_keeps_only_its_key(world, monkeypatch, role):
    _provider(world, env_key="HUB_KEY")
    _values(monkeypatch, world, ["HUB_KEY", "CODEX_ACCESS_TOKEN"])
    environment = launcher.child_env(_session(role))
    assert environment.get("HUB_KEY") == "h-1" and _held(environment) == set()


@pytest.mark.parametrize("role", ROLES)
def test_a_provider_whose_key_is_openai_api_key_keeps_that_one(world, monkeypatch, role):
    _provider(world, env_key="OPENAI_API_KEY")
    _values(monkeypatch, world, ["CODEX_ACCESS_TOKEN"])
    environment = launcher.child_env(_session(role))
    assert _held(environment) == {"OPENAI_API_KEY"} and environment["OPENAI_API_KEY"] == "o-1"


@pytest.mark.parametrize("role", ROLES)
def test_a_header_only_provider_keeps_its_header_variable(world, monkeypatch, role):
    _provider(world, headers={"Authorization": "OPENAI_API_KEY"})
    _values(monkeypatch, world, [])
    assert _held(launcher.child_env(_session(role))) == {"OPENAI_API_KEY"}


@pytest.mark.parametrize("role", ROLES)
def test_a_header_variable_from_the_passthrough_is_kept(world, monkeypatch, role):
    _provider(world, headers={"X-Hub-Key": "HUB_HEADER"})
    _values(monkeypatch, world, ["HUB_HEADER"])
    environment = launcher.child_env(_session(role))
    assert environment.get("HUB_HEADER") == "hh-1" and _held(environment) == set()


@pytest.mark.parametrize("role", ROLES)
def test_a_keyless_provider_gets_no_sign_in_values(world, monkeypatch, role):
    _provider(world)
    _values(monkeypatch, world, ["CODEX_ACCESS_TOKEN"])
    assert _held(launcher.child_env(_session(role))) == set()


@pytest.mark.parametrize("role", ROLES)
def test_launch_env_cannot_bring_a_sign_in_value_back(world, monkeypatch, role):
    _provider(world, env_key="HUB_KEY")
    _values(monkeypatch, world, ["HUB_KEY"], launch_env={"CODEX_ACCESS_TOKEN": "c-2", "OPENAI_API_KEY": "o-2"})
    environment = launcher.child_env(_session(role))
    assert _held(environment) == set() and environment.get("HUB_KEY") == "h-1"


@pytest.mark.parametrize("role", ROLES)
def test_a_custom_session_never_gets_the_login_links(world, monkeypatch, capfd, role):
    assert _ygg(capfd, "codex", "login", "--device-auth")[0] == 0
    _provider(world, env_key="HUB_KEY")
    _clear()
    assert codexlaunch.checked_login() is None
    written = codexlaunch.write_home("act-" + role, reviewer=role == "reviewer")
    assert written["links"] is False
    assert not os.path.lexists(written["home"] / "auth.json") and not os.path.lexists(written["home"] / "auth.lock")


def test_without_a_base_url_the_v111_rules_apply(world, monkeypatch):
    _provider(world, env_key="HUB_KEY", base_url=False)
    _values(monkeypatch, world, ["CODEX_ACCESS_TOKEN"])
    assert codexlaunch.custom_endpoint() is False
    environment = launcher.child_env(_session("tl"))
    assert environment.get("CODEX_API_KEY") == "k-1" and environment.get("OPENAI_API_KEY") == "o-1"


def test_a_claude_session_is_unchanged_by_a_custom_codex_provider(world, monkeypatch):
    _provider(world, env_key="HUB_KEY")
    _values(monkeypatch, world, ["CODEX_ACCESS_TOKEN"])
    data = dict(_session("tl"), cli="claude-code")
    assert launcher.child_env(data).get("CODEX_ACCESS_TOKEN") == "c-1"


# ---------------------------------------------------------------- out of the commands Codex runs for the agent

def _excluded(reviewer):
    policy = tomllib.loads(codexlaunch.config_text(reviewer=reviewer))["shell_environment_policy"]
    return set(policy["exclude"])


@pytest.mark.parametrize("reviewer", [False, True])
def test_the_builder_and_reviewer_commands_exclude_the_provider_key(world, reviewer):
    _provider(world, env_key="HUB_KEY")
    assert {"HUB_KEY", *SIGN_IN} <= _excluded(reviewer)


@pytest.mark.parametrize("reviewer", [False, True])
def test_the_builder_and_reviewer_commands_exclude_header_variables(world, reviewer):
    _provider(world, headers={"Authorization": "OPENAI_API_KEY", "X-Hub-Key": "HUB_HEADER"})
    assert {"HUB_HEADER", *SIGN_IN} <= _excluded(reviewer)


@pytest.mark.parametrize("reviewer", [False, True])
def test_a_keyless_provider_still_excludes_the_sign_in_variables(world, reviewer):
    _provider(world)
    assert set(SIGN_IN) <= _excluded(reviewer)


def test_the_withheld_list_skips_only_what_the_provider_names():
    assert codexlaunch.withheld_sign_in({"env_key": "OPENAI_API_KEY"}, read=False) == \
        ["CODEX_API_KEY", "CODEX_ACCESS_TOKEN"]
    assert codexlaunch.withheld_sign_in({"env_http_headers": {"A": "CODEX_ACCESS_TOKEN"}}, read=False) == \
        ["CODEX_API_KEY", "OPENAI_API_KEY"]
    assert codexlaunch.withheld_sign_in({}, read=False) == list(SIGN_IN)


# ---------------------------------------------------------------- one provider decision per activation

HUB_TABLE = {"name": "hub", "base_url": "http://127.0.0.1:18080/v1", "env_key": "HUB_KEY"}


def _reads(monkeypatch, *answers):
    """`_user_provider` answering each read with the next of `answers` (the last one repeats), as if the user
    edited the source config between reads. Returns the list of reads made."""
    reads = []

    def read():
        reads.append(1)
        return answers[min(len(reads), len(answers)) - 1]
    monkeypatch.setattr(codexlaunch, "_user_provider", read)
    return reads


def _pinned(written, role="tl"):
    data = _session(role)
    data.update(codex_custom=bool(written["policy"]["custom"]), codex_withheld=list(written["policy"]["withheld"]),
                codex_exclude=list(written["excluded"]))
    return data


def _logged_in(capfd):
    code, _, _ = _ygg(capfd, "codex", "login", "--device-auth")
    assert code == 0


def test_a_launch_reads_the_provider_once(world, monkeypatch):
    reads = _reads(monkeypatch, ("hub", HUB_TABLE), (None, None))
    written = codexlaunch.write_home("act-21")
    assert len(reads) == 1
    assert written["policy"]["custom"] is True and written["links"] is False
    assert "base_url" in (written["home"] / "config.toml").read_text()


def test_a_custom_decision_holds_after_the_config_turns_default(world, monkeypatch):
    _values(monkeypatch, world, ["HUB_KEY"])
    _reads(monkeypatch, ("hub", HUB_TABLE), (None, None))
    written = codexlaunch.write_home("act-22")
    assert codexlaunch.custom_endpoint() is False  # the source config now says default
    environment = launcher.child_env(_pinned(written))
    assert _held(environment) == set() and environment.get("HUB_KEY") == "h-1"
    assert launcher.codex_key_allowed(_pinned(written)) is False


def test_a_default_decision_holds_after_the_config_turns_custom(world, monkeypatch, capfd):
    _logged_in(capfd)
    _values(monkeypatch, world, [])
    _reads(monkeypatch, (None, None), ("hub", HUB_TABLE))
    written = codexlaunch.write_home("act-23")
    assert written["policy"]["custom"] is False and written["links"] is True
    assert codexlaunch.custom_endpoint() is True  # the source config now says custom
    environment = launcher.child_env(_pinned(written))
    assert environment.get("CODEX_API_KEY") == "k-1"
    assert launcher.codex_key_allowed(_pinned(written)) is True


def test_the_command_line_repeats_the_pinned_exclusions(world, monkeypatch):
    _reads(monkeypatch, ("hub", HUB_TABLE), ("hub", dict(HUB_TABLE, env_key="OTHER_KEY")))
    written = codexlaunch.write_home("act-24")
    assert "HUB_KEY" in written["excluded"]
    assert "HUB_KEY" not in codexlaunch.excluded_names()  # a fresh read would now differ
    exclude = [arg for arg in codexlaunch.critical_overrides(_pinned(written)["codex_exclude"])
               if arg.startswith("shell_environment_policy.exclude=")]
    assert exclude == ["shell_environment_policy.exclude=[" + ",".join(
        '"' + name + '"' for name in written["excluded"]) + "]"]
    assert '"HUB_KEY"' in (written["home"] / "config.toml").read_text()



# ---------------------------------------------------------------- the sign-in report uses the pinned provider

KEYLESS = {"name": "hub", "base_url": "http://127.0.0.1:18080/v1"}
NODES = {"pm": {"id": "pm1", "role": "pm", "programme": "alpha"},
         "reviewer": {"id": "pm1rv1", "role": "reviewer", "programme": "alpha", "project": "p1"}}


def _launch_and_report(monkeypatch, role, activation):
    """The launch's own steps for a Codex session, in order: preflight, the home and the activation fields, then
    the sign-in report. Returns the routes the report recorded."""
    from yggdrasil import codexsignin
    monkeypatch.setattr(launcher.tracker, "programme", lambda name: {"kind": "git-repo"})
    node = NODES[role]
    pin = launcher.codex_preflight(node, {node["id"]: node}, "codex")
    fields = launcher.codex_launch_fields(node, activation, pin)
    seen = []
    monkeypatch.setattr(codexsignin, "note_route", lambda name, detail: seen.append((name, detail)))
    codexsignin.note_launch(dict({"node": node["id"], "activation": activation, "role": role, "cli": "codex",
                                  "pinned": {}}, **fields))
    return fields, seen


@pytest.mark.parametrize("role", ["pm", "reviewer"])
def test_a_keyless_custom_launch_reports_its_provider_after_the_config_turns_default(world, monkeypatch, role):
    from yggdrasil import codexsignin
    reads = _reads(monkeypatch, ("hub", KEYLESS), (None, None))
    fields, seen = _launch_and_report(monkeypatch, role, "act-51")
    assert len(reads) == 1  # preflight, home, environment and report: one read of the provider
    assert fields["codex_provider"] == {"name": "hub"} and fields["codex_custom"] is True
    assert seen == [(codexsignin.PROVIDER, "hub")]
    assert codexsignin.session_provider() is None  # a fresh read would now say default


@pytest.mark.parametrize("role", ["pm", "reviewer"])
def test_a_default_launch_without_sign_in_still_reports_none_after_the_config_turns_custom(world, monkeypatch,
                                                                                          role):
    from yggdrasil import codexsignin
    reads = _reads(monkeypatch, (None, None), ("hub", KEYLESS))
    fields, seen = _launch_and_report(monkeypatch, role, "act-52")
    assert len(reads) == 1
    assert fields["codex_provider"] is None and fields["codex_custom"] is False
    [(name, _detail)] = seen
    assert name == codexsignin.NONE
    assert codexsignin.session_provider() == dict(KEYLESS)  # a fresh read would now say keyless custom


def test_the_provider_key_route_uses_the_pinned_env_key(world, monkeypatch):
    from yggdrasil import codexsignin
    _values(monkeypatch, world, ["HUB_KEY"])
    reads = _reads(monkeypatch, ("hub", HUB_TABLE), ("hub", dict(HUB_TABLE, env_key="OTHER_KEY")))
    fields, seen = _launch_and_report(monkeypatch, "pm", "act-53")
    assert len(reads) == 1 and fields["codex_provider"] == {"name": "hub", "env_key": "HUB_KEY"}
    assert seen == [(codexsignin.PROVIDER_KEY, "hub")]


def test_doctor_without_an_activation_reads_the_provider_fresh(world, monkeypatch):
    from yggdrasil import codexsignin
    _provider(world)
    assert codexsignin.doctor_report()["route"] == codexsignin.PROVIDER
    (world / "codex-home" / "config.toml").write_text('model = "o9"\n')
    assert codexsignin.doctor_report()["route"] == codexsignin.NONE
