"""A merge-check record is trusted only when its pid and start identity match: only then is the job signalled or
treated as running. A live pid whose identity can't be read is uncertain (no signal, no replacement, reported,
retried); a job that is gone is recorded as failed and nothing new starts by itself (v1.1.2, AC-19)."""

import os
import signal
import subprocess
import time

import pytest

from yggdrasil import mergecheck, state, util

PROJECT = "p1"
KILLPG, KILL = os.killpg, os.kill  # the real ones, for teardown after a test replaced them
HEADS = ("a" * 40, "b" * 40)


@pytest.fixture
def sleeper():
    process = subprocess.Popen(["sleep", "300"], start_new_session=True)
    deadline = time.monotonic() + 5
    while util.process_start(process.pid) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    yield process
    if process.poll() is None:
        KILLPG(process.pid, signal.SIGKILL)
    process.wait()


def _record(process, started, heads=HEADS, **extra):
    return dict({"id": "p1-check1", "project": PROJECT, "repo": "/r", "main": heads[0], "integration": heads[1],
                 "state": "running", "pid": process.pid, "process_started_at": started,
                 "started_at": util.iso(), "revision": 3}, **extra)


def _real(process):
    return util.process_start(process.pid)


@pytest.fixture
def signals(monkeypatch):
    """Every kill signal sent, as ("group", pgid, sig) or ("process", pid, sig); liveness probes are left out.
    A stop looks at the process again after its signal, which may reap a child of this test, so tests check
    the signal here and that the process has ended (its exit status may then read 0)."""
    sent = []
    real_killpg, real_kill = os.killpg, os.kill

    def killpg(pgid, sig):
        sent.append(("group", pgid, sig))
        return real_killpg(pgid, sig)

    def kill(pid, sig):
        if sig != 0:
            sent.append(("process", pid, sig))
        return real_kill(pid, sig)
    monkeypatch.setattr(os, "killpg", killpg)
    monkeypatch.setattr(os, "kill", kill)
    return sent


def _killed_group(process):
    return [("group", process.pid, signal.SIGKILL)]


def test_a_replaced_pid_is_gone(sleeper):
    assert mergecheck._job_identity(_record(sleeper, "s:1.000000")) == mergecheck.GONE
    assert mergecheck._job_alive(_record(sleeper, "s:1.000000")) is False


def test_a_replaced_pid_is_never_signalled(sleeper):
    mergecheck._stop_job(_record(sleeper, "s:1.000000"))
    time.sleep(0.2)
    assert sleeper.poll() is None


def test_the_real_job_is_running_and_is_stopped(sleeper, signals):
    data = _record(sleeper, _real(sleeper))
    assert mergecheck._job_identity(data) == mergecheck.RUNNING
    assert mergecheck._stop_job(data) == mergecheck.STOPPED
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)


@pytest.mark.parametrize("recorded", [None, "", "not a start time"])
def test_a_live_pid_without_a_readable_recorded_identity_is_uncertain(sleeper, recorded):
    data = _record(sleeper, recorded)
    assert mergecheck._job_identity(data) == mergecheck.UNCERTAIN
    mergecheck._stop_job(data)
    time.sleep(0.2)
    assert sleeper.poll() is None


def test_a_live_pid_whose_identity_lookup_fails_is_uncertain_and_never_signalled(sleeper, monkeypatch):
    data = _record(sleeper, _real(sleeper))
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    assert mergecheck._job_identity(data) == mergecheck.UNCERTAIN
    mergecheck._stop_job(data)
    time.sleep(0.2)
    assert sleeper.poll() is None


def test_a_dead_pid_is_gone_and_not_signalled(monkeypatch):
    process = subprocess.Popen(["true"], start_new_session=True)
    process.wait()
    calls = []
    monkeypatch.setattr(os, "killpg", lambda *a: calls.append(a))
    data = {"pid": process.pid, "process_started_at": "s:1.000000"}
    assert mergecheck._job_identity(data) == mergecheck.GONE
    mergecheck._stop_job(data)
    assert calls == []


# ---------------------------------------------------------------- the conductor step


@pytest.fixture
def step(tmp_path, monkeypatch):
    """One executing git project whose packages are merged, with the record held in memory and every write,
    start and finish recorded."""
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    util.ensure_dir(tmp_path / "state")
    world = {"record": {}, "heads": HEADS, "merged": True, "started": [], "finished": [], "saved": [],
             "back": []}
    monkeypatch.setattr(mergecheck, "record", lambda project_id: dict(world["record"]))
    monkeypatch.setattr(mergecheck, "is_git_project", lambda project: True)
    monkeypatch.setattr(mergecheck, "approved_repo_paths", lambda project_id: ["/r"])
    monkeypatch.setattr(mergecheck, "last_stage_approved", lambda project_id: True)
    monkeypatch.setattr(mergecheck, "pair", lambda repo, project_id: world["heads"])
    monkeypatch.setattr(mergecheck, "packages_merged", lambda project_id: world["merged"])
    monkeypatch.setattr(mergecheck, "contains", lambda repo, older, newer: False)
    monkeypatch.setattr(mergecheck, "_cleanup_worktrees", lambda repo: None)
    monkeypatch.setattr(mergecheck, "_back_to_executing", lambda project_id: world["back"].append(project_id))
    monkeypatch.setattr(mergecheck, "_start", lambda *a, **k: world["started"].append(a))
    monkeypatch.setattr(mergecheck, "_finish", lambda project, data, outcome: world["finished"].append(outcome))
    monkeypatch.setattr(mergecheck, "save_if_owner",
                        lambda project_id, owner, data, **k: world["saved"].append(data) or True)
    return world


PROJECT_ROW = {"id": PROJECT, "state": "executing", "pm": "pm1"}


def _tick():
    mergecheck._project_step(dict(PROJECT_ROW))


def _uncertain_alerts():
    return [row for row in state.alerts() if row.get("kind") == mergecheck.UNCERTAIN_KIND]


def test_same_heads_uncertain_is_reported_once_and_left_alone(step, sleeper, monkeypatch):
    step["record"] = _record(sleeper, _real(sleeper), started_at="2026-01-01T00:00:00Z")  # long past the timeout
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    _tick()
    assert sleeper.poll() is None
    assert step["finished"] == [] and step["started"] == [] and step["saved"] == []
    assert len(_uncertain_alerts()) == 1


def test_same_heads_uncertain_finishes_normally_once_the_lookup_works(step, sleeper, monkeypatch):
    step["record"] = _record(sleeper, _real(sleeper))
    real = util.process_start
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    monkeypatch.setattr(util, "process_start", real)
    _tick()  # verifiably running, within the timeout: still left to run
    assert step["finished"] == [] and sleeper.poll() is None
    util.write_json(mergecheck.result_path("p1-check1"), {"state": "passed", "reason": "ok"})
    _tick()
    assert [outcome["state"] for outcome in step["finished"]] == ["passed"]
    assert step["started"] == []


def test_same_heads_reused_pid_is_failed_without_signal_or_replacement(step, sleeper):
    step["record"] = _record(sleeper, "s:1.000000")
    _tick()
    assert sleeper.poll() is None
    assert [outcome["reason"] for outcome in step["finished"]] == ["the check stopped without a result"]
    assert step["started"] == []


def test_a_timed_out_verified_job_is_stopped_and_failed(step, sleeper, signals):
    step["record"] = _record(sleeper, _real(sleeper), started_at="2026-01-01T00:00:00Z")
    _tick()
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)
    assert [outcome["reason"] for outcome in step["finished"]] == [mergecheck._timeout_reason()]
    assert step["started"] == []


def test_changed_heads_while_uncertain_start_no_replacement(step, sleeper, monkeypatch):
    step["record"] = _record(sleeper, _real(sleeper))
    step["heads"] = ("c" * 40, HEADS[1])
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    assert sleeper.poll() is None and step["started"] == [] and len(_uncertain_alerts()) == 1


def test_changed_heads_with_a_matching_identity_stop_the_job_and_start_anew(step, sleeper, signals):
    step["record"] = _record(sleeper, _real(sleeper))
    step["heads"] = ("c" * 40, HEADS[1])
    _tick()
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)
    assert len(step["started"]) == 1


def test_changed_heads_with_a_reused_pid_never_signal_it(step, sleeper):
    step["record"] = _record(sleeper, "s:1.000000")
    step["heads"] = ("c" * 40, HEADS[1])
    _tick()
    time.sleep(0.2)
    assert sleeper.poll() is None and len(step["started"]) == 1


def test_a_package_leaving_merged_never_signals_an_uncertain_job(step, sleeper, monkeypatch):
    step["record"] = _record(sleeper, _real(sleeper))
    step["merged"] = False
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    assert sleeper.poll() is None and step["saved"] == [] and len(_uncertain_alerts()) == 1


def test_a_package_leaving_merged_stops_a_verified_job_and_cancels_it(step, sleeper, signals):
    step["record"] = _record(sleeper, _real(sleeper))
    step["merged"] = False
    _tick()
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)
    assert [data["state"] for data in step["saved"]] == ["cancelled"]


def test_a_package_leaving_merged_never_signals_a_reused_pid(step, sleeper):
    step["record"] = _record(sleeper, "s:1.000000")
    step["merged"] = False
    _tick()
    time.sleep(0.2)
    assert sleeper.poll() is None
    assert [data["state"] for data in step["saved"]] == ["cancelled"]


# ---------------------------------------------------------------- the foreground command


@pytest.fixture
def foreground(tmp_path, monkeypatch):
    monkeypatch.setenv("YGG_STATE_ROOT", str(tmp_path / "state"))
    held = {"record": {}, "saved": [], "ran": []}
    import yggdrasil.commands
    import yggdrasil.gitops
    import yggdrasil.rehydrate
    monkeypatch.setattr(yggdrasil.commands, "_project_for", lambda project_id: dict(PROJECT_ROW))
    monkeypatch.setattr(yggdrasil.gitops, "_caller_is_pm", lambda project: None)
    monkeypatch.setattr(yggdrasil.gitops, "finish_publications", lambda *a: None)
    monkeypatch.setattr(yggdrasil.rehydrate, "replay_journal", lambda: None)
    monkeypatch.setattr(mergecheck, "resolve_repo", lambda project_id, repo: "/r")
    monkeypatch.setattr(mergecheck, "pair", lambda repo, project_id: HEADS)
    monkeypatch.setattr(mergecheck, "record", lambda project_id: dict(held["record"]))
    monkeypatch.setattr(mergecheck, "save_record", lambda project_id, data, **k: held["saved"].append(data))
    monkeypatch.setattr(mergecheck, "run_check", lambda *a: held["ran"].append(a) or {"state": "passed"})
    monkeypatch.setattr(mergecheck, "_finish", lambda project, data, outcome: None)
    return held


def test_the_foreground_check_refuses_while_the_old_job_is_uncertain(foreground, sleeper, monkeypatch):
    foreground["record"] = _record(sleeper, _real(sleeper))
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    with pytest.raises(util.YggError) as error:
        mergecheck.check_verb(PROJECT, None)
    assert error.value.code == util.EXIT_REFUSED and "can't be confirmed" in error.value.message
    assert sleeper.poll() is None and foreground["saved"] == [] and foreground["ran"] == []


def test_the_foreground_check_replaces_a_job_with_a_matching_identity(foreground, sleeper, signals):
    foreground["record"] = _record(sleeper, _real(sleeper))
    mergecheck.check_verb(PROJECT, None)
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)
    assert len(foreground["ran"]) == 1 and foreground["saved"][0]["pid"] == os.getpid()


def test_the_foreground_check_runs_past_a_reused_pid_without_signalling_it(foreground, sleeper):
    foreground["record"] = _record(sleeper, "s:1.000000")
    mergecheck.check_verb(PROJECT, None)
    time.sleep(0.2)
    assert sleeper.poll() is None and len(foreground["ran"]) == 1


# ---------------------------------------------------------------- stop outcomes (rework 1, B01, B02, B04)


@pytest.fixture
def held(tmp_path):
    """A real check process held in a recording setup command: it writes one line per setup run, then waits."""
    runs = tmp_path / "setup-runs"
    setup = tmp_path / "setup"
    setup.write_text("#!/bin/sh\necho run >> '" + str(runs) + "'\nexec sleep 300\n")
    setup.chmod(0o755)
    process = subprocess.Popen([str(setup)], start_new_session=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not (runs.exists() and util.process_start(process.pid)):
        time.sleep(0.05)
    process.setup, process.runs = setup, runs
    yield process
    if process.poll() is None:
        KILLPG(process.pid, signal.SIGKILL)
    process.wait()


def _setup_runs(process):
    return len(process.runs.read_text().splitlines()) if process.runs.exists() else 0


def _readable_then_not(monkeypatch, process, readable=1):
    """The held pid's identity reads correctly on the first `readable` lookups and can't be read after that."""
    real = util.process_start
    seen = []

    def lookup(pid):
        if pid != process.pid:
            return real(pid)
        seen.append(pid)
        return real(pid) if len(seen) <= readable else None
    monkeypatch.setattr(util, "process_start", lookup)
    return seen


def test_stop_outcomes_name_what_happened(sleeper, signals, monkeypatch):
    assert mergecheck._stop_job(_record(sleeper, "s:1.000000")) == mergecheck.GONE
    real = util.process_start
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    assert mergecheck._stop_job(_record(sleeper, "s:1.000000")) == mergecheck.UNCERTAIN
    monkeypatch.setattr(util, "process_start", real)
    assert signals == []
    assert mergecheck._stop_job(_record(sleeper, _real(sleeper))) == mergecheck.STOPPED
    assert sleeper.poll() is not None and signals == _killed_group(sleeper)


def test_a_failed_signal_is_uncertain(sleeper, monkeypatch):
    def refuse(*args):
        raise PermissionError("not permitted")
    monkeypatch.setattr(os, "killpg", refuse)
    assert mergecheck._stop_job(_record(sleeper, _real(sleeper))) == mergecheck.UNCERTAIN
    assert sleeper.poll() is None


def test_same_heads_timed_out_job_turning_uncertain_while_stopping_keeps_its_ownership(step, held, signals,
                                                                                       monkeypatch):
    step["record"] = _record(held, _real(held), started_at="2026-01-01T00:00:00Z")  # long past the timeout
    real = util.process_start
    seen = _readable_then_not(monkeypatch, held)
    _tick()
    assert len(seen) == 2  # the step's identity read, then the stop's own read
    time.sleep(0.2)
    assert held.poll() is None and _setup_runs(held) == 1 and signals == []
    assert step["finished"] == [] and step["started"] == [] and step["saved"] == []
    assert len(_uncertain_alerts()) == 1
    monkeypatch.setattr(util, "process_start", real)
    _tick()  # a later tick, with the identity readable again: stopped and failed by timeout
    assert held.poll() is not None and signals == _killed_group(held)
    assert [outcome["reason"] for outcome in step["finished"]] == [mergecheck._timeout_reason()]
    assert step["started"] == [] and _setup_runs(held) == 1


def _refuse_signals(monkeypatch, error=PermissionError):
    """Every kill signal fails with `error` and reaches no process; liveness probes still work."""
    real_kill = os.kill

    def refuse(*args):
        raise error("refused")

    def kill(pid, sig):
        if sig == 0:
            return real_kill(pid, sig)
        raise error("refused")
    monkeypatch.setattr(os, "killpg", refuse)
    monkeypatch.setattr(os, "kill", kill)


# A missing group at the signal proves only that the group is gone: the recorded process can still be alive.
SIGNAL_ERRORS = [PermissionError, ProcessLookupError]


@pytest.mark.parametrize("error", SIGNAL_ERRORS)
@pytest.mark.parametrize("path", ["same-heads", "changed-heads", "unmerged"])
def test_a_failed_signal_keeps_ownership_in_the_conductor(step, held, monkeypatch, path, error):
    monkeypatch.setattr(mergecheck, "STOP_SETTLE_SECONDS", 0.3)
    _refuse_signals(monkeypatch, error)
    step["record"] = _record(held, _real(held), started_at="2026-01-01T00:00:00Z")
    if path == "changed-heads":
        step["heads"] = ("c" * 40, HEADS[1])
    elif path == "unmerged":
        step["merged"] = False
    _tick()
    assert step["started"] == [] and step["saved"] == [] and step["finished"] == []
    assert len(_uncertain_alerts()) == 1
    assert held.poll() is None and _setup_runs(held) == 1


@pytest.mark.parametrize("error", SIGNAL_ERRORS)
def test_a_failed_signal_keeps_ownership_in_the_foreground(foreground, held, monkeypatch, error):
    monkeypatch.setattr(mergecheck, "STOP_SETTLE_SECONDS", 0.3)
    _refuse_signals(monkeypatch, error)
    foreground["record"] = _record(held, _real(held))
    with pytest.raises(util.YggError) as error:
        mergecheck.check_verb(PROJECT, None)
    assert "can't be confirmed" in error.value.message
    assert foreground["saved"] == [] and foreground["ran"] == []
    assert held.poll() is None and _setup_runs(held) == 1


def test_the_foreground_check_reads_the_identity_once_and_runs_only_after_the_old_job_is_stopped(
        foreground, held, monkeypatch):
    foreground["record"] = _record(held, _real(held))
    seen = _readable_then_not(monkeypatch, held)
    reads_at_signal = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: reads_at_signal.append(len(seen)) or KILLPG(pgid, sig))
    old_job_ended = []

    def run_check(*args):
        old_job_ended.append(held.poll() is not None)  # no wait here: the old job must already have exited
        with held.runs.open("a") as runs:
            runs.write("run\n")  # the new check's own setup run
        return {"state": "passed"}
    monkeypatch.setattr(mergecheck, "run_check", run_check)
    mergecheck.check_verb(PROJECT, None)
    assert reads_at_signal == [1]  # one identity read decided the signal
    assert old_job_ended == [True] and _setup_runs(held) == 2


def test_the_changed_heads_path_reads_the_identity_once(step, held, monkeypatch):
    step["record"] = _record(held, _real(held))
    step["heads"] = ("c" * 40, HEADS[1])
    seen = _readable_then_not(monkeypatch, held)
    reads_at_signal = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: reads_at_signal.append(len(seen)) or KILLPG(pgid, sig))
    started = []
    monkeypatch.setattr(mergecheck, "_start", lambda *a, **k: started.append(held.poll() is not None))
    _tick()
    assert reads_at_signal == [1]  # one identity read decided the signal
    assert started == [True]  # the old job had exited before the new one started, with no wait in the start


def test_liveness_that_cant_be_observed_is_uncertain(sleeper, monkeypatch):
    data = _record(sleeper, _real(sleeper))
    monkeypatch.setattr(util, "pid_state", lambda pid: None)
    assert mergecheck._job_identity(data) == mergecheck.UNCERTAIN
    assert mergecheck._stop_job(data) == mergecheck.UNCERTAIN
    assert sleeper.poll() is None


def test_pid_state_counts_a_failed_observation_as_unknown(sleeper, monkeypatch):
    assert util.pid_state(sleeper.pid) is True
    real_kill = os.kill

    def kill(pid, sig):
        if pid == sleeper.pid:
            raise OSError("cannot observe")
        return real_kill(pid, sig)
    monkeypatch.setattr(os, "kill", kill)
    assert util.pid_state(sleeper.pid) is None
    monkeypatch.undo()

    def no_ps(*args, **kwargs):
        raise OSError("no ps")
    monkeypatch.setattr(subprocess, "run", no_ps)
    assert util.pid_state(sleeper.pid) is None
    monkeypatch.undo()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    assert util.pid_state(sleeper.pid) is None  # ps answered nothing, yet the pid still exists


def test_pid_state_knows_an_exited_pid():
    process = subprocess.Popen(["true"])
    process.wait()
    assert util.pid_state(process.pid) is False
    assert util.pid_state(None) is False and util.pid_state(1) is False


@pytest.mark.parametrize("recorded", ["s:1e999", "s:inf", "s:-inf", "s:nan", "s:-5", "s:" + "9" * 400, 1e999])
def test_a_non_finite_or_invalid_recorded_identity_is_uncertain_without_a_crash(sleeper, recorded):
    data = _record(sleeper, recorded)
    assert mergecheck._job_identity(data) == mergecheck.UNCERTAIN
    assert mergecheck._stop_job(data) == mergecheck.UNCERTAIN
    assert sleeper.poll() is None


@pytest.mark.parametrize("text", ["1e999", "inf", "nan", "-1", "x", "9" * 400])
def test_start_seconds_rejects_what_isnt_a_finite_time(text):
    assert util.start_seconds(text) is None


# ---------------------------------------------------------------- the uncertain alert reaches the user (rework 1)


def test_the_uncertain_alert_is_for_the_user_with_the_recovery_step(step, sleeper, monkeypatch):
    from yggdrasil import alertkinds
    assert alertkinds.classify(mergecheck.UNCERTAIN_KIND, {}) == alertkinds.USER
    step["record"] = _record(sleeper, _real(sleeper))
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    [alert] = _uncertain_alerts()
    assert alert["class"] == alertkinds.USER and alert["pid"] == sleeper.pid
    assert "stop it yourself" in alert["next_step"] and "records the check as failed" in alert["next_step"]
    assert "ps -p <pid>" in alert["next_step"]
    assert alertkinds.show(for_user=True, as_json=False).count(mergecheck.UNCERTAIN_KIND) == 1


def test_the_uncertain_alert_names_its_pid_in_every_text_the_user_sees(step, sleeper, monkeypatch, tmp_path):
    from yggdrasil import alertdelivery, alertkinds, config, t3
    step["record"] = _record(sleeper, _real(sleeper))
    monkeypatch.setattr(util, "process_start", lambda pid: None)
    _tick()
    [alert] = _uncertain_alerts()
    pid = "process id " + str(sleeper.pid)
    delivered = alertdelivery.text_of(alert)
    assert pid in delivered and delivered.endswith(alert["next_step"])
    real_get = config.get
    monkeypatch.setattr(config, "get", lambda key, default=None: "thread-1" if key == "alert_t3_thread"
                        else "on" if key == "alert_macos" else real_get(key, default))
    fake_t3 = tmp_path / "t3"
    fake_t3.write_text("#!/bin/sh\n")
    fake_t3.chmod(0o755)
    monkeypatch.setattr(t3, "binary", lambda: str(fake_t3))
    assert alertdelivery._argv("t3", alert)[-1] == delivered
    assert pid in alertdelivery._argv("osascript", alert)[-1]
    [line] = [row for row in alertkinds.show(for_user=True, as_json=False).splitlines()
              if mergecheck.UNCERTAIN_KIND in row]
    assert pid in line


# ---------------------------------------------------------------- the signal follows the real group (rework 2, B2-01)


@pytest.fixture
def controller():
    """A live process in this test's own group, as a foreground `ygg merge check` runs in its caller's group:
    its pgid differs from its pid."""
    process = subprocess.Popen(["sleep", "300"])
    deadline = time.monotonic() + 5
    while util.process_start(process.pid) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert os.getpgid(process.pid) == os.getpgrp() != process.pid
    yield process
    if process.poll() is None:
        KILL(process.pid, signal.SIGKILL)
    process.wait()


def test_a_foreground_controller_is_stopped_by_its_pid_alone(controller, signals):
    assert mergecheck._stop_job(_record(controller, _real(controller))) == mergecheck.STOPPED
    assert controller.poll() is not None
    assert signals == [("process", controller.pid, signal.SIGKILL)]  # never the group this test runs in


def test_the_foreground_check_replaces_a_foreground_controller_by_its_pid(foreground, controller, signals):
    foreground["record"] = _record(controller, _real(controller))
    mergecheck.check_verb(PROJECT, None)
    assert controller.poll() is not None and signals == [("process", controller.pid, signal.SIGKILL)]
    assert len(foreground["ran"]) == 1


def test_a_missing_group_with_the_recorded_process_alive_is_uncertain(sleeper, monkeypatch):
    monkeypatch.setattr(mergecheck, "STOP_SETTLE_SECONDS", 0.3)
    _refuse_signals(monkeypatch, ProcessLookupError)
    assert mergecheck._stop_job(_record(sleeper, _real(sleeper))) == mergecheck.UNCERTAIN
    assert sleeper.poll() is None


def test_a_missing_foreground_controller_pid_while_it_lives_is_uncertain(controller, monkeypatch):
    monkeypatch.setattr(mergecheck, "STOP_SETTLE_SECONDS", 0.3)
    _refuse_signals(monkeypatch, ProcessLookupError)
    assert mergecheck._stop_job(_record(controller, _real(controller))) == mergecheck.UNCERTAIN
    assert controller.poll() is None


def test_a_signal_that_leaves_the_process_alive_is_uncertain(sleeper, monkeypatch):
    monkeypatch.setattr(mergecheck, "STOP_SETTLE_SECONDS", 0.3)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: None)  # delivered, yet the process stays
    assert mergecheck._stop_job(_record(sleeper, _real(sleeper))) == mergecheck.UNCERTAIN
    assert sleeper.poll() is None


def test_a_missing_group_after_the_job_exited_is_gone(sleeper, monkeypatch):
    data = _record(sleeper, _real(sleeper))

    def exited_first(pgid, sig):
        KILLPG(pgid, signal.SIGKILL)
        raise ProcessLookupError("gone")
    monkeypatch.setattr(os, "killpg", exited_first)
    assert mergecheck._stop_job(data) == mergecheck.GONE
    assert sleeper.poll() is not None
