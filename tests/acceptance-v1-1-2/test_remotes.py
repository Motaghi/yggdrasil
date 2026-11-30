from copy import deepcopy

import pytest


@pytest.mark.ac('AC-07')
@pytest.mark.parametrize('origin,expected', [
    ('https://bob:s3cret-tok@example.test/org/repo.git', 'https://example.test/org/repo.git'),
    ('https://bob@example.test/org/repo.git', 'https://example.test/org/repo.git'),
    ('ssh://git:pw-tok@example.test/org/repo.git', 'ssh://git@example.test/org/repo.git'),
    ('git@example.test:org/repo.git', 'git@example.test:org/repo.git')])
def test_approved_remote_stripped_in_box_and_state(factory, origin, expected):
    d = factory(remote=origin)
    assert d.approval.returncode == 0
    d.made_lane()
    assert d.git_text(d.clone, 'config', 'remote.origin.url') == expected
    text = d.tree_text(d.S) + d.tree_text(d.F)
    assert 's3cret-tok' not in text
    assert 'pw-tok' not in text


@pytest.mark.ac('AC-07')
def test_old_approval_migration_preserves_every_other_field(factory):
    d = factory(remote='https://bob:s3cret-tok@example.test/org/repo.git', old=True)
    before = deepcopy(d.approved_record())
    d.run('status')
    after = d.approved_record()
    def stripped(value):
        result = deepcopy(value)
        result['remote_at_approval'] = {
            home: {remote: ['https://example.test/org/repo.git' for _ in urls]
                   for remote, urls in remotes.items()}
            for home, remotes in value['remote_at_approval'].items()}
        return result
    assert before and after == stripped(before)
    assert 'https://example.test/org/repo.git' in str(after)
    d.authorised()
    d.made_lane()
    assert d.git_text(d.clone, 'config', 'remote.origin.url') == 'https://example.test/org/repo.git'
    d.commit_file(d.clone, 'src/a.py', 'a', 'clean range')
    assert d.direct_guard('https://example.test/org/repo.git').returncode == 0
    assert 's3cret-tok' not in d.tree_text(d.S) + d.tree_text(d.F)


@pytest.mark.ac('AC-07')
@pytest.mark.parametrize('url', ['https://bob:s3cret-tok@other.test/org/repo.git',
    'https://bob:s3cret-tok@example.test/org/other.git'])
def test_direct_guard_denials_do_not_disclose_remote_password(factory, url):
    d = factory(remote='https://bob:s3cret-tok@example.test/org/repo.git')
    d.authorised()
    d.made_lane()
    d.commit_file(d.clone, 'src/a.py', 'a', 'clean range')
    result = d.direct_guard(url)
    assert result.returncode == 4
    assert result.stderr.startswith('DENIED:')
    assert 's3cret-tok' not in result.stdout + result.stderr
    assert 's3cret-tok' not in d.tree_text(d.S) + d.tree_text(d.F)


@pytest.mark.ac('AC-34')
def test_old_local_readers_attempt_no_approval_write_then_user_migrates(factory):
    d = factory(remote='https://bob:s3cret-tok@example.test/org/repo.git', approved=False)
    d.require_unprivileged()
    d.old_lane(workflow_changes=True)
    before = d.approved_record()
    snapshot = d.snapshot_files(d.F)
    d.stage('.github/workflows/ci.yml', 'name: ci\n')
    modes = d.read_only_state()
    try:
        with d.denied_state_writes() as fault:
            commit = d.hooked_git('commit', '-m', 'allowed workflow')
            same = d.direct_guard('https://example.test/org/repo.git')
            other = d.direct_guard('https://example.test/org/other.git')
            assert commit.returncode == 0
            assert same.returncode == 0
            assert other.returncode == 4 and other.stderr.startswith('DENIED:')
            assert d.exists(fault['ready']) is True
            assert d.read(fault['audit']) == ''
            assert d.approved_record() == before
            assert d.snapshot_files(d.F) == snapshot
            for result in [commit, same, other]:
                assert 's3cret-tok' not in result.stdout + result.stderr
    finally:
        d.restore_modes(modes)
    d.run('status')
    after = d.approved_record()
    def normalize(value):
        result = deepcopy(value)
        result['remote_at_approval'] = {
            home: {remote: ['https://example.test/org/repo.git' for _ in urls]
                   for remote, urls in remotes.items()}
            for home, remotes in value['remote_at_approval'].items()}
        return result
    assert after == normalize(before)
    assert 'https://example.test/org/repo.git' in str(after)
