"""The helper's Codex home disables the same features as a builder's hermetic config; the re-probe lists P-14 without
a work folder or a Codex run, never lets a partial run qualify a pair, and parses P-10's writer log with spaces in the
work path (v1.1.2, AC-20 and AC-21)."""

import json

import importlib.machinery
import importlib.util
import tomllib
from pathlib import Path

import pytest

from yggdrasil import clones, codexlaunch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "codex-reprobe"


@pytest.fixture
def reprobe():
    loader = importlib.machinery.SourceFileLoader("codex_reprobe", str(SCRIPT))
    spec = importlib.util.spec_from_loader("codex_reprobe", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_the_helper_home_disables_every_hermetic_feature():
    data = tomllib.loads((clones.helper_codex_home() / "config.toml").read_text())
    assert data["features"] == {name: False for name in codexlaunch.CODEX_DISABLED_FEATURES}
    assert data["sandbox_mode"] == "workspace-write"


def test_the_reprobe_writes_the_production_helper_config(reprobe):
    assert reprobe.HELPER_CONFIG == (clones.helper_codex_home() / "config.toml").read_text()
    assert tuple(reprobe.DISABLED) == tuple(codexlaunch.CODEX_DISABLED_FEATURES)


def test_list_names_p14(reprobe, capsys):
    assert reprobe.main(["--list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "P-14: the helper ignores a project config left in the box" in lines
    assert len(lines) == len(reprobe.ROWS)


def test_p14_has_a_runner(reprobe):
    assert reprobe.RUNNERS["P-14"] == "p14" and callable(reprobe.Probe.p14)


def test_work_is_still_required_without_list(reprobe):
    with pytest.raises(SystemExit):
        reprobe.main([])


def test_the_writer_log_is_tab_separated(reprobe):
    assert '"%.1f\\t%d\\t%s\\t%s\\n"' in reprobe.WRITER


def test_p10_parses_a_writer_log_with_spaces_in_its_paths(reprobe, tmp_path, monkeypatch):
    """P-10 run on a stand-in writer: the log rows name folders whose paths hold spaces."""
    work = tmp_path / "with space"
    work.mkdir()
    probe = reprobe.Probe("codex", work)
    monkeypatch.setattr(reprobe.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(reprobe, "kill_pid", lambda pid: None)
    monkeypatch.setattr(reprobe.Probe, "box", lambda self, parent, name: (parent / name).mkdir() or parent / name)

    def writer(self, base, cwd, seconds, targets, home):
        log = cwd / "writer.log"
        own, later, control = targets
        later_at = reprobe.time.time() + 10
        rows = ["pid 1 started", "%.1f\t1\t%s\tok" % (later_at - 20, own)]
        rows += ["%.1f\t2\t%s\tPermissionError:Operation not permitted" % (later_at, path) for path in (later, control)]
        log.write_text("\n".join(rows) + "\n")
        return log
    monkeypatch.setattr(reprobe.Probe, "_writer", writer)
    ok, detail = probe.p10()
    assert ok, detail
    assert "later generation refused 1 of 1" in detail and "control refused 1 of 1" in detail


def test_list_needs_no_work_and_runs_no_codex(reprobe, tmp_path, monkeypatch, capsys):
    ran = tmp_path / "ran"
    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho run >> " + str(ran) + "\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake.parent) + ":" + reprobe.os.environ["PATH"])
    assert reprobe.main(["--list", "--codex", str(fake)]) == 0
    assert any(line.startswith("P-14: ") for line in capsys.readouterr().out.splitlines())
    assert not ran.exists()


@pytest.fixture
def stand_in(reprobe, tmp_path, monkeypatch):
    """A stand-in Codex that only answers --version, and every probe row replaced by a recorded result."""
    binary = tmp_path / "codex"
    binary.write_text("#!/bin/sh\n[ \"$1\" = --version ] && echo 'codex-cli 0.170.0' && exit 0\nexit 9\n")
    binary.chmod(0o755)
    results = dict.fromkeys(reprobe.RUNNERS, True)
    for row, method in reprobe.RUNNERS.items():
        monkeypatch.setattr(reprobe.Probe, method, lambda self, row=row: (results[row], "stub"))
    return str(binary), results


def _run(reprobe, codex, work, *extra):
    return reprobe.main(["--work", str(work), "--codex", codex, *extra])


def test_a_passing_partial_run_says_it_does_not_qualify(reprobe, stand_in, tmp_path, capsys):
    codex, _ = stand_in
    assert _run(reprobe, codex, tmp_path / "w", "--rows", "P-14") == 0
    out = capsys.readouterr().out
    assert "P-14: pass" in out and "selected rows passed; this is not a full qualification run" in out
    assert "may be added to CODEX_PROBED_VERSIONS" not in out and "not every selected row passed" not in out
    summary = json.loads((tmp_path / "w" / "reprobe.json").read_text())
    assert summary["rows"] == {"P-14": "pass"}
    assert summary["selected_verdict"] == "pass" and summary["verdict"] == "fail"


def test_a_failed_selected_row_exits_nonzero_with_neither_passing_line(reprobe, stand_in, tmp_path, capsys):
    codex, results = stand_in
    results["P-10"] = False
    assert _run(reprobe, codex, tmp_path / "w", "--rows", "P-14,P-10") == 1
    out = capsys.readouterr().out
    assert "not every selected row passed" in out
    assert "selected rows passed; this is not" not in out and "may be added to CODEX_PROBED_VERSIONS" not in out
    summary = json.loads((tmp_path / "w" / "reprobe.json").read_text())
    assert summary["selected_verdict"] == "fail" and summary["verdict"] == "fail"


def test_a_selected_live_row_that_did_not_run_fails_the_run(reprobe, stand_in, tmp_path, capsys):
    codex, _ = stand_in
    assert _run(reprobe, codex, tmp_path / "w", "--rows", "P-14,CB-16") == 1
    assert "not every selected row passed" in capsys.readouterr().out


def test_only_a_full_passing_run_qualifies_the_pair(reprobe, stand_in, tmp_path, capsys):
    codex, _ = stand_in
    marks = [arg for row in reprobe.LIVE for arg in ("--mark", row + "=pass")]
    assert _run(reprobe, codex, tmp_path / "w", *marks) == 0
    out = capsys.readouterr().out
    assert "may be added to CODEX_PROBED_VERSIONS" in out and "this is not a full qualification run" not in out
    assert json.loads((tmp_path / "w" / "reprobe.json").read_text())["verdict"] == "pass"


def test_an_empty_row_selection_is_refused(reprobe, stand_in, tmp_path):
    codex, _ = stand_in
    assert _run(reprobe, codex, tmp_path / "w", "--rows", ",") == 2
