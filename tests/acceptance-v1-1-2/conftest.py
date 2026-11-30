from contextlib import ExitStack
from pathlib import Path
import importlib.util
import json
import os
import uuid

import pytest

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('_v112_driver', HERE / 'driver.py')
_driver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_driver)
Driver = _driver.Driver


def pytest_configure(config):
    config.addinivalue_line('markers', 'ac(*ids): signed v1.1.2 acceptance criteria')


@pytest.fixture
def factory():
    with ExitStack() as stack:
        def create(*, codex=True, approved=True, object_format='sha1', remote=None, old=False):
            d = stack.enter_context(Driver(HERE / '.scratch' / uuid.uuid4().hex))
            d.object_format = object_format
            d.standard(codex=codex, approved=False)
            if remote:
                d.git_result(d.H, 'remote', 'set-url', 'origin', remote)
            if approved:
                if old:
                    with d.old_cli():
                        d.run('pid', 'approve', 'alpha-p1')
                else:
                    d.approval = d.run('pid', 'approve', 'alpha-p1')
            return d
        yield create


@pytest.fixture
def d(factory):
    return factory()


_RESULTS = []
_COLLECTED = []


def pytest_collection_modifyitems(items):
    for item in items:
        if str(HERE) in str(item.path):
            _COLLECTED.append({'nodeid': item.nodeid,
                'acs': [ac for mark in item.iter_markers('ac') for ac in mark.args]})


def pytest_runtest_logreport(report):
    if report.when == 'call' or report.skipped or report.failed:
        _RESULTS.append({'nodeid': report.nodeid, 'when': report.when,
            'outcome': report.outcome,
            'reason': str(report.longrepr) if report.skipped else ''})


def pytest_sessionfinish(session, exitstatus):
    if os.environ.get('ACCEPTANCE_TARGET') == 'stub':
        (HERE / 'stub-run.json').write_text(json.dumps({
            'exitstatus': int(exitstatus), 'collected': _COLLECTED,
            'reports': _RESULTS}, indent=2) + '\n')
