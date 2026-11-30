import pytest


@pytest.mark.ac('AC-28')
def test_unreadable_profile_fails_before_launch_or_state_change(d):
    d.require_unprivileged()
    profile = d.profile_unreadable()
    before = d.snapshot_state_tracker()
    calls = d.calls()
    result = d.run('launch', 'pm1tl1')
    assert result.returncode == 1
    assert str(profile) in result.stderr
    assert d.calls() == calls
    assert d.snapshot_state_tracker() == before


@pytest.mark.ac('AC-28')
def test_missing_config_preserves_status_fallback(d):
    d.no_config()
    assert d.run('status').returncode == 0


@pytest.mark.ac('AC-20')
def test_reprobe_list_has_p14_without_work_or_codex_calls(d):
    d.use_recording_codex()
    before = d.calls('codex')
    result = d.reprobe('--list')
    assert result.returncode == 0
    assert any(line.startswith('P-14: ') for line in result.stdout.splitlines())
    assert d.calls('codex') == before


@pytest.mark.ac('AC-20')
def test_reprobe_p14_partial_run_never_qualifies_pair(d):
    d.require_macos_codex()
    work = d.T / 'fresh-p14'
    d.mkdir(work)
    result = d.reprobe('--work', work, '--rows', 'P-14')
    assert result.returncode == 0
    assert 'P-14: pass' in result.stdout
    assert 'selected rows passed; this is not a full qualification run' in result.stdout
    assert 'may be added to CODEX_PROBED_VERSIONS' not in result.stdout


@pytest.mark.ac('AC-21')
def test_reprobe_p10_work_paths_with_and_without_spaces(d):
    d.require_macos_codex()
    for name in ['with space', 'nospace']:
        work = d.T / name
        d.mkdir(work)
        result = d.reprobe('--work', work, '--rows', 'P-10')
        assert result.returncode == 0
        assert 'P-10: pass' in result.stdout


@pytest.mark.ac('AC-27')
def test_release_version_and_notes(d):
    assert d.run('--version').stdout.strip() == 'ygg 1.1.2'
    assert d.repo_exists('docs/releases/v1.1.2.md') is True
