import pytest


def assert_no_login(d, node='pm1tl1'):
    record = d.signin_snapshot(node)
    assert record.get('auth.json', {}).get('exists') is False
    assert record.get('auth.lock', {}).get('exists') is False


def assert_login_links(d, node='pm1tl1'):
    record = d.signin_snapshot(node)
    for name in ['auth.json', 'auth.lock']:
        assert record.get(name, {}).get('target') == str(d.L / name)


@pytest.mark.ac('AC-08')
def test_foreign_login_status_and_logout_refused(d):
    d.signin_setup()
    d.foreign_login()
    before = d.signin_calls()
    result = d.run('codex', 'status')
    assert result.returncode == 3
    assert result.stderr.startswith('REFUSED:')
    assert str(d.L) in result.stderr
    assert 'not an eligible Yggdrasil Codex login folder' in result.stderr
    assert d.signin_calls() == before
    result = d.run('codex', 'logout')
    assert result.returncode == 3
    assert result.stderr.startswith('REFUSED:')
    assert d.exists(d.L / 'auth.json') is True
    assert d.exists(d.L / '.ygg-sign-in.lock') is False


@pytest.mark.ac('AC-08')
@pytest.mark.parametrize('kind', ['auth_only', 'login', 'refreshed'])
def test_eligible_folder_status_and_logout_run_codex(d, kind):
    d.signin_setup()
    if kind == 'auth_only':
        d.plant_login(auth='{}')
    else:
        d.login()
        if kind == 'refreshed':
            d.refresh_locks()
    d.run('codex', 'status')
    d.run('codex', 'logout')
    calls = d.signin_calls()
    assert any(r['argv'] == ['login', 'status'] for r in calls)
    assert any(r['argv'] == ['logout'] for r in calls)


@pytest.mark.ac('AC-09')
def test_foreign_login_builder_has_no_links(d):
    d.signin_setup()
    d.foreign_login()
    with d.running_signin():
        assert_no_login(d)
        assert d.exists(d.L / 'auth.lock') is False
        doctor = d.run('doctor')
        assert str(d.L) in doctor.stdout + doctor.stderr
        assert 'not eligible' in doctor.stdout + doctor.stderr or 'not an eligible' in doctor.stdout + doctor.stderr


@pytest.mark.ac('AC-09')
def test_refreshed_login_builder_has_shared_links(d):
    d.signin_setup()
    d.login()
    d.refresh_locks()
    with d.running_signin():
        assert_login_links(d)


@pytest.mark.ac('AC-09')
def test_linked_refresh_lock_refused_and_not_linked(d):
    d.signin_setup()
    d.login()
    d.write(d.T / 'other-lock', '')
    d.symlink(d.L / 'auth.json.lock', d.T / 'other-lock')
    status = d.run('codex', 'status')
    assert status.returncode == 3
    assert status.stderr.startswith('REFUSED:')
    with d.running_signin():
        assert_no_login(d)


@pytest.mark.ac('AC-10')
@pytest.mark.parametrize('provider,kept', [('hub', 'HUB_KEY'), ('openai', 'OPENAI_API_KEY')])
def test_custom_builder_only_provider_key(d, provider, kept):
    d.signin_setup()
    d.login()
    d.provider(provider)
    with d.running_signin() as record:
        env = record.get('env', {})
        assert kept in env
        assert not ({'CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'} - {kept}) & env.keys()
        assert_no_login(d)


@pytest.mark.ac('AC-10')
def test_default_builder_keeps_api_key_and_login_links(d):
    d.signin_setup()
    d.login()
    d.env['CODEX_API_KEY'] = 'k-1'
    with d.running_signin() as record:
        assert record.get('env', {}).get('CODEX_API_KEY') == 'k-1'
        assert_login_links(d)


@pytest.mark.ac('AC-30')
@pytest.mark.parametrize('provider,kept', [('header', 'OPENAI_API_KEY'), ('keyless', None)])
def test_header_only_and_keyless_builder(d, provider, kept):
    d.signin_setup()
    d.login()
    d.provider(provider)
    with d.running_signin() as record:
        assert record
        env = record.get('env', {})
        if kept:
            assert kept in env
        assert not ({'CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'} - {kept}) & env.keys()
        assert_no_login(d)


@pytest.mark.ac('AC-11')
@pytest.mark.parametrize('provider,kept', [('hub', 'HUB_KEY'),
    ('header', 'OPENAI_API_KEY'), ('hub_header', 'HUB_HEADER')])
def test_custom_reviewer_only_provider_key_or_header(d, provider, kept):
    d.require_macos_codex()
    d.signin_setup()
    d.login()
    d.provider(provider)
    d.signin_review_given()
    d.signin_agent('pm1rv1', running=True)
    try:
        d.ticks_until(lambda: bool(d.signin_snapshot('pm1rv1')))
        env = d.launch_record('pm1rv1').get('env', {})
        assert kept in env
        assert not ({'CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'} - {kept}) & env.keys()
        assert_no_login(d, 'pm1rv1')
    finally:
        d.stop_reviewer('pm1rv1')
        d.wait_exit('pm1rv1')


@pytest.mark.ac('AC-33')
def test_keyless_reviewer_has_no_signin_values(d):
    d.require_macos_codex()
    d.signin_setup()
    d.login()
    d.provider('keyless')
    d.signin_review_given()
    d.signin_agent('pm1rv1', running=True)
    try:
        d.ticks_until(lambda: bool(d.signin_snapshot('pm1rv1')))
        record = d.launch_record('pm1rv1')
        assert record
        assert not {'CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'} & record.get('env', {}).keys()
        assert_no_login(d, 'pm1rv1')
    finally:
        d.stop_reviewer('pm1rv1')
        d.wait_exit('pm1rv1')


@pytest.mark.ac('AC-13')
@pytest.mark.parametrize('login,route', [(False, 'api key'), (True, 'yggdrasil login')])
def test_relay_doctor_reports_conductor_signin(d, login, route):
    d.signin_setup()
    if login:
        d.login()
    else:
        d.env['CODEX_API_KEY'] = 'k-1'
    d.signin_relay_wrapper()
    d.signin_launch(steps=[{'id': 'doctor', 'run': ['ygg', 'doctor', '--json']}])
    result = d.step('doctor')
    assert d.result_json(result).get('codex_sign_in', {}).get('route') == route
    assert 'k-1' not in result.stdout + result.stderr


@pytest.mark.ac('AC-14')
@pytest.mark.parametrize('platform,expected', [
    ('linux', "ygg: Codex's shared sign-in is not probed on linux; use a model provider with its own key"),
    ('darwin', 'ygg: this Codex version is not probed for the shared sign-in')])
def test_status_unprobed_platform_and_version(d, platform, expected):
    d.signin_setup()
    d.login()
    d.env.update(YGG_TEST_PLATFORM=platform, YGG_TEST_CODEX_VERSION='codex-cli 0.171.0')
    assert expected in d.run('codex', 'status').stderr


@pytest.mark.ac('AC-14')
def test_linux_reviewer_status_names_platform(d):
    d.signin_setup()
    d.signin_review_given()
    d.env.update(YGG_TEST_PLATFORM='linux', YGG_TEST_CODEX_VERSION='codex-cli 0.171.0')
    d.signin_review_ticks()
    assert "unprobed: no shared sign-in; Codex's shared sign-in is not probed on linux; use a model provider with its own key" in d.run('status').stdout


@pytest.mark.ac('AC-22')
def test_claude_environment_withholds_controls_and_tracker_credentials(factory):
    d = factory(codex=False)
    d.env.update(YGG_TEST_CODEX_VERSION='codex-cli 0.170.0', YGG_TEST_PLATFORM='darwin',
                 YGG_LINEAR_TOKEN='lt-1', LINEAR_API_KEY='la-1', YGG_EXTRA='1')
    d.launch(binary='claude')
    env = d.launch_record().get('env', {})
    assert 'YGG_EXTRA' in env
    assert not {'YGG_TEST_MODE', 'YGG_NOW', 'YGG_TEST_CODEX_VERSION', 'YGG_TEST_PLATFORM',
                'YGG_LINEAR_TOKEN', 'LINEAR_API_KEY'} & env.keys()
