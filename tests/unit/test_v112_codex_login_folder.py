"""v1.1.2: `ygg codex status`, `ygg codex logout` and Codex launches use only a login folder Yggdrasil set up, and
a session whose provider has its own `base_url` gets neither CODEX_API_KEY nor the login links."""

import os

import pytest
from test_codex_signin import _calls, _clear, _login_dir, _plant, _ygg, world  # noqa: F401  (shared fixture)

from yggdrasil import codexlaunch, codexsignin, launcher, util

NOT_OURS = "is not an eligible Yggdrasil Codex login folder"


def _foreign(world):
    folder = _plant(world)
    (folder / "config.toml").write_text('model = "o9"\n')
    return folder


def _logged_in(capfd):
    code, _, _ = _ygg(capfd, "codex", "login", "--device-auth")
    assert code == 0


# ---------------------------------------------------------------- status and logout

def test_status_refuses_a_folder_yggdrasil_did_not_set_up_and_runs_no_codex(world, capfd):
    folder = _foreign(world)
    code, _, err = _ygg(capfd, "codex", "status")
    assert code == 3 and err.startswith("REFUSED:")
    assert str(folder) in err and NOT_OURS in err
    assert _calls(world) == []


def test_logout_refuses_it_and_leaves_the_folder_alone(world, capfd):
    folder = _foreign(world)
    code, _, err = _ygg(capfd, "codex", "logout")
    assert code == 3 and NOT_OURS in err
    assert (folder / "auth.json").exists() and not (folder / ".ygg-sign-in.lock").exists()
    assert _calls(world) == []


def test_status_and_logout_work_in_a_folder_the_login_set_up(world, capfd):
    _logged_in(capfd)
    code, out, _ = _ygg(capfd, "codex", "status")
    assert code == 0 and "Logged in using ChatGPT" in out
    code, out, _ = _ygg(capfd, "codex", "logout")
    assert code == 1 and "Not logged in" in out
    assert [call["argv"] for call in _calls(world)][-2:] == [["login", "status"], ["logout"]]


@pytest.mark.parametrize("extra", ["sessions", "history.jsonl"])
def test_a_folder_without_a_config_but_with_other_files_is_not_ours(world, capfd, extra):
    folder = _plant(world)
    (folder / extra).write_text("x")
    code, _, err = _ygg(capfd, "codex", "status")
    assert code == 3 and NOT_OURS in err


def test_a_login_planted_with_only_its_own_files_still_works(world, capfd):
    folder = _plant(world)
    (folder / "auth.lock").write_text("")
    code, _, _ = _ygg(capfd, "codex", "status")
    assert code == 0


def test_a_refreshed_login_with_codexs_own_lock_is_eligible(world, capfd):
    _logged_in(capfd)
    folder = _login_dir(world)
    for name in ("auth.lock", "auth.json.lock", ".ygg-sign-in.lock"):
        (folder / name).write_text("")
    code, out, _ = _ygg(capfd, "codex", "status")
    assert code == 0 and "Logged in using ChatGPT" in out
    assert codexlaunch.checked_login() == folder


def test_yggdrasils_own_config_with_another_entry_is_not_eligible(world, capfd):
    _logged_in(capfd)
    (_login_dir(world) / "sessions").mkdir()
    code, _, err = _ygg(capfd, "codex", "status")
    assert code == 3 and NOT_OURS in err
    assert codexlaunch.checked_login() is None


def test_a_link_at_codexs_refresh_lock_is_refused_and_never_linked(world, capfd, tmp_path):
    lock = "auth.json.lock"
    _logged_in(capfd)
    folder = _login_dir(world)
    target = tmp_path / "elsewhere"
    target.write_text("")
    (folder / lock).symlink_to(target)
    calls = len(_calls(world))
    code, _, err = _ygg(capfd, "codex", "status")
    assert code == 3 and err.startswith("REFUSED:")
    assert len(_calls(world)) == calls
    assert codexlaunch.checked_login() is None
    written = codexlaunch.write_home("act-9")
    assert written["links"] is False and not os.path.lexists(written["home"] / "auth.json")


# ---------------------------------------------------------------- the folders codex-cli makes in its home

NOT_A_FOLDER = " is not a real folder of yours"


def _as_codex_left_it(world, capfd, tmp_path):
    """A folder as a real `codex login` and `codex login status` leave it with codex-cli 0.170.0: Yggdrasil's
    config, `auth.json`, both Codex locks, `log/codex-login.log` and an empty `tmp/`. A link inside `log` shows
    that nothing inside the two folders is read."""
    _logged_in(capfd)
    folder = _login_dir(world)
    for name in ("auth.lock", "auth.json.lock"):
        (folder / name).write_text("")
    (folder / "log").mkdir()
    (folder / "log" / "codex-login.log").write_text("login started\n")
    (tmp_path / "elsewhere").mkdir()
    (folder / "log" / "inner").symlink_to(tmp_path / "elsewhere")
    (folder / "tmp").mkdir()
    return folder


def test_a_folder_holding_codexs_log_and_tmp_is_eligible_for_status_logout_and_launch(world, capfd, tmp_path):
    folder = _as_codex_left_it(world, capfd, tmp_path)
    assert sorted(os.listdir(folder)) == ["auth.json", "auth.json.lock", "auth.lock", "config.toml", "log", "tmp"]
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        assert codexsignin.eligibility_problem(descriptor, folder) is None
    finally:
        os.close(descriptor)
    assert codexsignin.login_state() == (True, str(folder))
    code, out, _ = _ygg(capfd, "codex", "status")
    assert code == 0 and "Logged in using ChatGPT" in out
    assert codexlaunch.checked_login() == folder
    written = codexlaunch.write_home("act-61")
    assert written["links"] is True
    assert os.readlink(written["home"] / "auth.json") == str(folder) + "/auth.json"
    lease = codexsignin.take_lease_shared(0)
    assert lease is not None
    os.close(lease)
    code, out, _ = _ygg(capfd, "codex", "logout")
    assert code == 1 and "Not logged in" in out
    assert [call["argv"] for call in _calls(world)][-2:] == [["login", "status"], ["logout"]]
    assert (folder / "log" / "codex-login.log").read_text() == "login started\n"


def test_a_second_login_works_in_a_folder_holding_codexs_log_and_tmp(world, capfd, tmp_path):
    _as_codex_left_it(world, capfd, tmp_path)
    code, _, _ = _ygg(capfd, "codex", "login", "--device-auth")
    assert code == 0


def _not_a_folder(folder, name, kind, elsewhere):
    if kind == "link":
        elsewhere.mkdir(exist_ok=True)
        (folder / name).symlink_to(elsewhere)
    elif kind == "file":
        (folder / name).write_text("")
    else:
        os.mkfifo(folder / name)


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
@pytest.mark.parametrize("name", ["log", "tmp"])
@pytest.mark.parametrize("verb", ["status", "logout"])
def test_a_log_or_tmp_that_is_not_a_real_folder_refuses_status_and_logout(world, capfd, tmp_path, verb, name, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _not_a_folder(folder, name, kind, tmp_path / "elsewhere")
    calls = len(_calls(world))
    code, _, err = _ygg(capfd, "codex", verb)
    assert code == 3 and err.startswith("REFUSED:")
    assert str(folder) + "/" + name + NOT_A_FOLDER in err
    assert len(_calls(world)) == calls
    usable, detail = codexsignin.login_state()
    assert usable is False and name + NOT_A_FOLDER in detail


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
@pytest.mark.parametrize("name", ["log", "tmp"])
def test_a_log_or_tmp_that_is_not_a_real_folder_gives_a_launch_no_links(world, capfd, tmp_path, name, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _not_a_folder(folder, name, kind, tmp_path / "elsewhere")
    assert codexlaunch.checked_login() is None
    written = codexlaunch.write_home("act-62")
    assert written["links"] is False and not os.path.lexists(written["home"] / "auth.json")
    assert codexsignin.take_lease_shared(0) is None
    if kind == "link":
        assert os.listdir(tmp_path / "elsewhere") == []


@pytest.mark.parametrize("name", ["log", "tmp"])
def test_a_log_or_tmp_owned_by_another_user_is_not_eligible(world, capfd, monkeypatch, name):
    _logged_in(capfd)
    folder = _login_dir(world)
    (folder / name).mkdir()
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        assert codexsignin.set_up_here(descriptor) is True
        monkeypatch.setattr(codexsignin.os, "geteuid", lambda: os.stat(folder).st_uid + 1)
        assert codexsignin.folder_problem(descriptor, folder) == str(folder) + "/" + name + NOT_A_FOLDER
    finally:
        os.close(descriptor)


LOCKS = ["auth.lock", "auth.json.lock", ".ygg-sign-in.lock"]
UNSAFE = ["folder", "link", "fifo", "hardlink"]


def _unsafe(folder, name, kind, elsewhere):
    elsewhere.write_text("keep")
    if kind == "folder":
        (folder / name).mkdir()
    elif kind == "link":
        (folder / name).symlink_to(elsewhere)
    elif kind == "fifo":
        os.mkfifo(folder / name)
    else:
        os.link(elsewhere, folder / name)


@pytest.mark.parametrize("kind", UNSAFE)
@pytest.mark.parametrize("name", LOCKS)
@pytest.mark.parametrize("verb", ["status", "logout"])
def test_an_unsafe_lock_entry_refuses_status_and_logout_before_codex_runs(world, capfd, tmp_path, verb, name, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    if os.path.lexists(folder / name):
        os.unlink(folder / name)
    _unsafe(folder, name, kind, tmp_path / "elsewhere")
    calls = len(_calls(world))
    code, _, err = _ygg(capfd, "codex", verb)
    assert code == 3 and err.startswith("REFUSED:")
    assert str(folder) + "/" + name + " is not a regular file of yours" in err
    assert len(_calls(world)) == calls
    assert (tmp_path / "elsewhere").read_text() == "keep"
    usable, detail = codexsignin.login_state()
    assert usable is False and name in detail


@pytest.mark.parametrize("kind", UNSAFE)
@pytest.mark.parametrize("name", ["auth.json.lock", ".ygg-sign-in.lock"])
def test_an_unsafe_refresh_lock_or_lease_gives_a_launch_no_links(world, capfd, tmp_path, name, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    if os.path.lexists(folder / name):
        os.unlink(folder / name)
    _unsafe(folder, name, kind, tmp_path / "elsewhere")
    assert codexlaunch.checked_login() is None
    written = codexlaunch.write_home("act-11")
    assert written["links"] is False and not os.path.lexists(written["home"] / "auth.json")
    assert codexsignin.take_lease_shared(0) is None


@pytest.mark.parametrize("kind", UNSAFE)
def test_an_unsafe_auth_lock_refuses_a_builder_launch_as_in_v1_1_1(world, capfd, tmp_path, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    if os.path.lexists(folder / "auth.lock"):
        os.unlink(folder / "auth.lock")
    _unsafe(folder, "auth.lock", kind, tmp_path / "elsewhere")
    with pytest.raises(util.YggError) as caught:
        codexlaunch.write_home("act-12")
    assert "auth.lock is not a regular file of yours" in str(caught.value)


@pytest.mark.parametrize("name", LOCKS)
def test_a_lock_owned_by_another_user_is_not_eligible(world, capfd, monkeypatch, name):
    _logged_in(capfd)
    folder = _login_dir(world)
    (folder / name).write_text("")
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        assert codexsignin.set_up_here(descriptor) is True
        monkeypatch.setattr(codexsignin.os, "getuid", lambda: os.stat(folder).st_uid + 1)
        monkeypatch.setattr(codexsignin.os, "geteuid", lambda: os.stat(folder).st_uid + 1)
        assert codexsignin.set_up_here(descriptor) is False
    finally:
        os.close(descriptor)


# ---------------------------------------------------------------- launches and doctor

def test_a_launch_never_links_or_writes_into_a_folder_yggdrasil_did_not_set_up(world):
    folder = _foreign(world)
    assert codexlaunch.checked_login() is None
    assert not (folder / "auth.lock").exists()
    written = codexlaunch.write_home("act-1")
    assert written["links"] is False
    home = written["home"]
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert codexsignin.take_lease_shared(0) is None and not (folder / ".ygg-sign-in.lock").exists()


def test_doctor_names_the_folder_as_not_set_up_by_yggdrasil(world):
    folder = _foreign(world)
    usable, detail = codexsignin.login_state()
    assert usable is False and str(folder) in detail and NOT_OURS in detail


def test_a_launch_links_a_folder_the_login_set_up(world, capfd):
    _logged_in(capfd)
    folder = _login_dir(world)
    assert codexlaunch.checked_login() == folder
    written = codexlaunch.write_home("act-2")
    assert written["links"] is True
    assert os.readlink(written["home"] / "auth.json") == str(folder) + "/auth.json"
    assert os.readlink(written["home"] / "auth.lock") == str(folder) + "/auth.lock"


# ---------------------------------------------------------------- a custom provider

def _provider_home(world, base_url=True):
    home = world / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text('model_provider = "hub"\n[model_providers.hub]\nname = "hub"\n' +
                                      ('base_url = "http://127.0.0.1:18080/v1"\n' if base_url else "") +
                                      'env_key = "HUB_KEY"\n')
    os.environ["CODEX_HOME"] = str(home)


def _builder():
    return {"node": "pm1tl1", "activation": "act-3", "role": "tl", "cli": "codex", "pinned": {}}


def test_a_custom_provider_session_gets_no_openai_key_and_no_links(world, capfd, monkeypatch):
    _logged_in(capfd)
    _provider_home(world)
    monkeypatch.setenv("CODEX_API_KEY", "k-1")
    monkeypatch.setenv("HUB_KEY", "h-1")
    (world / "config.yaml").write_text("schema: ygg.config.v1\nagent_env_passthrough: [HUB_KEY]\n")
    _clear()
    assert codexlaunch.custom_endpoint() is True
    environment = launcher.child_env(_builder())
    assert "CODEX_API_KEY" not in environment and environment.get("HUB_KEY") == "h-1"
    assert codexlaunch.checked_login() is None
    written = codexlaunch.write_home("act-3")
    assert written["links"] is False and not os.path.lexists(written["home"] / "auth.json")


def test_the_default_provider_keeps_the_key_and_the_links(world, capfd, monkeypatch):
    _logged_in(capfd)
    monkeypatch.setenv("CODEX_API_KEY", "k-1")
    assert codexlaunch.custom_endpoint() is False
    assert launcher.child_env(_builder()).get("CODEX_API_KEY") == "k-1"
    assert codexlaunch.write_home("act-4")["links"] is True


def test_a_provider_without_a_base_url_is_not_a_custom_endpoint(world):
    _provider_home(world, base_url=False)
    assert codexlaunch.custom_endpoint() is False


# ---------------------------------------------------------------- no Codex process before eligibility

class _ProductionUtil:
    """`util` as codexlaunch sees it outside test mode, so the version check runs the real `subprocess.run`."""

    def __getattr__(self, name):
        return (lambda: False) if name == "test_mode" else getattr(util, name)


def _recorded_runs(monkeypatch):
    runs = []

    def run(argv, *args, **kwargs):
        runs.append(list(argv))
        import subprocess
        return subprocess.CompletedProcess(argv, 0, b"codex-cli 0.170.0\n", b"")
    monkeypatch.setattr(codexlaunch, "util", _ProductionUtil())
    monkeypatch.setattr(codexlaunch.subprocess, "run", run)
    return runs


@pytest.mark.parametrize("verb", ["status", "logout"])
def test_an_ineligible_folder_runs_no_codex_process_not_even_the_version_check(world, monkeypatch, verb):
    _foreign(world)
    runs = _recorded_runs(monkeypatch)
    with pytest.raises(util.YggError) as caught:
        getattr(codexsignin, verb)()
    assert NOT_OURS in str(caught.value)
    assert runs == []


@pytest.mark.parametrize("verb", ["status", "logout"])
def test_an_unsafe_lock_runs_no_codex_process_not_even_the_version_check(world, capfd, monkeypatch, tmp_path, verb):
    _logged_in(capfd)
    (_login_dir(world) / "auth.json.lock").symlink_to(tmp_path)
    runs = _recorded_runs(monkeypatch)
    with pytest.raises(util.YggError):
        getattr(codexsignin, verb)()
    assert runs == []


def test_the_recorder_sees_the_version_check_on_an_eligible_folder(world, capfd, monkeypatch):
    _logged_in(capfd)
    runs = _recorded_runs(monkeypatch)
    codexsignin.check_set_up(_login_dir(world))
    codexsignin._codex()
    assert [argv[1:] for argv in runs] == [["--version"]]


# ---------------------------------------------------------------- a launch checks the folder before its probe

PLATFORM, LINE = codexlaunch.CODEX_PROBED_VERSIONS[0]


def _ordered(monkeypatch):
    """The production probe with `subprocess.run` recorded, and each eligibility decision recorded in the same
    list with its result (`eligibility: ok` or `eligibility: <the problem>`), so the order of the two shows. The
    platform is one with a probed version, so the probe itself passes."""
    import subprocess
    events = []
    real = codexsignin.eligibility_problem

    def eligibility(folder, path):
        problem = real(folder, path)
        events.append("eligibility: " + ("ok" if problem is None else problem))
        return problem

    def run(argv, *args, **kwargs):
        events.append("codex " + " ".join(argv[1:]))
        return subprocess.CompletedProcess(argv, 0, (LINE + "\n").encode(), b"")
    monkeypatch.setattr(codexsignin, "eligibility_problem", eligibility)
    monkeypatch.setattr(codexlaunch, "util", _ProductionUtil())
    monkeypatch.setattr(codexlaunch.subprocess, "run", run)
    monkeypatch.setattr(codexlaunch, "current_platform", lambda: PLATFORM)
    monkeypatch.setattr(launcher.tracker, "programme", lambda name: {"kind": "git-repo"})
    return events


def _decided_before_the_probe(events, decision):
    """The first event is the eligibility decision `decision` (a fragment of its text), and the version check
    comes after it, once."""
    assert events[0].startswith("eligibility: ") and decision in events[0], events
    assert events.count("codex --version") == 1 and events[-1] == "codex --version", events


BUILDER = {"id": "pm1", "role": "pm", "programme": "alpha"}
REVIEWER = {"id": "rv1", "role": "reviewer", "programme": "alpha", "project": "p1"}
NODES = pytest.mark.parametrize("node", [BUILDER, REVIEWER], ids=["builder", "reviewer"])


def _preflight(node):
    return launcher.codex_preflight(node, {node["id"]: node}, "codex")


def _unsafe_lock(world, tmp_path, name):
    lock = _login_dir(world) / name
    if os.path.lexists(lock):
        lock.unlink()
    lock.symlink_to(tmp_path)


def _lock_problem(world, name):
    return str(_login_dir(world)) + "/" + name + " is not a regular file of yours"


@NODES
def test_a_launch_checks_an_ineligible_folder_before_any_codex_process(world, monkeypatch, node):
    _foreign(world)
    events = _ordered(monkeypatch)
    found = _preflight(node)
    _decided_before_the_probe(events, NOT_OURS)
    # An ineligible folder only means no links: the launch goes on and its home links nothing.
    written = codexlaunch.write_home("act-41", reviewer=node is REVIEWER, policy=found["policy"])
    assert written["links"] is False


@NODES
def test_a_launch_checks_an_unsafe_refresh_lock_before_any_codex_process(world, capfd, monkeypatch, tmp_path, node):
    _logged_in(capfd)
    _unsafe_lock(world, tmp_path, "auth.json.lock")
    events = _ordered(monkeypatch)
    found = _preflight(node)
    _decided_before_the_probe(events, _lock_problem(world, "auth.json.lock"))
    assert codexlaunch.write_home("act-42", reviewer=node is REVIEWER, policy=found["policy"])["links"] is False


def test_an_unsafe_auth_lock_refuses_a_builder_before_any_codex_process(world, capfd, monkeypatch, tmp_path):
    _logged_in(capfd)
    _unsafe_lock(world, tmp_path, "auth.lock")
    events = _ordered(monkeypatch)
    with pytest.raises(util.YggError) as caught:
        _preflight(BUILDER)
    assert caught.value.code == util.EXIT_REFUSED and "auth.lock" in str(caught.value)
    assert events == ["eligibility: " + _lock_problem(world, "auth.lock")]


def test_an_unsafe_auth_lock_still_lets_a_reviewer_launch_without_links(world, capfd, monkeypatch, tmp_path):
    _logged_in(capfd)
    _unsafe_lock(world, tmp_path, "auth.lock")
    events = _ordered(monkeypatch)
    found = _preflight(REVIEWER)
    _decided_before_the_probe(events, _lock_problem(world, "auth.lock"))
    written = codexlaunch.write_home("act-43", reviewer=True, policy=found["policy"])
    assert written["links"] is False and "auth.lock" in str(written["sign_in"])


def test_an_eligible_folder_is_checked_first_and_then_probed(world, capfd, monkeypatch):
    _logged_in(capfd)
    events = _ordered(monkeypatch)
    _preflight(BUILDER)
    _decided_before_the_probe(events, "ok")
    assert not (_login_dir(world) / "auth.lock").is_symlink()


# ---------------------------------------------------------------- the custom-provider and missing-auth branches

@NODES
def test_a_custom_provider_launch_checks_a_foreign_folder_before_any_codex_process(world, monkeypatch, node):
    _foreign(world)
    _provider_home(world)
    _clear()
    events = _ordered(monkeypatch)
    found = _preflight(node)
    assert found["policy"]["custom"] is True
    _decided_before_the_probe(events, NOT_OURS)
    written = codexlaunch.write_home("act-44", reviewer=node is REVIEWER, policy=found["policy"])
    assert written["links"] is False and not (_login_dir(world) / "auth.lock").exists()


@NODES
@pytest.mark.parametrize("name", LOCKS)
def test_a_custom_provider_launch_checks_every_lock_before_any_codex_process(world, capfd, monkeypatch, tmp_path,
                                                                             node, name):
    _logged_in(capfd)
    _unsafe_lock(world, tmp_path, name)
    _provider_home(world)
    _clear()
    events = _ordered(monkeypatch)
    found = _preflight(node)
    _decided_before_the_probe(events, _lock_problem(world, name))
    written = codexlaunch.write_home("act-45", reviewer=node is REVIEWER, policy=found["policy"])
    assert written["links"] is False and os.path.islink(_login_dir(world) / name)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_a_custom_provider_builder_is_refused_an_unsafe_folder_before_any_codex_process(world, capfd, monkeypatch):
    _logged_in(capfd)
    _provider_home(world)
    _clear()
    _login_dir(world).chmod(0o755)
    events = _ordered(monkeypatch)
    with pytest.raises(util.YggError) as caught:
        _preflight(BUILDER)
    assert caught.value.code == util.EXIT_REFUSED and str(_login_dir(world)) in str(caught.value)
    assert events == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_a_custom_provider_reviewer_gets_no_links_from_an_unsafe_folder(world, capfd, monkeypatch):
    _logged_in(capfd)
    _provider_home(world)
    _clear()
    _login_dir(world).chmod(0o755)
    events = _ordered(monkeypatch)
    found = _preflight(REVIEWER)
    assert events == ["codex --version"]  # the folder check refused before any eligibility read or Codex process
    written = codexlaunch.write_home("act-46", reviewer=True, policy=found["policy"])
    assert written["links"] is False and str(_login_dir(world)) in str(written["sign_in"])


@NODES
@pytest.mark.parametrize("name", LOCKS)
def test_a_folder_without_auth_json_checks_every_lock_before_any_codex_process(world, capfd, monkeypatch, tmp_path,
                                                                               node, name):
    _logged_in(capfd)
    (_login_dir(world) / "auth.json").unlink()
    _unsafe_lock(world, tmp_path, name)
    events = _ordered(monkeypatch)
    found = _preflight(node)
    _decided_before_the_probe(events, _lock_problem(world, name))
    written = codexlaunch.write_home("act-47", reviewer=node is REVIEWER, policy=found["policy"])
    assert written["links"] is False and os.path.islink(_login_dir(world) / name)


@NODES
def test_a_folder_without_auth_json_is_still_decided_eligible_before_the_probe(world, capfd, monkeypatch, node):
    _logged_in(capfd)
    (_login_dir(world) / "auth.json").unlink()
    events = _ordered(monkeypatch)
    found = _preflight(node)
    _decided_before_the_probe(events, "ok")
    assert codexlaunch.write_home("act-48", reviewer=node is REVIEWER, policy=found["policy"])["links"] is False


# ---------------------------------------------------------------- the lease on the folder recorded at launch

def _exclusive_free(folder):
    import fcntl
    descriptor = os.open(folder / ".ygg-sign-in.lock", os.O_RDONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
@pytest.mark.parametrize("name", ["log", "tmp"])
def test_the_recorded_folder_lease_refuses_a_log_or_tmp_that_is_not_a_real_folder(world, capfd, tmp_path, name,
                                                                                  kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _not_a_folder(folder, name, kind, tmp_path / "elsewhere")
    assert codexlaunch.take_lease_at(folder, 0) is None
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and problem == str(folder) + "/" + name + NOT_A_FOLDER
    assert not os.path.lexists(folder / ".ygg-sign-in.lock") or _exclusive_free(folder)
    if kind == "link":
        assert os.listdir(tmp_path / "elsewhere") == []


@pytest.mark.parametrize("name", LOCKS)
def test_the_recorded_folder_lease_refuses_an_unsafe_lock(world, capfd, tmp_path, name):
    _logged_in(capfd)
    folder = _login_dir(world)
    if os.path.lexists(folder / name):
        os.unlink(folder / name)
    _unsafe(folder, name, "link", tmp_path / "elsewhere")
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and problem == str(folder) + "/" + name + " is not a regular file of yours"
    assert (tmp_path / "elsewhere").read_text() == "keep"


def test_the_recorded_folder_lease_refuses_a_foreign_entry(world, capfd):
    _logged_in(capfd)
    folder = _login_dir(world)
    (folder / "sessions").mkdir()
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and NOT_OURS in problem
    assert not os.path.lexists(folder / ".ygg-sign-in.lock")


def test_the_recorded_folder_lease_is_taken_on_codexs_own_log_and_tmp(world, capfd, tmp_path):
    folder = _as_codex_left_it(world, capfd, tmp_path)
    lease, problem = codexlaunch.lease_at(folder, 0)
    try:
        assert lease is not None and problem is None and not os.get_inheritable(lease)
        assert not _exclusive_free(folder)
    finally:
        os.close(lease)
    assert _exclusive_free(folder)


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
def test_an_entry_that_changes_type_while_the_lease_is_taken_gives_no_lease(world, capfd, monkeypatch, tmp_path,
                                                                            kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    real = codexlaunch.fcntl.flock

    def flock(descriptor, operation):
        if not os.path.lexists(folder / "tmp"):
            _not_a_folder(folder, "tmp", kind, tmp_path / "elsewhere")
        return real(descriptor, operation)
    monkeypatch.setattr(codexlaunch.fcntl, "flock", flock)
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and problem == str(folder) + "/tmp" + NOT_A_FOLDER
    monkeypatch.undo()
    assert _exclusive_free(folder)


def _launched(world, capfd, activation):
    _logged_in(capfd)
    folder = _login_dir(world)
    written = codexlaunch.write_home(activation)
    assert written["links"] is True
    return folder, written["home"], {"activation": activation, "codex_login_dir": str(folder),
                                     "codex_login_links": True}


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
@pytest.mark.parametrize("name", ["log", "tmp"])
def test_a_folder_that_turns_ineligible_after_write_home_withdraws_the_links_at_lease_time(world, capfd, tmp_path,
                                                                                          name, kind):
    folder, home, data = _launched(world, capfd, "act-71")
    _not_a_folder(folder, name, kind, tmp_path / "elsewhere")
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert (home / "config.toml").exists()
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + "/" + name + NOT_A_FOLDER
    stored = launcher.receipt("act-71")
    assert stored["codex_login_links"] is False and stored["codex_sign_in"] == data["codex_sign_in"]
    claim = codexlaunch.claim_holder(codexlaunch.holder_lock_path("act-71"))
    assert claim is not None  # the holder lock was let go, so nothing keeps a lease for this session
    os.close(claim)
    assert _exclusive_free(folder)


def test_an_eligible_recorded_folder_keeps_its_links_and_gets_the_lease(world, capfd, tmp_path):
    folder, home, data = _launched(world, capfd, "act-72")
    (folder / "log").mkdir()
    (folder / "tmp").mkdir()
    held = launcher.take_sign_in_lease(data)
    try:
        claim, lease = held
        assert claim is not None and lease is not None
        assert os.readlink(home / "auth.json") == str(folder) + "/auth.json"
        assert data["codex_login_links"] is True
    finally:
        launcher.release_sign_in_lease(held)


@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
def test_an_older_record_without_a_recorded_folder_withdraws_the_links_the_same_way(world, capfd, tmp_path, kind):
    folder, home, data = _launched(world, capfd, "act-73")
    del data["codex_login_dir"]
    _not_a_folder(folder, "log", kind, tmp_path / "elsewhere")
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + "/log" + NOT_A_FOLDER
    assert launcher.receipt("act-73")["codex_login_links"] is False


def test_an_older_record_on_an_eligible_folder_still_gets_the_lease(world, capfd):
    folder, home, data = _launched(world, capfd, "act-74")
    del data["codex_login_dir"]
    held = launcher.take_sign_in_lease(data)
    try:
        claim, lease = held
        assert claim is not None and lease is not None and not _exclusive_free(folder)
        assert os.readlink(home / "auth.json") == str(folder) + "/auth.json"
    finally:
        launcher.release_sign_in_lease(held)


# ---------------------------------------------------------------- an unsafe entry found while the lease file opens

LEASE_PROBLEM = "/.ygg-sign-in.lock is not a regular file of yours"


def _lease_turns_unsafe(monkeypatch, folder, kind, elsewhere):
    """The lease file becomes a link (or a FIFO) after the first eligibility check, right before it is opened."""
    real = codexsignin.ensure_file

    def ensure_file(dirfd, name, path, prefix):
        if name == ".ygg-sign-in.lock" and not os.path.islink(folder / name):
            if os.path.lexists(folder / name):
                os.unlink(folder / name)
            _unsafe(folder, name, kind, elsewhere)
        return real(dirfd, name, path, prefix)
    monkeypatch.setattr(codexsignin, "ensure_file", ensure_file)


@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_lease_file_turned_unsafe_before_it_opens_is_named(world, capfd, monkeypatch, tmp_path, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _lease_turns_unsafe(monkeypatch, folder, kind, tmp_path / "elsewhere")
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and problem == str(folder) + LEASE_PROBLEM
    assert (tmp_path / "elsewhere").read_text() == "keep"


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded-folder", "older-record"])
def test_a_lease_file_turned_into_a_link_before_it_opens_withdraws_the_links(world, capfd, monkeypatch, tmp_path,
                                                                            recorded):
    folder, home, data = _launched(world, capfd, "act-81")
    if not recorded:
        del data["codex_login_dir"]
    _lease_turns_unsafe(monkeypatch, folder, "link", tmp_path / "elsewhere")
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + LEASE_PROBLEM
    assert launcher.receipt("act-81")["codex_login_links"] is False


def test_a_lease_that_times_out_still_gives_no_problem(world, capfd):
    import fcntl
    _logged_in(capfd)
    folder = _login_dir(world)
    holder = os.open(folder / ".ygg-sign-in.lock", os.O_RDONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert codexlaunch.lease_at(folder, 0) == (None, None)
    finally:
        os.close(holder)


# ---------------------------------------------------------------- the configured-folder lease checks again

@pytest.mark.parametrize("kind", ["link", "file", "fifo"])
def test_the_configured_folder_lease_checks_eligibility_again_once_held(world, capfd, monkeypatch, tmp_path, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    real = codexsignin.set_up_here
    calls = []

    def set_up_here(descriptor):
        result = real(descriptor)
        calls.append(result)
        if len(calls) == 1:
            _not_a_folder(folder, "tmp", kind, tmp_path / "elsewhere")  # after the first check passed
        return result
    monkeypatch.setattr(codexsignin, "set_up_here", set_up_here)
    assert codexsignin.take_lease_shared(0) is None
    assert calls == [True, False]
    monkeypatch.undo()
    assert _exclusive_free(folder)


def test_the_configured_folder_lease_is_still_taken_on_an_eligible_folder(world, capfd, tmp_path):
    folder = _as_codex_left_it(world, capfd, tmp_path)
    lease = codexsignin.take_lease_shared(0)
    try:
        assert lease is not None and not _exclusive_free(folder)
    finally:
        os.close(lease)


# ---------------------------------------------------------------- an unsafe auth.json and a failed wait

AUTH_PROBLEM = "/auth.json is not a regular file of yours"


def _auth_unsafe(folder, kind, elsewhere):
    os.unlink(folder / "auth.json")
    elsewhere.write_text("keep")
    if kind == "link":
        (folder / "auth.json").symlink_to(elsewhere)
    elif kind == "fifo":
        os.mkfifo(folder / "auth.json")
    elif kind == "folder":
        (folder / "auth.json").mkdir()
    else:
        os.link(elsewhere, folder / "auth.json")


@pytest.mark.parametrize("kind", ["link", "fifo", "folder", "hardlink"])
def test_an_unsafe_auth_json_is_named_by_the_lease(world, capfd, tmp_path, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _auth_unsafe(folder, kind, tmp_path / "elsewhere")
    lease, problem = codexlaunch.lease_at(folder, 0)
    assert lease is None and problem == str(folder) + AUTH_PROBLEM
    assert (tmp_path / "elsewhere").read_text() == "keep"


def test_a_missing_auth_json_still_gives_no_lease_and_no_problem(world, capfd):
    _logged_in(capfd)
    folder = _login_dir(world)
    os.unlink(folder / "auth.json")
    assert codexlaunch.lease_at(folder, 0) == (None, None)


@pytest.mark.parametrize("kind", ["link", "fifo", "folder", "hardlink"])
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded-folder", "older-record"])
def test_an_auth_json_turned_unsafe_after_write_home_withdraws_the_links(world, capfd, tmp_path, recorded, kind):
    folder, home, data = _launched(world, capfd, "act-91")
    if not recorded:
        del data["codex_login_dir"]
    _auth_unsafe(folder, kind, tmp_path / "elsewhere")
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + AUTH_PROBLEM


def _wait_fails(monkeypatch, folder, elsewhere, error):
    """The lease is held elsewhere (or the lock call fails) while `tmp` turns into a regular file."""
    real = codexlaunch.fcntl.flock

    def flock(descriptor, operation):
        lease = folder / ".ygg-sign-in.lock"
        number = descriptor if isinstance(descriptor, int) else descriptor.fileno()
        if not (os.path.exists(lease) and os.fstat(number).st_ino == os.stat(lease).st_ino):
            return real(descriptor, operation)  # another lock, such as the activation's holder lock
        if not os.path.lexists(folder / "tmp"):
            _not_a_folder(folder, "tmp", "file", elsewhere)
        raise error
    monkeypatch.setattr(codexlaunch.fcntl, "flock", flock)


@pytest.mark.parametrize("error", [BlockingIOError(), OSError("lock failed")], ids=["time-out", "lock-error"])
def test_a_folder_turned_ineligible_while_the_lease_is_awaited_is_named(world, capfd, monkeypatch, tmp_path, error):
    _logged_in(capfd)
    folder = _login_dir(world)
    _wait_fails(monkeypatch, folder, tmp_path / "elsewhere", error)
    assert codexlaunch.lease_at(folder, 0) == (None, str(folder) + "/tmp" + NOT_A_FOLDER)


@pytest.mark.parametrize("error", [BlockingIOError(), OSError("lock failed")], ids=["time-out", "lock-error"])
def test_an_ordinary_failed_wait_on_an_eligible_folder_names_nothing(world, capfd, monkeypatch, error):
    _logged_in(capfd)
    folder = _login_dir(world)

    def flock(descriptor, operation):
        raise error
    monkeypatch.setattr(codexlaunch.fcntl, "flock", flock)
    assert codexlaunch.lease_at(folder, 0) == (None, None)


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded-folder", "older-record"])
def test_a_folder_turned_ineligible_during_the_wait_withdraws_the_links(world, capfd, monkeypatch, tmp_path,
                                                                       recorded):
    folder, home, data = _launched(world, capfd, "act-92")
    if not recorded:
        del data["codex_login_dir"]
    monkeypatch.setattr(launcher, "SIGN_IN_LEASE_SECONDS", 0)
    _wait_fails(monkeypatch, folder, tmp_path / "elsewhere", BlockingIOError())
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + "/tmp" + NOT_A_FOLDER


# ---------------------------------------------------------------- a change between the first check and the auth.json read

def _changes_at_auth_read(monkeypatch, change):
    """`change()` runs when the lease reads auth.json the second time, after its first full check passed."""
    real = codexsignin.login_file_ok

    def login_file_ok(descriptor):
        change()
        return real(descriptor)
    monkeypatch.setattr(codexsignin, "login_file_ok", login_file_ok)


@pytest.mark.parametrize("kind", ["link", "fifo", "folder", "hardlink"])
def test_an_auth_json_turned_unsafe_before_the_auth_read_is_named(world, capfd, monkeypatch, tmp_path, kind):
    _logged_in(capfd)
    folder = _login_dir(world)
    _changes_at_auth_read(monkeypatch, lambda: _auth_unsafe(folder, kind, tmp_path / "elsewhere"))
    assert codexlaunch.lease_at(folder, 0) == (None, str(folder) + AUTH_PROBLEM)


def test_a_folder_turned_ineligible_before_the_auth_read_is_named(world, capfd, monkeypatch, tmp_path):
    _logged_in(capfd)
    folder = _login_dir(world)

    def change():
        os.unlink(folder / "auth.json")
        _not_a_folder(folder, "tmp", "file", tmp_path / "elsewhere")
    _changes_at_auth_read(monkeypatch, change)
    assert codexlaunch.lease_at(folder, 0) == (None, str(folder) + "/tmp" + NOT_A_FOLDER)


def test_an_auth_json_removed_before_the_auth_read_still_names_nothing(world, capfd, monkeypatch):
    _logged_in(capfd)
    folder = _login_dir(world)
    _changes_at_auth_read(monkeypatch, lambda: os.unlink(folder / "auth.json"))
    assert codexlaunch.lease_at(folder, 0) == (None, None)


@pytest.mark.parametrize("change", ["unsafe-auth", "ineligible"])
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded-folder", "older-record"])
def test_a_change_before_the_auth_read_withdraws_the_links(world, capfd, monkeypatch, tmp_path, recorded, change):
    folder, home, data = _launched(world, capfd, "act-95")
    if not recorded:
        del data["codex_login_dir"]

    def unsafe():
        _auth_unsafe(folder, "link", tmp_path / "elsewhere")

    def ineligible():
        os.unlink(folder / "auth.json")
        _not_a_folder(folder, "tmp", "file", tmp_path / "elsewhere-2")
    _changes_at_auth_read(monkeypatch, unsafe if change == "unsafe-auth" else ineligible)
    assert launcher.take_sign_in_lease(data) is None
    assert not os.path.lexists(home / "auth.json") and not os.path.lexists(home / "auth.lock")
    expected = AUTH_PROBLEM if change == "unsafe-auth" else "/tmp" + NOT_A_FOLDER
    assert data["codex_login_links"] is False and data["codex_sign_in"] == str(folder) + expected
