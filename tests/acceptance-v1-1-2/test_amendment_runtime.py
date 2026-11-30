import pytest


@pytest.mark.ac('AC-18')
@pytest.mark.parametrize('source', ['explicit', 'local', 'home'])
def test_unreadable_config_fails_without_runs_or_state_changes(d, source):
    d.require_unprivileged()
    path = d.unreadable_config(source)
    before = d.snapshot_state_tracker()
    calls = d.calls()
    result = d.run('status')
    assert result.returncode == 1
    assert str(path) in result.stderr
    if source == 'explicit':
        assert 'cannot be read' in result.stderr.lower()
    assert d.calls() == calls
    assert d.snapshot_state_tracker() == before


@pytest.mark.ac('AC-19')
def test_foreground_merge_check_ignores_reused_pid_and_keeps_sleep_alive(d):
    with d.a11_fixture() as m:
        m.merge_given(check=False)
        baseline = m.run('merge', 'check', 'alpha-p1')
        m.erase_check_record()
        with m.unrelated_running_record() as evidence:
            result = m.run('merge', 'check', 'alpha-p1')
            assert result.returncode == baseline.returncode
            assert result.stdout == baseline.stdout
            assert result.stderr == baseline.stderr
            assert m.record_alive(evidence) is True
        assert evidence.get('alive_throughout') is True
        assert evidence.get('alive_afterwards') is True


@pytest.mark.ac('AC-19')
def test_same_heads_reused_pid_fails_without_setup_or_replacement(d):
    with d.a11_fixture() as m:
        m.merge_given(check=False, setup=m.recording_setup())
        with m.unrelated_running_record() as evidence:
            m.run('conductor', 'tick')
            assert m.record_alive(evidence) is True
            assert m.check_record().get('state') == 'failed'
            assert m.setup_runs() == []
        assert evidence.get('alive_afterwards') is True


@pytest.mark.ac('AC-19')
def test_matching_identity_held_check_runs_setup_once_and_settles(d):
    with d.a11_fixture() as m:
        m.merge_given(check=False, setup=m.recording_setup(held=True))
        m.run('conductor', 'tick')
        m.wait_setup()
        first = m.check_record()
        try:
            m.run('conductor', 'tick')
            second = m.check_record()
            assert first.get('state') == 'running'
            assert first.get('id')
            assert first.get('pid')
            assert second.get('id') == first['id']
            assert second.get('pid') == first['pid']
            assert len(m.setup_runs()) == 1
        finally:
            m.release_setup()
            m.wait_check_result(first)
        m.run('conductor', 'tick')
        record = m.check_record()
        assert record.get('state') == 'passed'
        assert 'pid' not in record
        assert 'process_started_at' not in record
