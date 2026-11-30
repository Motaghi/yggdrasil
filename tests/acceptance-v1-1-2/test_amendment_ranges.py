import re

import pytest

from driver import Driver


@pytest.mark.ac('AC-39')
@pytest.mark.parametrize('object_format,width', [('sha256', 64), ('sha1', 40)])
@pytest.mark.parametrize('command', ['show', 'rev-parse', 'diff'])
def test_managed_full_ids_match_named_ref_output(tmp_path, object_format, width, command):
    with Driver(tmp_path) as driver:
        with driver.a11_fixture(object_format) as lane:
            commit, parent, named_ref = lane.readonly_range_given()
            full_argument = parent + '..' + commit if command == 'diff' else commit
            named_argument = parent + '..' + named_ref if command == 'diff' else named_ref
            full_guard, full_result = lane.guarded_readonly_git(command, full_argument)
            named_guard, named_result = lane.guarded_readonly_git(command, named_argument)

            assert full_guard.returncode == 0
            assert named_guard.returncode == 0
            assert full_result is not None and full_result.returncode == 0
            assert named_result is not None and named_result.returncode == 0
            assert named_result.stdout
            assert full_result.stdout == named_result.stdout
            assert re.fullmatch('[0-9a-f]{' + str(width) + '}', commit)
            assert re.fullmatch('[0-9a-f]{' + str(width) + '}', parent)


@pytest.mark.ac('AC-39')
@pytest.mark.parametrize('object_format,width', [('sha256', 64), ('sha1', 40)])
def test_created_branch_envelope_range_keeps_flag_and_format_zero_id(
        tmp_path, object_format, width):
    with Driver(tmp_path) as driver:
        with driver.a11_fixture(object_format) as envelope:
            head, branch, repo = envelope.created_branch_envelope_given()
            items = envelope.morning_go_range_records()

            assert items
            records = [(item, record) for item in items
                       for record in item.get('commit_ranges', [])
                       if record.get('repo') == repo and record.get('branch') == branch]
            assert records
            for item, record in records:
                assert 'created-since-snapshot: ' + branch + ' in ' + repo in item.get('flags', [])
                assert record['range'] == '0' * width + '..' + head
            assert re.fullmatch('[0-9a-f]{' + str(width) + '}', head)
