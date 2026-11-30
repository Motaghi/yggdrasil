import re

import pytest


def normalize(text):
    return re.sub(r'\s+', ' ', text.replace('`', '')).lower()


def has_meaning(text, *patterns):
    text = normalize(text)
    return all(re.search(pattern, text) for pattern in patterns)


@pytest.mark.ac('AC-22')
@pytest.mark.parametrize('path', ['docs/security.md', 'docs/configuration.md'])
def test_withheld_variables_documented(d, path):
    text = d.repo_read(path)
    for name in ['YGG_TEST_MODE', 'YGG_NOW', 'YGG_SUPERVISOR_FOR', 'YGG_TEST_CODEX_VERSION',
        'YGG_TEST_PLATFORM', 'YGG_TEST_RELAY_DELAY', 'YGG_TEST_RELAY_HOLD',
        'YGG_TEST_ASSEMBLY_HOLD', 'YGG_TEST_RELAY_SEQ', 'YGG_RELAY', 'YGG_VIA_RELAY',
        'YGG_RELAY_REQUEST', 'YGG_RELAY_SIGN_IN', 'YGG_LINEAR_TOKEN', 'LINEAR_*']:
        assert name in text
    assert has_meaning(text, r'yggdrasil.{0,120}sets? .{0,30}ygg_relay.{0,180}codex builder')


@pytest.mark.ac('AC-23')
def test_security_paragraphs_quarantine_and_token_rules(d):
    text = d.repo_read('docs/security.md')
    # Paragraphs and list items are the signed units. Code blocks are not prose.
    prose = re.sub(r'^```.*?^```\s*$', '', text, flags=re.M | re.S)
    pieces = re.split(r'\n\s*\n|\n(?=\s*(?:[-*+] |\d+\. ))', prose)
    assert all(len(piece.split()) <= 150 for piece in pieces)
    assert '<state root>/output/<activation>/stdout.log' in text
    assert 'stderr.log' in text
    quarantine = re.search(r'^#{1,6}[^\n]*quarantin[^\n]*\n(.*?)(?=^#{1,6} |\Z)', text, re.M | re.S | re.I)
    assert quarantine
    numbered = re.findall(r'^\s*\d+\.\s+(.*(?:\n(?!\s*\d+\. |#{1,6} ).*)*)', quarantine.group(1), re.M)
    assert numbered
    assert re.search(r'resume', numbered[-1], re.I)
    assert has_meaning(text, r'(build|construct|assembl|join).{0,120}parts|parts.{0,120}(build|construct|assembl|join)',
        r'(sample|example).{0,100}token|token.{0,100}(sample|example)',
        r'64\s*kib', r'(longer|larger|over|exceed).{0,180}(newly added|new token|newly introduced)')
    for form in ['JSON', 'YAML', 'env', 'log']:
        assert re.search(r'redact.{0,300}' + form + r'|' + form + r'.{0,300}redact', text, re.I | re.S)
    assert has_meaning(text, r'lane.{0,200}(only.{0,80}json|json.{0,80}only)')
    assert 'neither redacted nor refused' not in text


@pytest.mark.ac('AC-24')
def test_install_pin_relative_anchors_and_frozen_suite_readme(d):
    assert 'npm install -g @openai/codex@0.170.0' in d.repo_read('docs/launchers.md')
    assert d.markdown_links() == []
    assert 'README.md' in d.repo_names('tests/acceptance-v1-1-codex')


@pytest.mark.ac('AC-25')
def test_internal_labels_removed_from_comments_names_and_claim(d):
    # Integration file observation is required by this example; no implementation imports.
    assert d.internal_labels() == []
    assert 'written independently from the signed specification' not in d.repo_read('docs/contributing.md')


@pytest.mark.ac('AC-26')
def test_security_stale_claims_sync_and_legacy_boxes(d):
    text = d.repo_read('docs/security.md')
    assert 'nothing yet tests that it ignores project settings' not in text
    assert has_meaning(text, r'\.github/workflows/', r'ygg lane sync',
        r'(do not|don.t|does not|doesn.t).{0,60}count|exclud|ignor.{0,100}main')
    assert has_meaning(text, r'new boxes|new.{0,60}(box|clone)',
        r'(approved remote|remote url).{0,150}without credentials|credential.free|credentials.{0,80}stripp',
        r'before v?1\.1\.2|older.{0,80}(box|clone)', r'(may|can|still).{0,120}credential')
    assert 'git config --file <box>/checkout/.git/config remote.origin.url' in text


@pytest.mark.ac('AC-26')
@pytest.mark.parametrize('path', ['docs/security.md', 'docs/configuration.md',
    'docs/launchers.md', 'docs/getting-started.md'])
def test_signin_docs_describe_eligibility_provider_exceptions_and_sources(d, path):
    text = d.repo_read(path)
    # These four documents describe Codex sign-in in the supplied public references.
    assert has_meaning(text, r'eligible', r'default.{0,80}provider',
        r'(supported|probed).{0,100}(platform|macos)|macos.{0,100}0\.170\.0')
    assert 'base_url' in text
    for name in ['CODEX_API_KEY', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN',
                 'env_key', 'env_http_headers', 'agent_env_passthrough', 'launch_env']:
        assert name in text
    assert has_meaning(text, r'(no|neither|without|never).{0,100}(shared login|login links)|(?:shared login|login links).{0,100}(no|neither|without|never)',
        r'(except|unless|own).{0,200}(env_key|env_http_headers)|(?:env_key|env_http_headers).{0,200}(except|unless|own)',
        r'(ordinary|normal|standard).{0,60}allowlist')


@pytest.mark.ac('AC-26')
def test_auth_only_eligibility_limit_documented(d):
    text = d.repo_read('docs/configuration.md')
    assert has_meaning(text, r'auth.only.{0,150}eligible|eligible.{0,150}auth.only',
        r'(eligib|entries|contents).{0,200}(does not|doesn.t|cannot|can.t|no proof).{0,160}(program|created|made|provenance)')
