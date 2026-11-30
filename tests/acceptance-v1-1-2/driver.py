"""CLI, repository, fake-session and filesystem boundaries for the signed suite."""
from contextlib import contextmanager
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tokenize
import io

import pytest
_stub_spec = importlib.util.spec_from_file_location('_v112_stub', Path(__file__).with_name('stub.py'))
stub = importlib.util.module_from_spec(_stub_spec)
_stub_spec.loader.exec_module(stub)

_previous_stub = sys.modules.get('stub')
sys.modules['stub'] = stub
_spec = importlib.util.spec_from_file_location('_v112_frozen_codex_driver',
    Path(__file__).parent.parent / 'acceptance-v1-1-codex/driver.py')
_frozen = importlib.util.module_from_spec(_spec)
try:
    _spec.loader.exec_module(_frozen)
finally:
    if _previous_stub is None:
        sys.modules.pop('stub', None)
    else:
        sys.modules['stub'] = _previous_stub
LANE = 'refs/heads/ygg/alpha-p1/lane/pm1tl1'


class Driver(_frozen.CodexDriver):
    object_format = 'sha1'

    def __init__(self, root):
        self.approval = None
        super().__init__(root)
        self.repository_root = Path(os.environ.get('YGG_REPO_ROOT',
            str(Path(__file__).resolve().parents[2])))

    def _prepare(self):
        super()._prepare()
        if self.is_stub:
            return stub.nothing()
        # Record exact fake process ids for cleanup without group-wide signals.
        for name in ['codex', 'claude']:
            path = self.root / 'bin' / name
            source = self.read(path)
            source = source.replace('record = {"binary": binary,',
                'record = {"pid": os.getpid(), "binary": binary,')
            self.write(path, source)

    def _repo(self, path):
        if self.is_stub:
            return stub.nothing()
        self.mkdir(path)
        self.git_result(path, 'init', '--object-format=' + self.object_format, '-b', 'main')
        self.git_result(path, 'config', 'user.name', 'acceptance')
        self.git_result(path, 'config', 'user.email', 'acceptance@example.invalid')
        self.git_result(path, 'commit', '--allow-empty', '-m', 'fixture')

    def _git(self, directory, *args):
        # The core fixture's bare remote must have the same format as its home.
        if args[:2] == ('init', '--bare'):
            args = (*args, '--object-format=' + self.object_format)
        return self.git_result(directory, *args)

    def cleanup_processes(self):
        if self.is_stub:
            return stub.nothing()
        pids = set()
        for receipt in self.files(self.S / 'activations'):
            data = self.json_file(receipt) or {}
            if isinstance(data, dict) and isinstance(data.get('pid'), int) and not data.get('exited_at'):
                pids.add(data['pid'])
        calls = self.calls()
        finished = {r.get('pid') for r in calls if r.get('event') == 'exit'}
        pids.update(r['pid'] for r in calls if r.get('event') == 'launch'
                    and r.get('binary') in {'codex', 'claude'}
                    and isinstance(r.get('pid'), int) and r['pid'] not in finished)
        for process in self.processes:
            if process.poll() is None:
                pids.add(process.pid)
        for pid in pids:
            if pid > 1:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for process in self.processes:
            process.wait(timeout=10)

    def send_body(self, body, kind='note', *, caller='user', old=False):
        path = self.T / 'notes.md'
        self.write(path, body)
        argv = ['send', '--from', 'pm1', '--to', 'pm1tl1', '--kind', kind,
                '--body-file', str(path)]
        if old:
            with self.old_cli():
                return self.run(*argv)
        if caller == 'user':
            return self.run(*argv)
        if caller == 'claude':
            self.launch('pm1', binary='claude', steps=[{'id': 'send', 'run': ['ygg', *argv]}])
        else:
            self.launch('pm1', steps=[{'id': 'send', 'run': ['ygg', *argv]}])
        return self.step('send', 'pm1')

    def inbox_text(self):
        return self.run('inbox', 'pm1tl1').stdout

    def clean_inbox(self):
        self.authorised()

    def tree_text(self, directory):
        if self.is_stub:
            return stub.text()
        return '\n'.join(self.read(p) for p in self.files(directory))

    def gitlink(self, name):
        self.made_lane()
        self.git_result(self.clone, 'update-index', '--add', '--cacheinfo',
            '160000,' + self.head() + ',' + name)

    def hooked_git(self, *args):
        if self.is_stub:
            return stub.run()
        env = self.managed_env()
        return subprocess.run(['git', '-C', str(self.clone), *map(str, args)],
            env=env, capture_output=True, text=True, timeout=60, check=False)

    def direct_pre_commit(self):
        if self.is_stub:
            return stub.run()
        return self.run('lane-check', 'pre-commit', cwd=self.clone, env=self.managed_env())

    def managed_env(self):
        env = self.env.copy()
        env.update(self.launch_record().get('env', {}))
        env['PATH'] = self.env['PATH']
        return env

    def inherited_lane(self, count=1):
        # Signed fixture note: parent is on main before approval, hence in lane history.
        value = 'rt-' + 'abcdefghijklmnopqrstuv'
        values = [value] if count == 1 else [value + str(i) for i in range(count)]
        content = {'metadata': 'fixture', **{str(i): {'refresh_token': token} for i, token in enumerate(values)}}
        self.commit_file(self.H, 'auth.json', json.dumps(content, indent=2), 'parent')
        self.run('pid', 'approve', 'alpha-p1')
        self.authorised()
        self.made_lane()
        content = dict(reversed(list(content.items())))
        self.write(self.clone / 'auth.json', '\n' + json.dumps(content, indent=4) + '\n')
        self.git_result(self.clone, 'add', 'auth.json')
        return values

    def stage(self, name, text):
        self.write(self.clone / name, text)
        return self.git_result(self.clone, 'add', '--', name)

    def wrapper(self, *, grep_error=False):
        if self.is_stub:
            return stub.nothing()
        real = shutil.which('git', path=self.env['PATH'])
        self.argv_log = self.T / 'git-argv.jsonl'
        program = '''import json, os, stat, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
row = {'argv': args}
if 'grep' in args and '-f' in args:
    p = Path(args[args.index('-f') + 1])
    info, parent = p.stat(), p.parent.stat()
    row['pattern'] = {'path': str(p), 'mode': stat.S_IMODE(info.st_mode),
        'parent_mode': stat.S_IMODE(parent.st_mode), 'owner': parent.st_uid,
        'exists': p.exists()}
with open(LOG, 'a') as out:
    out.write(json.dumps(row) + '\\n')
if GREP_ERROR and 'grep' in args:
    sys.exit(2)
os.execv(REAL, [REAL, *args])
'''
        program = program.replace('LOG', repr(str(self.argv_log))).replace('GREP_ERROR', repr(grep_error)).replace('REAL', repr(real))
        directory = self.T / 'git-wrapper'
        self.write(directory / 'git', '#!' + sys.executable + '\n' + program)
        self.chmod(directory / 'git', 0o755)
        self.env['PATH'] = str(directory) + os.pathsep + self.env['PATH']

    def observations(self):
        if self.is_stub:
            return stub.entries()
        return [json.loads(line) for line in self.read(self.argv_log).splitlines() if line]

    def clear_observations(self):
        if not self.is_stub:
            self.write(self.argv_log, '')
        else:
            stub.nothing()

    def uid(self):
        return stub.nothing() if self.is_stub else os.getuid()

    def direct_guard(self, url=None, *, remote_sha=None):
        if self.is_stub:
            return stub.run()
        head = self.head()
        zero = '0' * len(head)
        line = f'{LANE} {head} {LANE} {remote_sha or zero}\n'
        return self.run('push-guard', str(self.clone), 'origin',
            url or str(self.T / 'remote-a.git'), stdin=line, env=self.managed_env())

    def parent_reads(self, observations, oid):
        return sum('cat-file' in row['argv'] and any(oid in a for a in row['argv'])
                   or any(a.endswith(':auth.json') and 'show' in row['argv'] for a in row['argv'])
                   for row in observations)

    @contextmanager
    def old_cli(self):
        executable = os.environ.get('YGG_V111_BIN')
        if not executable or not Path(executable).is_file():
            pytest.skip('Requires YGG_V111_BIN pointing to installed v1.1.1; old-state row did not run')
        if self.is_stub:
            yield stub.nothing()
            return
        previous = self.cli
        wrapper = self.T / 'bin/ygg'
        try:
            self.cli = executable
            self.executable(wrapper, 'exec ' + shlex.quote(self.cli) + ' "$@"\n')
            yield
        finally:
            self.cli = previous
            self.executable(wrapper, 'exec ' + shlex.quote(self.cli) + ' "$@"\n')

    def approved_record(self):
        if self.is_stub:
            return stub.snapshot()
        matches = [p for p in self.files(self.F) if p.name == 'pid-approved.json' and 'alpha-p1' in str(p)]
        if len(matches) != 1:
            raise AssertionError('Expected one alpha-p1 approval record at public tracker boundary')
        return self.json_file(matches[0])

    def signin_setup(self):
        self.signin_boundary()
        self.env['YGG_TEST_CODEX_VERSION'] = 'codex-cli 0.170.0'
        self.env['YGG_TEST_PLATFORM'] = 'darwin'

    def login(self):
        self.signin_answer(['login', '--device-auth'], auth='{"tokens":{"refresh_token":"r1"}}')
        return self.run('codex', 'login', '--device-auth')

    def foreign_login(self):
        self.plant_login(auth='{}')
        self.write(self.L / 'config.toml', 'model = "o9"\n')

    def refresh_locks(self):
        for name in ['auth.lock', 'auth.json.lock', '.ygg-sign-in.lock']:
            self.write(self.L / name, '')
            self.chmod(self.L / name, 0o600)

    def provider(self, mode):
        source = self.T / 'codex-home'
        self.env['CODEX_HOME'] = str(source)
        suffix = {'hub': 'env_key = "HUB_KEY"\n',
            'openai': 'env_key = "OPENAI_API_KEY"\n',
            'header': 'env_http_headers = { Authorization = "OPENAI_API_KEY" }\n',
            'hub_header': 'env_http_headers = { X-Hub-Key = "HUB_HEADER" }\n',
            'keyless': ''}[mode]
        self.write(source / 'config.toml', 'model_provider = "hub"\n[model_providers.hub]\n'
            'name = "hub"\nbase_url = "http://127.0.0.1:18080/v1"\n' + suffix)
        self.env.update(HUB_KEY='h-1', HUB_HEADER='hh-1', CODEX_API_KEY='k-1',
                        OPENAI_API_KEY='o-1', CODEX_ACCESS_TOKEN='c-1')
        self.config(agent_env_passthrough=['HUB_KEY', 'CODEX_ACCESS_TOKEN', 'HUB_HEADER'])

    def stop_reviewer(self, node='pm1rv1'):
        self.write(self.root / 'fake-control' / node / self.activation(node) / 'exit', '')

    @contextmanager
    def running_signin(self, node='pm1tl1'):
        self.signin_launch(node, running=True)
        try:
            yield self.launch_record(node)
        finally:
            self.control('exit', node)
            self.wait_exit(node)

    def require_macos_codex(self):
        if self.is_stub:
            pytest.skip('Requires macOS with real codex-cli 0.170.0; real CLI is never invoked under stub')
        if sys.platform != 'darwin':
            pytest.skip('Requires macOS with codex-cli 0.170.0')
        binary = shutil.which('codex')
        if not binary:
            pytest.skip('Requires codex-cli 0.170.0 on PATH')
        version = subprocess.run([binary, '--version'], capture_output=True,
            text=True, timeout=10, check=False)
        if version.returncode or version.stdout.strip() != 'codex-cli 0.170.0':
            pytest.skip('Requires codex-cli 0.170.0; installed CLI does not match')
        self.real_codex = binary

    def require_unprivileged(self):
        if os.geteuid() == 0:
            pytest.skip('Requires non-root mode-000 / read-only permission checks')

    def repo_read(self, relative):
        return self.read(self.repository_root / relative)

    def repo_exists(self, relative):
        return self.exists(self.repository_root / relative)

    def repo_names(self, relative):
        return self.names(self.repository_root / relative)

    def reprobe(self, *args):
        if self.is_stub:
            return stub.run()
        environment = self.env.copy()
        if hasattr(self, 'real_codex'):
            environment['PATH'] = str(Path(self.real_codex).parent) + os.pathsep + environment['PATH']
            environment['YGG_CODEX_BIN'] = self.real_codex
        return subprocess.run([str(self.repository_root / 'scripts/codex-reprobe'), *map(str, args)],
            cwd=self.cwd, env=environment, capture_output=True, text=True, timeout=180, check=False)

    def use_recording_codex(self):
        self.fake_options.setdefault('codex', {}).update(stdout='')
        self.fakes()

    def workflow(self, *, sync=True):
        self.authorised()
        self.made_lane()
        main = self.commit_file(self.H, '.github/workflows/ci.yml', 'name: ci\n', 'main workflow')
        if sync:
            self.sync()
            self.git_result(self.clone, 'merge', '--ff-only', 'refs/ygg/given')
        else:
            self.git_result(self.clone, 'fetch', str(self.H), 'main')
            self.git_result(self.clone, 'merge', '--no-ff', '--no-edit', 'FETCH_HEAD')
        return main

    def sync_record(self, merge, main):
        path = self.safety / 'lanes/alpha-p1.json'
        data = self.json_file(path) or {'syncs': {}, 'drops': {}, 'creations': {}}
        data.setdefault('syncs', {})[merge] = {'lane': 'pm1tl1', 'main': main, 'at': '2026-11-19T12:00:00Z'}
        self.write(path, json.dumps(data))

    def reset_home(self, sha):
        self.git_result(self.H, 'reset', '--hard', sha)

    def snapshot_state_tracker(self):
        return (self.snapshot_files(self.S), self.snapshot_files(self.F))

    def profile_unreadable(self):
        path = Path(self.env['YGG_PROFILE'])
        self.chmod(path, 0)
        if not self.is_stub:
            self.permission_paths.append((path, 0o644))
        return path

    def no_config(self):
        self.env.pop('YGG_CONFIG', None)
        self.remove(self.config_path)
        self.remove(self.cwd / 'yggdrasil.yaml')

    def markdown_links(self):
        if self.is_stub:
            return stub.entries()
        from html import unescape
        from urllib.parse import unquote
        result = self.git_result(self.repository_root, 'ls-files', '*.md')
        if result.returncode:
            raise AssertionError('Could not enumerate tracked Markdown files')
        problems = []
        for relative in result.stdout.splitlines():
            origin = self.repository_root / relative
            text = self.read(origin)
            # Ignore fenced examples while retaining links in normal prose and lists.
            text = re.sub(r'^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$', '', text, flags=re.M | re.S)
            addresses = [m[0] or m[1] for m in re.findall(
                r'\]\(\s*(?:<([^>]+)>|([^\s)]+))', text)]
            addresses += [m[0] or m[1] for m in re.findall(
                r'^\s{0,3}\[[^]\n]+\]:\s*(?:<([^>]+)>|(\S+))', text, re.M)]
            for address in addresses:
                if '#' not in address or re.match(r'[a-zA-Z][a-zA-Z0-9+.-]*:|//', address):
                    continue
                filename, anchor = address.split('#', 1)
                target = origin.parent / unquote(filename.split('?', 1)[0]) if filename else origin
                if not self.exists(target):
                    problems.append((relative, address, 'missing file'))
                    continue
                target_text = self.read(target)
                anchors = set(re.findall(r'<a\s+(?:[^>]*?\s)?id=["\x27]([^"\x27]+)', target_text))
                headings = re.findall(r'^\s{0,3}#{1,6}\s+(.+?)\s*#*$', target_text, re.M)
                headings += re.findall(r'^([^\n]+)\n(?:={2,}|-{2,})\s*$', target_text, re.M)
                used = set()
                for heading in headings:
                    heading = re.sub(r'\[([^]]+)\]\([^)]+\)', r'\1', heading)
                    heading = unescape(re.sub(r'<[^>]+>', '', heading)).lower()
                    slug = re.sub(r'[^\w\- ]', '', heading).replace(' ', '-')
                    candidate, n = slug, 0
                    while candidate in used:
                        n += 1
                        candidate = slug + '-' + str(n)
                    used.add(candidate)
                    anchors.add(candidate)
                if unquote(anchor) not in anchors:
                    problems.append((relative, address, 'missing anchor'))
        return problems

    def internal_labels(self):
        if self.is_stub:
            return stub.entries()
        pattern = re.compile(r'\bSol\b|pilot 2|ruling \d+|invariant T|round \d+|CB-\d+', re.I)
        matches = []
        for path in self.files(self.repository_root / 'src'):
            if path.suffix != '.py':
                continue
            text = self.read(path)
            chunks = [(t.start[0], t.string) for t in tokenize.generate_tokens(io.StringIO(text).readline)
                      if t.type == tokenize.COMMENT]
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    doc = ast.get_docstring(node, clean=False)
                    if doc is not None:
                        chunks.append((getattr(node, 'lineno', 1), doc))
            matches.extend((str(path.relative_to(self.repository_root)), line)
                           for line, text in chunks if pattern.search(text))
        for path in self.files(self.repository_root / 'tests/unit'):
            if re.search(r'round|review_r|pilot|invariant_t', path.name, re.I):
                matches.append((str(path.relative_to(self.repository_root)), 'filename'))
        return matches

    @contextmanager
    def denied_state_writes(self):
        # Boundary fault injection: a fresh CLI interpreter rejects and records writes.
        # No Yggdrasil module is imported by the audit hook.
        if self.is_stub:
            yield stub.nothing()
            return
        directory = self.T / 'write-fault'
        audit = directory / 'attempts.jsonl'
        ready = directory / 'ready'
        source = '''import json, os, sys
from pathlib import Path
ROOTS = ROOT_VALUE
AUDIT = AUDIT_VALUE
Path(READY_VALUE).write_text('installed')
def protected(path):
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    p = os.path.abspath(os.fsdecode(path))
    return any(p == r or p.startswith(r + os.sep) for r in ROOTS)
def hook(event, args):
    paths = []
    if event == 'open':
        name, mode, flags = args
        if (mode and any(c in mode for c in 'wax+')) or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            paths = [name]
    elif event in ('os.rename', 'os.replace', 'os.link', 'os.symlink'):
        paths = list(args[:2])
    elif event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.chown', 'os.truncate'):
        paths = [args[0]]
    if any(protected(p) for p in paths):
        with open(AUDIT, 'a') as out:
            out.write(json.dumps({'event': event}) + '\\n')
        raise PermissionError('acceptance denied-write fault')
sys.addaudithook(hook)
'''
        source = source.replace('ROOT_VALUE', repr([str(self.S), str(self.F)]))
        source = source.replace('AUDIT_VALUE', repr(str(audit))).replace('READY_VALUE', repr(str(ready)))
        self.write(directory / 'sitecustomize.py', source)
        previous = self.env.get('PYTHONPATH')
        self.env['PYTHONPATH'] = str(directory)
        try:
            yield {'ready': ready, 'audit': audit}
        finally:
            if previous is None:
                self.env.pop('PYTHONPATH', None)
            else:
                self.env['PYTHONPATH'] = previous

    def read_only_state(self):
        if self.is_stub:
            return stub.nothing()
        paths = []
        for root in [self.S, self.F]:
            for path in [*root.rglob('*'), root]:
                if path.is_symlink():
                    continue
                paths.append((path, stat.S_IMODE(path.stat().st_mode)))
                path.chmod(0o555 if path.is_dir() else 0o444)
        return paths

    def restore_modes(self, paths):
        if self.is_stub:
            return stub.nothing()
        for path, mode in reversed(paths):
            path.chmod(mode)

    def old_lane(self, *, workflow_changes=False):
        with self.old_cli():
            if workflow_changes:
                self.pid(models={'model': 'gpt-6.1-sol', 'effort': 'high'},
                    repos=[{'path': str(self.H), 'github': 'example/repo-a', 'workflow_changes': True}])
                self.run('pid', 'approve', 'alpha-p1')
            self.authorised()
            self.made_lane()

    def su_checkout(self):
        node = 'pm1su1'
        return self.H / '.ygg-worktrees/alpha-p1/test' / (node + '.' + self.activation(node)) / 'checkout'

    def unreadable_config(self, source):
        self.cwd = self.T / ('fresh-config-' + source)
        self.mkdir(self.cwd)
        self.env.pop('YGG_NODE', None)
        self.env.pop('YGG_ACTIVATION', None)
        self.env.pop('YGG_CONFIG', None)
        self.env['HOME'] = str(self.T / ('config-home-' + source))
        self.mkdir(Path(self.env['HOME']))
        paths = {'explicit': self.T / 'explicit.yaml',
                 'local': self.cwd / 'yggdrasil.yaml',
                 'home': Path(self.env['HOME']) / '.config/yggdrasil/config.yaml'}
        path = paths[source]
        self.write(path, 'tracker: files\n')
        self.chmod(path, 0)
        if not self.is_stub:
            self.permission_paths.append((path, 0o644))
        if source == 'explicit':
            self.env['YGG_CONFIG'] = str(path)
        return path

    @contextmanager
    def a11_fixture(self, object_format='sha1'):
        with AmendmentA11(self.T / ('a11-' + object_format)) as fixture:
            fixture.object_format = object_format
            fixture.core_tree()
            fixture.fakes()
            yield fixture

    def fast_forward_given(self, head):
        return self.git_result(self.clone, 'merge', '--ff-only', head)


# Load only the supplied frozen fixture drivers. Their CLI and filesystem calls
# remain in this driver layer, and every stub boundary uses our empty stub.py.
def _load_a11():
    names = ['driver', 'driver_a9', 'driver_a10', 'driver_a11', 'stub', 'stub_a9', 'stub_a10', 'stub_a11']
    previous = {name: sys.modules.get(name) for name in names}
    try:
        sys.modules['driver'] = _frozen._core
        for name in ['stub', 'stub_a9', 'stub_a10', 'stub_a11']:
            sys.modules[name] = stub
        for suffix in ['a9', 'a10', 'a11']:
            name = 'driver_' + suffix
            path = Path(__file__).parent.parent / ('acceptance-' + suffix) / (name + '.py')
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        return module
    finally:
        for name in names:
            if previous.get(name) is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous[name]


_a11 = _load_a11()


class AmendmentA11(_a11.DriverA11):
    object_format = 'sha1'
    _repo = Driver._repo
    _git = Driver._git
    git_result = _frozen.CodexDriver.git_result
    git_text = _frozen.CodexDriver.git_text
    mkdir = _frozen.CodexDriver.mkdir
    symlink = _frozen.CodexDriver.symlink
    until = _frozen.CodexDriver.until

    def __exit__(self, *args):
        try:
            super().__exit__(*args)
        finally:
            if not self.is_stub:
                shutil.rmtree(self.root, ignore_errors=True)

    @property
    def check_path(self):
        return self.state / 'merge-checks/alpha-p1.json'

    def check_record(self):
        return self.json_file(self.check_path) or {}

    def erase_check_record(self):
        self.remove(self.check_path)

    def recording_setup(self, *, held=False, code=0):
        script = self.root / 'setup-command'
        marker = shlex.quote(str(self.root / 'setup-runs'))
        release = shlex.quote(str(self.root / 'setup-release'))
        tree = shlex.quote(str(self.root / 'setup-tree'))
        body = 'printf "run\\n" >> ' + marker + '\ngit write-tree > ' + tree + '\n'
        if held:
            body += 'while ! test -e ' + release + '; do sleep 0.02; done\n'
        self.executable(script, body + 'exit ' + str(code) + '\n')
        return [str(script)]

    def setup_runs(self):
        return self.read(self.root / 'setup-runs').splitlines()

    def release_setup(self):
        self.write(self.root / 'setup-release', 'release\n')

    def wait_setup(self):
        return self.until(lambda: self.setup_runs(), timeout=20)

    def wait_check_result(self, running):
        if self.is_stub:
            return stub.nothing()
        pid = running.get('pid')
        if not isinstance(pid, int):
            raise AssertionError('Held merge check did not publish a pid')
        # The worker writes its result before exiting. Wait for that boundary
        # before the next tick consumes the result into the documented record.
        def finished():
            result = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)],
                                    capture_output=True, text=True, timeout=5, check=False)
            state = result.stdout.strip()
            return not state or state.startswith('Z')
        return self.until(finished, timeout=40)

    @contextmanager
    def unrelated_running_record(self):
        if self.is_stub:
            yield stub.snapshot()
            return
        import threading
        process = subprocess.Popen(['sleep', '300'], start_new_session=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes.append(process)
        evidence = {'alive_throughout': True}
        stop = threading.Event()
        def observe():
            while not stop.wait(.01):
                if process.poll() is not None:
                    evidence['alive_throughout'] = False
        watcher = threading.Thread(target=observe, daemon=True)
        watcher.start()
        self.write(self.check_path, json.dumps({
            'id': 'alpha-p1-0123456789', 'project': 'alpha-p1', 'repo': str(self.repo_a),
            'main': self.ref('main'), 'integration': self.ref(_a11.INTEGRATION),
            'state': 'running', 'pid': process.pid, 'process_started_at': 's:1.000000',
            'started_at': '2026-11-19T12:00:00Z', 'revision': 0}))
        try:
            yield evidence
        finally:
            evidence['alive_afterwards'] = process.poll() is None
            stop.set()
            watcher.join(timeout=2)
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)

    def record_alive(self, evidence):
        if self.is_stub:
            return stub.nothing()
        # The record may already be settled; observe the unrelated process itself.
        return evidence.get('alive_throughout') and self.processes[-1].poll() is None

    def staged_tree_hook(self, *, code=0):
        marker = shlex.quote(str(self.root / 'hook-tree'))
        self.home_hook(body='git write-tree > ' + marker + '\nexit ' + str(code) + '\n')

    def interrupted_cancel_given(self):
        self.write(self.repo_a / 'keep.txt', 'keep\n')
        self.write(self.repo_a / 'dropped.txt', 'before\n')
        self.write(self.repo_a / 'local.txt', 'before\n')
        self.symlink(self.repo_a / 'link', 'keep.txt')
        self.trusted_git(self.repo_a, 'add', 'keep.txt', 'dropped.txt', 'local.txt', 'link')
        self.clean_trusted_commit(self.repo_a)
        self.ready(stages=[{'number': 1, 'name': 'Foundations',
                           'planned_end': '2026-11-19T17:00:00Z'}])
        self.authorised(build=False)
        drop_point = self.ref('HEAD', self.lane())
        self.write(self.lane() / 'dropped.txt', 'dropped commit\n')
        self.trusted_git(self.lane(), 'add', 'dropped.txt')
        self.clean_trusted_commit(self.lane())
        self.crash_at('cancel-after-drop-record')
        self.run('wp', 'cancel', 'alpha-p1', '--package', 'WP-1')
        self.write(self.lane() / 'local.txt', 'later worktree edit\n')
        return drop_point

    def cancel_snapshot(self):
        if self.is_stub:
            return stub.snapshot()
        directory = self.lane()
        files = {}
        for path in directory.rglob('*'):
            if path.is_symlink():
                files[str(path.relative_to(directory))] = ('link', os.readlink(path))
            elif path.is_file():
                files[str(path.relative_to(directory))] = ('file', path.read_bytes())
        return {'files': files,
                'refs': self.git_text(self.repo_a, 'for-each-ref'),
                'head': self.ref('HEAD', directory),
                'index': self.git_text(directory, 'ls-files', '--stage'),
                'package': self.tracker_text('projects/alpha-p1/issues/WP-1.md')}

    def finish_code(self, result):
        match = re.search(r'(?m)^finish code: (\S+)\s*$', result.stdout)
        return match[1] if match else ''

    def managed_lane_env(self):
        environment = self.env.copy()
        launches = self.launches('pm1tl1')
        if launches:
            environment.update(launches[-1].get('env', {}))
        return environment

    def reference_transaction(self, old, new):
        return self.run('lane-check', 'reference-transaction', 'prepared',
                        cwd=self.lane(), env=self.managed_lane_env(),
                        stdin=f'{old} {new} refs/heads/{_a11.LANE}\n')

    def hooked_delete_lane(self):
        if self.is_stub:
            return stub.run()
        return subprocess.run(['git', '-C', str(self.lane()), 'update-ref', '-d',
                               'refs/heads/' + _a11.LANE], env=self.managed_lane_env(),
                              text=True, capture_output=True, timeout=30, check=False)

    def readonly_range_given(self):
        self.authorised()
        self.start()
        directory = self.lane()
        return (self.git_text(directory, 'rev-parse', 'HEAD'),
                self.git_text(directory, 'rev-parse', 'HEAD^'),
                self.git_text(directory, 'symbolic-ref', '--short', 'HEAD'))

    def guarded_readonly_git(self, *arguments):
        guard = self.call(shlex.join(['git', *arguments]), cwd=self.lane())
        if guard.returncode:
            return guard, None
        result = self.git_result(self.lane(), *arguments, env=self.managed_lane_env())
        return guard, result

    def created_branch_envelope_given(self):
        self.at('2026-11-16T02:00:00+01:00')
        self.ready()
        self.active_envelope()
        head = self.git_text(self.repo_a, 'rev-parse', 'HEAD')
        branch = _a11.LANE
        self.git_result(self.repo_a, 'branch', branch, head)
        self.report(1)
        self.run('stage', 'end', 'alpha-p1', '--within-tolerance', 'yes',
                 '--report', 'end-stage-1.md')
        self.at('2026-11-16T09:00:00+01:00')
        self.run('node', 'add', 'rv1', '--role', 'reviewer', '--parent', 'alpha')
        return head, branch, str(self.repo_a)

    def morning_go_range_records(self):
        self.run('morning-go', 'build', '--programme', 'alpha', '--reviewer-node', 'rv1')
        return self.json_records('initiatives/alpha/morning-go')
