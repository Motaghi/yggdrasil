import json

import pytest


def token_value():
    return 'rt-' + 'abcdefghijklmnopqrstuv'


def jwt_value():
    return 'eyJ' + 'hbGciOiJIUzI1NiJ9' + '.' + 'eyJ' + 'zdWIiOiJleGFtcGxlIn0' + '.' + 'a' * 43


def assert_pattern_cleanup(d, rows, *, required=False):
    patterns = [row['pattern'] for row in rows if 'pattern' in row]
    if required:
        assert patterns
    for item in patterns:
        assert item['exists'] is True
        assert item['mode'] == 0o600
        assert item['parent_mode'] == 0o700
        assert item['owner'] == d.uid()
        assert d.exists(item['path']) is False


@pytest.mark.ac('AC-04', 'AC-05')
def test_inherited_token_commit_and_push_use_private_pattern_file(factory):
    d = factory(approved=False)
    values = d.inherited_lane()
    d.wrapper()
    commit = d.direct_pre_commit()
    assert commit.returncode == 0
    rows = d.observations()
    assert_pattern_cleanup(d, rows, required=True)
    assert all(values[0] not in json.dumps(row['argv']) for row in rows)
    d.git_result(d.clone, 'commit', '-m', 'move inherited line')
    d.clear_observations()
    result = d.direct_guard()
    assert result.returncode == 0
    rows = d.observations()
    assert_pattern_cleanup(d, rows, required=True)
    assert all(values[0] not in json.dumps(row['argv']) for row in rows)


@pytest.mark.ac('AC-04', 'AC-05')
def test_new_jwt_commit_refused_and_pattern_removed(d):
    d.authorised()
    d.made_lane()
    token = jwt_value()
    d.stage('new.txt', token)
    before = d.head()
    d.wrapper()
    result = d.direct_pre_commit()
    assert result.returncode != 0
    assert 'adds a token-shaped string' in result.stderr
    assert d.head() == before
    rows = d.observations()
    assert_pattern_cleanup(d, rows)
    assert all(token not in json.dumps(row['argv']) for row in rows)


@pytest.mark.ac('AC-05')
def test_grep_error_commit_fails_closed_and_cleans_up(factory):
    d = factory(approved=False)
    d.inherited_lane()
    d.wrapper(grep_error=True)
    result = d.direct_pre_commit()
    assert result.returncode != 0
    assert_pattern_cleanup(d, d.observations())


@pytest.mark.ac('AC-29')
@pytest.mark.parametrize('grep_error', [False, True])
def test_direct_push_denial_and_search_error_clean_pattern(factory, grep_error):
    d = factory(approved=False)
    if grep_error:
        d.inherited_lane()
        token = token_value()
        d.git_result(d.clone, 'commit', '-m', 'move inherited')
    else:
        d.run('pid', 'approve', 'alpha-p1')
        d.authorised()
        d.made_lane()
        token = jwt_value()
        d.commit_file(d.clone, 'new.txt', token, 'new token')
    d.wrapper(grep_error=grep_error)
    result = d.direct_guard()
    assert result.returncode == 4
    assert result.stderr.startswith('DENIED:')
    assert token not in result.stdout + result.stderr
    rows = d.observations()
    assert all(token not in json.dumps(row['argv']) for row in rows)
    assert_pattern_cleanup(d, rows)


@pytest.mark.ac('AC-06')
def test_many_inherited_values_read_parent_once(factory):
    samples = []
    for count in [1, 100]:
        d = factory(approved=False)
        d.inherited_lane(count)
        oid = d.git_text(d.clone, 'rev-parse', 'HEAD:auth.json')
        d.wrapper()
        result = d.hooked_git('commit', '-m', 'reorder fields')
        assert result.returncode == 0
        rows = d.observations()
        assert rows
        samples.append((len(rows), d.parent_reads(rows, oid)))
    assert samples[1][0] == samples[0][0]
    assert samples[1][1] <= 1


@pytest.mark.ac('AC-12')
def test_lane_refuses_json_but_allows_yaml_and_dashed_key(d):
    d.authorised()
    d.made_lane()
    value = 'rt_' + 'abcdefghijklmnopqrstuv'
    examples = [('settings.yaml', 'refresh_token: ' + value, True),
        ('keys.txt', 'sk-' + 'abc_def-' + 'a' * 30, True),
        ('auth.json', json.dumps({'refresh_token': value}), False)]
    for name, text, allowed in examples:
        d.stage(name, text)
        result = d.hooked_git('commit', '-m', name)
        if allowed:
            assert result.returncode == 0
        else:
            assert result.returncode != 0
            assert 'adds a token-shaped string' in result.stderr


def assert_workflow_denied(result):
    assert result.returncode != 0
    assert 'DENIED: workflow-change: the pushed range to refs/heads/ygg/alpha-p1/lane/pm1tl1 touches .github/workflows/' in result.stderr


@pytest.mark.ac('AC-15')
def test_recorded_main_workflow_sync_can_push(d):
    d.workflow()
    d.commit_file(d.clone, 'src/a.py', 'a', 'lane source')
    assert d.hooked_git('push', '-u', 'origin', 'HEAD').returncode == 0
    assert d.git_text(d.T / 'remote-a.git', 'rev-parse', 'refs/heads/ygg/alpha-p1/lane/pm1tl1') == d.head()
    assert d.head()


@pytest.mark.ac('AC-15')
def test_lane_workflow_change_then_revert_denied(d):
    d.workflow()
    d.commit_file(d.clone, '.github/workflows/ci.yml', 'name: lane\n', 'lane workflow')
    d.git_result(d.clone, 'revert', '--no-edit', 'HEAD')
    assert_workflow_denied(d.hooked_git('push', '-u', 'origin', 'HEAD'))


@pytest.mark.ac('AC-15')
def test_amended_sync_cannot_hide_extra_workflow(d):
    main = d.workflow()
    d.write(d.clone / '.github/workflows/deploy.yml', 'name: deploy\n')
    d.git_result(d.clone, 'add', '.github/workflows/deploy.yml')
    d.git_result(d.clone, 'commit', '--amend', '--no-edit')
    d.sync_record(d.head(), main)
    assert_workflow_denied(d.hooked_git('push', '-u', 'origin', 'HEAD'))


@pytest.mark.ac('AC-31')
def test_unrecorded_main_merge_denied(d):
    d.workflow(sync=False)
    assert_workflow_denied(d.hooked_git('push', '-u', 'origin', 'HEAD'))


@pytest.mark.ac('AC-31')
def test_recorded_main_no_longer_in_home_denied(d):
    d.workflow()
    previous = d.git_text(d.H, 'rev-parse', 'HEAD^')
    d.reset_home(previous)
    assert_workflow_denied(d.hooked_git('push', '-u', 'origin', 'HEAD'))
