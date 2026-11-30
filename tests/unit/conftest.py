import sys

import pytest
import yaml

from yggdrasil import config, util


@pytest.fixture(autouse=True)
def _isolated_state_root(tmp_path, monkeypatch):
    """No unit test ever writes the real state root (~/.local/state/yggdrasil) or the default files root
    (./ygg-tracker, which resolves against the checkout when pytest runs from the repository root): every test
    starts with its own of each, which a test's own fixture may replace."""
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "isolated-state"))
    monkeypatch.setenv("YGG_FILES_ROOT", str(tmp_path / "isolated-tracker"))
    # `ygg lane-check` and `ygg push-guard` switch this process to read-only mode for good; a test that runs
    # them in-process must not leave the next test unable to write.
    monkeypatch.setattr(util, "_READ_ONLY", False)


def _clear_config_caches():
    config.effective.cache_clear()
    config.file_layers.cache_clear()
    config.profile.cache_clear()


# One programme, one project with a TL and a senior user, and an approved PID, for tests that need a whole
# small world (the v1.1.2 unit tests; same setup as `world` in test_round2, kept here so they import no test
# module).
@pytest.fixture
def pid_world(tmp_path, monkeypatch):
    agent = tmp_path / "agent"
    agent.write_text("#!" + sys.executable + "\nimport os, sys, time\n"
                     "open(os.environ['YGG_UNIT_AGENT_LOG'], 'a').write(os.environ.get('YGG_NODE', '') + ' ' + "
                     "' '.join(sys.argv[1:4]) + '\\n')\ntime.sleep(float(os.environ.get('YGG_UNIT_AGENT_SLEEP', '0')))\n")
    agent.chmod(0o755)
    cfg = tmp_path / "config.yaml"
    # Agents use the user's own Claude setup here unless a test sets agent_claude_config_dir in its config (the
    # A11 core default, Yggdrasil's own folder, needs the user's agreement first). The config says so for `ygg`
    # subprocesses; in this process a core file with that one line changed covers tests that write their own
    # config, which still override it.
    cfg.write_text("launch_confirm_seconds: 0.5\nsettle_delay_seconds: 0\nagent_claude_config_dir: ''\n")
    core = tmp_path / "core-yggdrasil.yaml"
    core.write_text("".join(line if not line.startswith("agent_claude_config_dir:") else "agent_claude_config_dir: ''\n"
                            for line in config.CORE.read_text().splitlines(keepends=True)))
    monkeypatch.setattr(config, "CORE", core)
    for key in list(__import__("os").environ):
        if key.startswith("YGG_"):
            monkeypatch.delenv(key, raising=False)
    user_home = tmp_path / "user-home"  # nothing a unit test does reaches the real home folder
    user_home.mkdir()
    # A fresh home has no git identity; macOS git guesses one from the host name, Linux git refuses to commit.
    (user_home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@t\n")
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("YGG_FILES_ROOT", str(tmp_path / "tracker"))
    monkeypatch.setenv("YGG_TRACKER", "files")
    monkeypatch.setenv("YGG_TEST_MODE", "1")
    monkeypatch.setenv("YGG_NOW", "2026-11-16T02:00:00Z")
    monkeypatch.setenv("YGG_CONFIG", str(cfg))
    monkeypatch.setenv("YGG_CLAUDE_BIN", str(agent))
    monkeypatch.setenv("YGG_CODEX_BIN", str(agent))
    monkeypatch.setenv("YGG_UNIT_AGENT_LOG", str(tmp_path / "agent.log"))
    load = tmp_path / "load"
    load.write_text("0.1")
    monkeypatch.setenv("YGG_HOST_LOAD_FILE", str(load))
    monkeypatch.setenv("YGG_PLATFORM_STATE", str(tmp_path / "platform"))
    monkeypatch.chdir(tmp_path)
    _clear_config_caches()
    from yggdrasil import commands
    home = tmp_path / "home"
    home.mkdir()
    commands.programme_create("alpha", "alpha", str(home), "vault-docs")
    commands.project_create("p1", "alpha", "pm1")
    commands.node_add("tl1", "tl", "pm1")
    commands.node_add("su1", "su", "pm1", "tl1")
    header = {"schema": "ygg.pid.v1", "project": "p1", "programme": "alpha", "repos": [],
              "stages": [{"number": 1, "planned_end": "2026-11-17T17:00:00Z"},
                         {"number": 2, "planned_end": "2026-11-18T17:00:00Z"}],
              "tolerances": {"time": "P1D"},
              "business_case": {"why": "w", "benefit": "b", "cost": {}, "risks": [], "stop_if": "s"}}
    commands.tracker_write("pm1", "p1", "pid", "---\n" + yaml.safe_dump(header) + "---\n# PID\n")
    commands.pid_approve("p1")
    yield tmp_path
    _clear_config_caches()
