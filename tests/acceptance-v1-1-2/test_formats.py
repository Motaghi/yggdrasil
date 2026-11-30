import re

import pytest


@pytest.mark.ac('AC-17')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_home_approval_clones_receipt_and_first_push(factory, object_format):
    d = factory(object_format=object_format)
    assert d.approval.returncode == 0
    d.authorised()
    launch = d.launch(steps=d.commit_steps('src/a.py', 'a', 'source') + [d.ready_step()])
    assert launch.returncode == 0
    assert d.launches('pm1tl1')
    assert d.git_text(d.clone, 'rev-parse', '--show-object-format') == object_format
    assert d.step('commit').returncode == 0
    assert d.step('ready').returncode == 0
    commit = d.head()
    assert commit
    assert d.lane_head() == commit
    assert d.hooked_git('push', '-u', 'origin', 'HEAD').returncode == 0
    assert d.git_text(d.T / 'remote-a.git', 'rev-parse',
                      'refs/heads/ygg/alpha-p1/lane/pm1tl1') == commit


@pytest.mark.ac('AC-17')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_ready_for_test_senior_user_clone_is_detached_at_lane_head(factory, object_format):
    d = factory(object_format=object_format)
    head = d.received(ready_for_test=True)
    launch = d.launch('pm1su1', steps=[{'wait': 'inspect-clone'}], settle=False)
    try:
        assert launch.returncode == 0
        assert d.launches('pm1su1')
        assert head
        checkout = d.su_checkout()
        assert d.git_text(checkout, 'rev-parse', '--show-object-format') == object_format
        assert d.git_text(checkout, 'rev-parse', 'HEAD') == head
        assert d.git_result(checkout, 'symbolic-ref', '-q', 'HEAD').returncode != 0
    finally:
        d.control('inspect-clone', 'pm1su1')
        d.wait_exit('pm1su1')


@pytest.mark.ac('AC-35')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_lane_push_deletion_denied_and_synced_given_can_push(factory, object_format):
    d = factory(object_format=object_format)
    d.authorised()
    d.launch(steps=d.commit_steps('src/a.py', 'a', 'source') + [d.ready_step()])
    assert d.hooked_git('push', '-u', 'origin', 'HEAD').returncode == 0
    ref = 'refs/heads/ygg/alpha-p1/lane/pm1tl1'
    before = d.git_text(d.T / 'remote-a.git', 'rev-parse', ref)
    deletion = d.hooked_git('push', 'origin', ':ygg/alpha-p1/lane/pm1tl1')
    assert deletion.returncode != 0
    assert 'DENIED: deletion of ' + ref + ' is denied' in deletion.stderr
    assert before
    assert d.git_text(d.T / 'remote-a.git', 'rev-parse', ref) == before
    main = d.commit_file(d.H, 'main.txt', 'main', 'main advance')
    assert d.sync().returncode == 0
    synced = d.lane_head()
    assert synced
    assert main
    assert d.git_result(d.H, 'merge-base', '--is-ancestor', main, synced).returncode == 0
    assert d.git_text(d.clone, 'rev-parse', 'refs/ygg/given') == synced
    assert d.git_result(d.clone, 'cat-file', '-e', synced + '^{commit}').returncode == 0
    assert d.fast_forward_given(synced).returncode == 0
    assert d.hooked_git('push', 'origin', 'HEAD').returncode == 0
    assert d.git_text(d.T / 'remote-a.git', 'rev-parse', ref) == synced


@pytest.mark.ac('AC-36')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_merge_lane_check_staged_tree_and_land_main(d, object_format):
    with d.a11_fixture(object_format) as m:
        setup = m.recording_setup()
        m.merge_given(check=False, unmerged=True, setup=setup)
        m.staged_tree_hook()
        main = m.ref('main')
        accepted = m.ref('ygg/alpha-p1/lane/pm1tl1')
        merged = m.run('merge', 'lane', 'alpha-p1', '--lane', 'pm1tl1',
                       '--repo', m.repo_a, env={'YGG_NODE': 'pm1'})
        assert merged.returncode == 0
        integration = m.ref('ygg/alpha-p1/_integration')
        assert main and integration and accepted
        assert main != integration
        assert m.git_result(m.repo_a, 'merge-base', '--is-ancestor',
                            accepted, integration).returncode == 0
        result = m.run('merge', 'check', 'alpha-p1')
        record = m.check_record()
        assert result.returncode == 0
        assert 'passed' in result.stdout + result.stderr
        assert record.get('state') == 'passed'
        assert record.get('main') == main
        assert record.get('integration') == integration
        tree = m.git_text(m.repo_a, 'rev-parse', integration + '^{tree}')
        assert tree
        assert m.read(m.root / 'setup-tree').strip() == tree
        assert m.read(m.root / 'hook-tree').strip() == tree
        assert m.setup_runs()
        landed = m.run('merge', 'main', 'alpha-p1',
                       env={'YGG_NODE': None, 'YGG_ACTIVATION': None})
        assert landed.returncode == 0
        assert m.git_text(m.repo_a, 'show', '-s', '--format=%P',
                          'refs/heads/main').split() == [main, integration]


@pytest.mark.ac('AC-36')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_failed_project_check_preserves_main(d, object_format):
    with d.a11_fixture(object_format) as m:
        m.merge_given(check=False, setup=m.recording_setup(code=1))
        m.staged_tree_hook()
        main = m.ref('main')
        result = m.run('merge', 'check', 'alpha-p1')
        assert 'failed' in result.stdout + result.stderr
        assert m.check_record().get('state') == 'failed'
        assert main
        assert m.ref('main') == main


@pytest.mark.ac('AC-37')
@pytest.mark.parametrize('object_format', ['sha256', 'sha1'])
def test_cancel_finish_preview_classifies_files_and_confirm_resets(d, object_format):
    with d.a11_fixture(object_format) as m:
        drop_point = m.interrupted_cancel_given()
        before = m.cancel_snapshot()
        preview = m.run('wp', 'cancel', 'alpha-p1', '--finish', 'pm1tl1')
        assert preview.returncode == 3
        text = preview.stdout + preview.stderr
        assert 'keep.txt' not in text
        assert not re.search(r'(?m)^\s*(?:[-*]\s*)?link(?:\s*:|\s*$)', text)
        assert 'dropped.txt: from the dropped commits' in text
        assert 'local.txt: not in any recorded commit' in text
        code = m.finish_code(preview)
        assert len(code) == 8
        assert m.cancel_snapshot() == before
        confirmed = m.run('wp', 'cancel', 'alpha-p1', '--finish', 'pm1tl1', '--yes', code,
                          env={'YGG_NODE': None, 'YGG_ACTIVATION': None})
        assert confirmed.returncode == 0
        assert drop_point
        assert m.ref('ygg/alpha-p1/lane/pm1tl1') == drop_point
        assert (m.wp() or {}).get('state') == 'cancelled'


@pytest.mark.ac('AC-38')
@pytest.mark.parametrize('object_format,zero_length', [('sha256', 64), ('sha1', 40)])
def test_reference_transaction_new_ref_allows_clean_refuses_jwt(d, object_format, zero_length):
    with d.a11_fixture(object_format) as m:
        m.authorised(build=False)
        clean = m.ref('HEAD', m.lane())
        prefix = 'ey' + 'JhbGciOiJIUzI1NiJ9'
        payload = 'ey' + 'JzdWIiOiIxMjM0NTY3ODkwIn0'
        signature = 'abcdefghijklmnop' + 'qrstuvwxyz0123456789ABCDEF'
        token = '.'.join([prefix, payload, signature])
        m.write(m.lane() / 'auth.json', '{"token": "' + token + '"}\n')
        m.trusted_git(m.lane(), 'add', 'auth.json')
        m.clean_trusted_commit(m.lane())
        control = m.ref('HEAD', m.lane())
        m.trusted_git(m.lane(), 'reset', '--hard', clean)
        m.trusted_git(m.repo_a, 'update-ref', '-d', 'refs/heads/ygg/alpha-p1/lane/pm1tl1')
        zero = '0' * zero_length
        allowed = m.reference_transaction(zero, clean)
        refused = m.reference_transaction(zero, control)
        assert allowed.returncode == 0
        assert refused.returncode != 0


@pytest.mark.ac('AC-38')
@pytest.mark.parametrize('object_format,zero_length', [('sha256', 64), ('sha1', 40)])
def test_reference_transaction_deletion_protects_recorded_acceptance(d, object_format, zero_length):
    with d.a11_fixture(object_format) as m:
        m.authorised(build=False)
        head = m.ref('HEAD', m.lane())
        zero = '0' * zero_length
        assert m.reference_transaction(head, zero).returncode == 0
        m.accepted('WP-1', file='src/a.py')
        head = m.ref('HEAD', m.lane())
        assert m.reference_transaction(head, zero).returncode != 0
        deletion = m.hooked_delete_lane()
        assert deletion.returncode != 0
        assert head
        assert m.ref('ygg/alpha-p1/lane/pm1tl1') == head
