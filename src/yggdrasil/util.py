"""Shared helpers: errors, paths, clock, locking, atomic files, ids, redaction."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

STANDARD_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
RESERVED_IDS = {"l1", "user"}
# Known credential shapes (best effort): Linear, Anthropic, OpenAI project, service and admin keys, GitHub
# tokens of every kind, AWS access key ids and Slack tokens; and the shapes a copied Codex login holds: JSON Web
# Tokens (`eyJ` with two dot-separated base64url parts of at least 10 characters each, the three-part form and
# the two-part reading both caught), legacy OpenAI keys (`sk-` and at least 32 letters and digits) and a JSON
# `refresh_token` value of at least 20 characters (escaped JSON included; only the value is redacted).
_KEY_SHAPES = (r"(?:lin_api_|lin_oauth_|sk-(?:ant|proj|svcacct|admin)-|gh[opsur]_|github_pat_)[A-Za-z0-9_\-]*"
               r"|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[abposr]-[A-Za-z0-9-]+")
_TOKEN_SHAPES = (r"(?<![A-Za-z0-9])sk-[A-Za-z0-9]{32,}"
                 r'|(?P<refresh>\\?"refresh_token\\?"\s*:\s*\\?")[^"\\]{20,}')
# Redaction's wider reading (v1.1.2; the lane check keeps the narrow shapes above): an `sk-` key whose run holds
# `-` or `_`, and the YAML, env, log and JSON forms of a refresh token (`refresh_token: v`, `REFRESH_TOKEN=v`,
# `refresh_token=v`, and `"refresh_token": v`, its escaped form `\"refresh_token\": v` and the single-quoted
# `'refresh_token': v` of a Python repr or YAML flow mapping, each name in any letter case) with a value of at
# least 20 characters. All the forms share one value grammar. A quoted value runs from its opening quote to
# the matching closing quote, across line breaks, with no length cap, and the whole text between them is the
# value, so the threshold counts every literal character of it and all of it is redacted. A double-quoted value
# holds no `"`; a single-quoted value holds neither `'` nor `"`; `\"` opens an escaped value and the first `\"`
# after it closes it, so the value holds no `"`, and every backslash before that close counts as one character,
# an odd run at the value's end included. So no quoted value runs past a raw `"`, and in serialized JSON none
# leaves its own string. A quoted value never runs past the end of the text being redacted: one message body, one
# stored string value, one output. With no matching quote in that text, the unquoted rule applies: the value
# starts after the opening quote and ends at whitespace, a quote, an escaped quote, `&`, `,` or `;`, and an
# escaped line break (`\n` or `\r`, the way a JSON writer stores one) ends it too, so a second pass over
# serialized JSON reads an unquoted value as the first pass did. Every pattern is linear: each quoted opening
# holds its own quote, so no scan runs past the next opening.
_REFRESH_NAME = (r"""(?:(?i:refresh_token)[ \t]*[:=][ \t]*|\\?"(?i:refresh_token)\\?"\s*:\s*"""
                 r"""|'(?i:refresh_token)'\s*:\s*)""")
_WIDE_TOKEN_SHAPES = (r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{32,}"
                      r"""|(?P<edq>""" + _REFRESH_NAME + r"""\\")(?:[^"\\]|\\(?!")){20,}(?=\\")"""
                      r"""|(?P<dq>""" + _REFRESH_NAME + r"""")[^"]{20,}(?=")"""
                      r"""|(?P<sq>""" + _REFRESH_NAME + r"""')[^'"]{20,}(?=')"""
                      r"""|(?P<plain>""" + _REFRESH_NAME + r"""(?:\\?["'])?)(?:(?!\\[nr"'])[^\s"'&,;]){20,}""")
# The named groups that end a field name, so only the value after them is redacted (`refresh` is the lane
# check's narrow JSON form).
_FIELD_GROUPS = ("refresh", "edq", "dq", "sq", "plain")
# The key shapes alone: the lane check judges a changed file's whole content by them. JSON Web Tokens are found
# by `_jwt_from` rather than a pattern: as a pattern, a long run of `eyJ` with no dot takes quadratic time.
KEY_RE = re.compile(_KEY_SHAPES)
_SHAPES = {(True, True, False): re.compile(_KEY_SHAPES + "|" + _TOKEN_SHAPES), (True, False, False): KEY_RE,
           (False, True, False): re.compile(_TOKEN_SHAPES),
           (True, True, True): re.compile(_KEY_SHAPES + "|" + _WIDE_TOKEN_SHAPES), (True, False, True): KEY_RE,
           (False, True, True): re.compile(_WIDE_TOKEN_SHAPES)}
_JWT_RUN = re.compile(r"[A-Za-z0-9_-]*")


def _jwt_from(text: str, pos: int) -> tuple[int, int] | None:
    r"""(start, end) of the first JSON Web Token at or after `pos`, the same match the patterns
    `eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}` give,
    in linear time. Within one run of token characters only the first `eyJ` can start a match: both readings take
    the rest of the run up to the dot, and a later `eyJ` leaves fewer characters before it."""
    while True:
        start = text.find("eyJ", pos)
        if start < 0:
            return None
        first = _JWT_RUN.match(text, start).end()
        if text.startswith(".", first):
            second = _JWT_RUN.match(text, first + 1).end()
            if second - first - 1 >= 10:
                if text.startswith(".", second):
                    third = _JWT_RUN.match(text, second + 1).end()
                    if third - second - 1 >= 10:
                        return start, third
                if first - start >= 13:
                    return start, second
        pos = first


def secret_spans(text: str, keys: bool = True, tokens: bool = True, *, wide: bool):
    """Each secret-shaped string in `text`, left to right and not overlapping, as (start, value start, end): the
    value starts after the field name for a `refresh_token`, else at the start. `keys`: the key shapes; `tokens`:
    the three token shapes; `wide`: redaction's wider token reading (the lane check passes False)."""
    pattern = _SHAPES[(keys, tokens, wide)]
    pos, size = 0, len(text)
    found = jwt = None
    found_done, jwt_done = False, not tokens
    while pos <= size:
        if not found_done and (found is None or found.start() < pos):
            found = pattern.search(text, pos)
            found_done = found is None
        if not jwt_done and (jwt is None or jwt[0] < pos):
            jwt = _jwt_from(text, pos)
            jwt_done = jwt is None
        if found_done and jwt_done:
            return
        if not found_done and (jwt_done or found.start() <= jwt[0]):
            groups = found.groupdict()
            field = next((name for name in _FIELD_GROUPS if groups.get(name) is not None), None)
            yield found.start(), found.end(field) if field is not None else found.start(), found.end()
            pos = found.end()
        else:
            yield jwt[0], jwt[0], jwt[1]
            pos = jwt[1]


def has_secret(text: str, keys: bool = True, tokens: bool = True, *, wide: bool) -> bool:
    return next(secret_spans(text, keys, tokens, wide=wide), None) is not None

EXIT_USAGE = 1
EXIT_HOOK_DENY = 2
EXIT_REFUSED = 3
EXIT_GUARD = 4
EXIT_LOCK = 5
EXIT_ADMISSION = 6
EXIT_UNCERTAIN = 7
EXIT_TRACKER = 8
EXIT_PAUSED = 64


class YggError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class LockTimeout(YggError):
    """A lock that stayed busy past the caller's timeout."""


def refuse(reason: str) -> YggError:
    return YggError(EXIT_REFUSED, "REFUSED: " + reason)


def usage(message: str) -> YggError:
    return YggError(EXIT_USAGE, message)


# ---------------------------------------------------------------- environment

def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def current_node() -> str | None:
    """The managed node id of the caller, or None for the user's shell or L1."""
    node = env("YGG_NODE")
    if node in (None, "l1", "user"):
        return None
    return node


def overrides_allowed() -> bool:
    return env("YGG_NODE") is None or env("YGG_TEST_MODE") == "1"


def test_mode() -> bool:
    return env("YGG_TEST_MODE") == "1"


def _configured(key: str):
    from . import config
    value = config.get(key)
    return value if isinstance(value, str) and value else None


def state_root() -> Path:
    root = Path(env("YGG_STATE_ROOT") or _configured("state_root") or
                Path.home() / ".local" / "state" / "yggdrasil")
    if _READ_ONLY:
        if not root.is_dir():
            raise refuse("the state root " + str(root) + " does not exist; a sandbox-local reader makes no folder")
        _owner_only(root, 0o700)
        return root
    root.mkdir(parents=True, exist_ok=True)
    _owner_only(root, 0o700)
    return root


# A sandbox-local reader (the lane hooks' `ygg lane-check`, the local push guard) attempts no write at all: no
# folder made or re-moded, no durable write, no alert, no lock and no git config written; the next trusted
# command does those (v1.1.2). Every write helper below refuses in this mode, so a reader path that reaches
# one fails closed with a plain refusal.
_READ_ONLY = False


def set_read_only() -> None:
    global _READ_ONLY
    _READ_ONLY = True


def read_only() -> bool:
    return _READ_ONLY


def _no_write(what) -> YggError:
    return refuse("a sandbox-local reader writes nothing: " + str(what))


def _owner_only(path: Path, mode: int) -> None:
    """Set a folder or file Yggdrasil keeps private to `mode`; refuse when that cannot be done. A sandbox-local
    reader changes nothing: it refuses a missing path, or one that group or others can write."""
    if _READ_ONLY:
        try:
            current = os.stat(path).st_mode
        except OSError as error:
            raise refuse(str(path) + " cannot be read: " + (error.strerror or str(error)))
        if current & 0o022:
            raise refuse(str(path) + " is writable by group or others; a sandbox-local reader does not change it")
        return
    try:
        if os.stat(path).st_mode & 0o777 != mode:
            os.chmod(path, mode)
    except OSError as error:
        raise refuse(str(path) + " must have mode " + oct(mode)[2:] + " and cannot be changed: " +
                     (error.strerror or str(error)))


def files_root() -> Path:
    return Path(env("YGG_FILES_ROOT") or _configured("files_root") or Path.cwd() / "ygg-tracker")


# ---------------------------------------------------------------- clock

def parse_time(text: str) -> datetime:
    value = str(text).strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clock_source() -> str:
    return "override" if env("YGG_NOW") and overrides_allowed() else "system"


def now() -> datetime:
    if clock_source() == "override":
        return parse_time(env("YGG_NOW"))
    return datetime.now(timezone.utc)


def iso(moment: datetime | None = None) -> str:
    moment = (moment or now()).astimezone(timezone.utc)
    return moment.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def compact(moment: datetime | None = None) -> str:
    return (moment or now()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---------------------------------------------------------------- files

def fsync_dir(path: Path) -> None:
    """Flush a directory entry, so a rename or creation inside it survives an OS crash (I13). Failures
    propagate: a write is only complete once its directory is synced."""
    descriptor = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def ensure_dir(path: Path) -> Path:
    """Create a directory and any missing parents, flushing each parent entry that gained a child."""
    path = Path(path)
    missing = []
    probe = path
    while not probe.exists():
        missing.append(probe)
        if probe.parent == probe:
            break
        probe = probe.parent
    if missing and _READ_ONLY:
        raise _no_write(path)
    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            pass
        fsync_dir(directory.parent)
    return path


def atomic_write(path: Path, text: str, mode: int | None = None, *, verbatim: bool = False) -> None:
    """Durable replace: the file (with `mode`, if given) is flushed before the rename and the directory after
    it; the write counts as done only once both are synced (I13). `verbatim` skips redaction, for a caller that
    has already checked what it changed and must keep every other stored value as it was (v1.1.2)."""
    path = Path(path)
    if _READ_ONLY:
        raise _no_write(path)
    ensure_dir(path.parent)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            # Every durable write passes through redaction, whichever command produced the text.
            handle.write(text if verbatim else redact(text))
            handle.flush()
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise
    from . import faults
    faults.after_write(path)  # A7.2: counted (and possibly faulted) once the write is done


def read_text(path: Path, default: str = "") -> str:
    try:
        return Path(path).read_text()
    except (FileNotFoundError, NotADirectoryError):
        return default


def _store_file(path: Path) -> bool:
    """Whether a path lies in a store whose files must never be read as empty when torn (state root or
    safety folder); tracker records have their own corruption handling."""
    try:
        resolved = Path(path).resolve()
        roots = [state_root().resolve()]
        from . import safety
        roots.append(safety.root().resolve())
    except OSError:
        return False
    return any(resolved == base or resolved.is_relative_to(base) for base in roots)


def corrupt_store(path: Path, detail: str) -> YggError:
    return YggError(EXIT_USAGE, "corrupt store file " + str(path) + ": " + detail)


def read_json(path: Path, default=None):
    """A JSON file, or `default` when it does not exist. An existing store file that is empty or does not
    parse is reported, never read as empty (I13)."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        text = read_text(path)
    except (UnicodeDecodeError, OSError) as error:
        if _store_file(path):
            raise corrupt_store(path, "unreadable: " + str(error))
        return default
    if not text.strip():
        if _store_file(path):
            raise corrupt_store(path, "empty")
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        if _store_file(path):
            raise corrupt_store(path, str(error))
        return default


def write_json(path: Path, data) -> None:
    # `json_text` redacted every string on its own; a second, plain-text pass over the serialized form could
    # read across JSON escapes and break the structure, so the text is written as serialized.
    atomic_write(path, json_text(data, indent=2, sort_keys=False) + "\n", verbatim=True)


def append_line(path: Path, data) -> None:
    """Durable append: the line is flushed, and so is the directory when the file is new (I13)."""
    path = Path(path)
    if _READ_ONLY:
        raise _no_write(path)
    ensure_dir(path.parent)
    created = not path.exists()
    # Logs are owner-only (created 0600, tightened if older), and redacted like every durable write.
    descriptor = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a") as handle:
        if os.fstat(handle.fileno()).st_mode & 0o777 != 0o600:
            os.fchmod(handle.fileno(), 0o600)
        handle.write(json_text(data) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    if created:
        fsync_dir(path.parent)
    from . import faults
    faults.after_write(path)


def read_lines(path: Path) -> list:
    """JSON lines. A line that does not parse, a torn final record included, is reported (I13)."""
    lines = []
    try:
        text = read_text(path)
    except (UnicodeDecodeError, OSError) as error:
        raise corrupt_store(path, "unreadable: " + str(error))
    for index, line in enumerate(text.split("\n")):
        if not line.strip():
            continue
        try:
            lines.append(json.loads(line))
        except ValueError as error:
            raise corrupt_store(path, "line " + str(index + 1) + ": " + str(error))
    return lines


# Lock depth and handles are per thread: a lock held by one thread is never re-entered by another, which
# opens its own handle and waits on the flock like any other holder.
_LOCKS = threading.local()


def _held() -> tuple[dict, dict]:
    if not hasattr(_LOCKS, "depth"):
        _LOCKS.depth, _LOCKS.files = {}, {}
    return _LOCKS.depth, _LOCKS.files


CREATION_LOCK = "creation"
RECEIPT_LOCK = "receipt"  # a leaf: it guards one activation-record read-modify-write and nothing else


def lock_held(name: str) -> bool:
    """Whether this thread holds the named lock now."""
    return bool(_held()[0].get(name))


@contextlib.contextmanager
def locked(name: str = "journal", timeout: float | None = None):
    """Exclusive lock across processes and threads, re-entrant within one thread, kept in the safety folder so a state-root wipe can never
    split it. `journal` (the default) serialises transitions and journal writes and may be held across
    tracker I/O; `creation` guards only local safety-folder work and agent creation, and no other lock may
    be acquired while it is held. Lock files are created once and never truncated or removed, so the flock
    inode stays stable. With `timeout`, a lock still held by another process after that many seconds raises
    `LockTimeout` instead of waiting on."""
    if _READ_ONLY:
        raise _no_write("the " + name + " lock")
    depths, files = _held()
    if depths.get(RECEIPT_LOCK) and name != RECEIPT_LOCK:
        raise RuntimeError("lock order: '" + name + "' acquired while the receipt lock is held")
    if name not in (CREATION_LOCK, RECEIPT_LOCK) and depths.get(CREATION_LOCK):
        raise RuntimeError("lock order: '" + name + "' acquired while the creation lock is held")
    depth = depths.get(name, 0)
    if depth:
        depths[name] = depth + 1
        try:
            yield
        finally:
            depths[name] -= 1
        return
    from . import safety
    try:
        path = safety.layout() / "locks" / (name + ".lock")
        handle = open(path, "a+")
    except OSError as error:
        raise YggError(EXIT_REFUSED, "safety folder " + str(safety.root()) + " missing or unreadable: " + str(error))
    if timeout is None:
        fcntl.flock(handle, fcntl.LOCK_EX)
    else:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    handle.close()
                    raise LockTimeout(EXIT_TRACKER, "the " + name + " lock is busy")
                time.sleep(0.05)
    depths[name] = 1
    files[name] = handle
    try:
        if name == "journal":
            safety.bootstrap()  # first use: the folder's establishment fact, outside the creation lock
        yield
    finally:
        depths[name] = 0
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
        files.pop(name, None)


# ---------------------------------------------------------------- ids and text

def check_id(value: str, what: str = "identifier", *, allow_reserved: bool = False) -> str:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise usage("invalid " + what + " '" + str(value) + "': must match ^[a-z0-9][a-z0-9-]{0,62}$")
    if value in RESERVED_IDS and not allow_reserved:
        raise usage("invalid " + what + " '" + value + "': reserved")
    return value


def _redact_value(value: str, field=None) -> str:
    """One stored string, redacted on its own; the value of a `refresh_token` field (any case) of at least 20
    characters is redacted whole. Repeated until nothing changes, as `redact` is, so a second pass over the
    result changes nothing."""
    while True:
        if isinstance(field, str) and field.lower() == "refresh_token" and len(value) >= 20:
            once = "[REDACTED]"
        else:
            once = redact(value)
        if once == value:
            return value
        value = once


def redact_data(value, field=None, _memo=None):
    """A copy of JSON-shaped data with each string (keys included) redacted on its own, for a writer that
    serializes after redacting (v1.1.2). Each mapping and list is copied once (a memo by identity, as `deepcopy`
    keeps): data loaded from YAML may share one object in several places or hold itself, and the copy keeps that
    shape, so the YAML dump writes the same anchor and alias and a recursive value is copied without end."""
    if isinstance(value, (dict, list, tuple)):
        memo = {} if _memo is None else _memo
        if id(value) in memo:
            return memo[id(value)]
        if isinstance(value, dict):
            copy = memo[id(value)] = {}
            for k, v in value.items():
                copy[redact(k) if isinstance(k, str) else k] = redact_data(v, k, memo)
        else:
            copy = memo[id(value)] = []
            copy.extend(redact_data(v, None, memo) for v in value)
        return copy
    if isinstance(value, str):
        return _redact_value(value, field)
    return value


def json_text(data, **options) -> str:
    """`data` as JSON text, each string value redacted on its own before it is serialized (v1.1.2), for a
    writer that holds the data; `options` go to `json.dumps`."""
    return json.dumps(redact_data(data), **options)


def redact(text: str) -> str:
    """Secret-shaped strings in `text` replaced, reading it as plain text (a writer that holds the data uses
    `redact_data`, one string value at a time). The pass is repeated until nothing changes, so redacting the
    result again changes nothing: a short `refresh_token` value that holds a key comes out of the first pass
    longer (the marker is longer than some key prefixes) and is then hidden whole. It ends: every replacement
    removes a character that is not part of a marker, or shortens the text."""
    text = text or ""
    while True:
        once = _redact_once(text)
        if once == text:
            return text
        text = once


def _redact_once(text: str) -> str:
    parts, last = [], 0
    for _start, value, end in secret_spans(text, wide=True):
        parts += [text[last:value], "[REDACTED]"]
        last = end
    return "".join(parts) + text[last:]


SECRET_KEY_RE = re.compile(r"(secret|token|password|passwd|credential|api_key|apikey|private_key)", re.I)


SECRET_KEY_PARTS = frozenset(("key", "auth", "authorization", "cookie", "session", "bearer", "signature", "pat"))
# Names with a secret-looking part that hold a non-secret (a short team prefix), shown as they are. The exemption
# applies only to the second match: whatever the old substring rule hides stays hidden.
SHOWN_KEY_NAMES = frozenset(("linear_team_key",))


def secret_looking_key(key: str) -> bool:
    """Today's substring match, plus a second one: the key name split on `_`, `-` and `.` has a part, in any
    case, that is a whole secret word (`STRIPE_KEY`, `SESSION_COOKIE`). The second match only adds names."""
    if SECRET_KEY_RE.search(key):
        return True
    if key.lower() in SHOWN_KEY_NAMES:
        return False
    return any(part in SECRET_KEY_PARTS for part in re.split(r"[_.\-]", key.lower()))


def redact_profile(value, key: str = ""):
    """A copy of profile data for display, with every value under a secret-looking key replaced."""
    # A secret-looking key hides its whole value, nested containers included.
    if key and secret_looking_key(key) and value not in (None, "", {}, []):
        return "[redacted]"
    if isinstance(value, dict):
        return {(redact(k) if isinstance(k, str) else k): redact_profile(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_profile(v) for v in value]
    if isinstance(value, str):
        return redact(value)
    return value


def split_frontmatter(text: str) -> tuple[dict | None, str]:
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---", 4)
    if end < 0:
        return None, text
    header_text = text[4:end]
    rest = text[end + 4:]
    if rest.startswith("\n"):
        rest = rest[1:]
    try:
        header = yaml.safe_load(header_text)
    except yaml.YAMLError:
        return None, text
    if header is None:
        header = {}
    if not isinstance(header, dict):
        return None, text
    return header, rest


SECTION_LINE = re.compile(r"^## (Records|Comments)$", re.M)


def normalise_newlines(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def escape_sections(text: str) -> str:
    """Neutralise body lines that would parse as a Records or Comments section (same grammar)."""
    return SECTION_LINE.sub(lambda match: "\\" + match[0], normalise_newlines(text))


def check_stage(value) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,4}", text) or not 1 <= int(text) <= 9999:
        raise usage("invalid --stage '" + str(value) + "': must be a positive integer")
    return int(text)


def check_record_id(value, what: str = "package") -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(WP-[0-9]{1,9}|(D|E|MG|EN|I|T)-[0-9]{4,9})", value):
        raise usage("invalid " + what + " id '" + str(value) + "'")
    return value


def dump_yaml(data) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)


def render_frontmatter(header: dict, body: str) -> str:
    return "---\n" + dump_yaml(header) + "---\n" + body


def bullets(text: str, heading: str) -> list[str]:
    match = re.search(r"(?ms)^## " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^## |\Z)", text)
    if not match:
        return []
    return [line[2:].strip() for line in match[1].splitlines() if line.startswith("- ")]


def pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        waited, _ = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            return False
    except ChildProcessError:
        pass
    import subprocess
    result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    status = result.stdout.strip()
    return bool(status) and not status.startswith("Z")


def pid_state(pid) -> bool | None:
    """True when the pid is alive, False when it has certainly exited (or is no pid), and None when liveness
    can't be observed: a failed signal check, a `ps` that can't run or answers nothing while the pid still
    exists. Only a known exit is False, so a failed observation never reads as an exited process."""
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    try:
        waited, _ = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        return None
    import subprocess
    try:
        result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    status = result.stdout.strip()
    if status:
        return not status.startswith("Z")
    try:
        os.kill(pid, 0)  # ps answered nothing: only a pid that is gone now counts as exited
    except ProcessLookupError:
        return False
    except OSError:
        return None
    return None


# A process's start identity is its start time as an epoch from the kernel, written `s:<seconds>.<micro>`
# (`s:<seconds>` when only whole seconds are known), so no reader's timezone or locale can change it. Older
# receipts hold `ps -o lstart` text, which is read as UTC (the conductor's zone) or as local time, whole
# seconds only: a live agent is never taken for a dead one because of the zone its record was written in.
LSTART = "%a %b %d %H:%M:%S %Y"


def _kernel_start(pid: int) -> tuple[int, int] | None:
    """(seconds, microseconds) since the epoch at which `pid` started, from the kernel, or None."""
    import struct
    import sys
    if sys.platform == "darwin":
        import ctypes
        import ctypes.util
        try:
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            mib = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN, KERN_PROC, KERN_PROC_PID
            size = ctypes.c_size_t(1024)
            buffer = ctypes.create_string_buffer(size.value)
            if libc.sysctl(mib, 4, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or size.value < 16:
                return None
            # struct kinfo_proc begins with extern_proc, whose first member holds p_starttime (a timeval).
            seconds, micro = struct.unpack_from("=qi", buffer.raw, 0)
        except (OSError, AttributeError, struct.error):
            return None
        return (seconds, micro) if seconds > 0 and 0 <= micro < 1000000 else None
    if sys.platform.startswith("linux"):
        try:
            stat = Path("/proc/" + str(pid) + "/stat").read_text()
            ticks = int(stat[stat.rindex(")") + 2:].split()[19])  # field 22, after the command in parentheses
            boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines()
                        if line.startswith("btime "))
            hertz = os.sysconf("SC_CLK_TCK")
        except (OSError, ValueError, IndexError, StopIteration):
            return None
        whole, rest = divmod(ticks, hertz)
        return boot + whole, rest * 1000000 // hertz
    return None


def process_start(pid) -> str | None:
    """The start identity of a live `pid` (see LSTART above), or None when it can't be read."""
    if not isinstance(pid, int) or pid <= 1:
        return None
    found = _kernel_start(pid)
    if found is not None:
        return "s:%d.%06d" % found
    import subprocess
    try:  # no kernel interface: ps, always in UTC and the C locale
        result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                                env=dict(os.environ, TZ="UTC", LC_ALL="C", LANG="C"), timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    epochs = start_epochs(" ".join(result.stdout.split()), zones=("UTC",))
    return "s:%d" % min(epochs) if epochs else None


def _system_zone():
    """The machine's configured timezone (from /etc/localtime), whatever TZ this process runs under."""
    try:
        from zoneinfo import ZoneInfo
        name = os.readlink("/etc/localtime").split("zoneinfo/", 1)[-1]
        return ZoneInfo(name)
    except (OSError, ValueError, ImportError, KeyError):
        return None


def start_seconds(text) -> float | None:
    """The seconds of a `s:` identity's number, or None when they aren't a finite, non-negative number."""
    import math
    try:
        value = float(str(text))
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def start_epochs(text: str, zones=("UTC", "local", "system")) -> set:
    """Whole-second epochs a start time may denote: a `s:` identity has one; `ps -o lstart` text has one per
    zone it may have been written in (UTC, this process's local zone, the machine's zone)."""
    import calendar
    import time
    text = " ".join(str(text or "").split())
    if text.startswith("s:"):
        seconds = start_seconds(text[2:])
        return set() if seconds is None else {int(seconds)}
    try:
        parsed = time.strptime(text, LSTART)
    except ValueError:
        return set()
    from datetime import datetime
    found = set()
    if "UTC" in zones:
        found.add(calendar.timegm(parsed))
    if "local" in zones:
        for fold in (0, 1):  # both readings of an hour that repeats when the clocks go back, and only then
            try:
                found.add(int(datetime(*parsed[:6], fold=fold).timestamp()))
            except (OverflowError, ValueError, OSError):
                pass
    zone = _system_zone() if "system" in zones else None
    if zone is not None:
        for fold in (0, 1):
            found.add(int(datetime(*parsed[:6], tzinfo=zone, fold=fold).timestamp()))
    return found


def start_epoch(text: str):
    """The epoch of a start identity (seconds, with microseconds when known), or of lstart text read as UTC."""
    text = " ".join(str(text or "").split())
    if text.startswith("s:"):
        return start_seconds(text[2:])
    epochs = start_epochs(text, zones=("UTC",))
    return min(epochs) if epochs else None


def start_match(recorded, actual) -> str | None:
    """How a recorded start time names the process whose current identity is `actual`: `exact` (a `s:`
    identity, unambiguous in every timezone), `ambiguous` (older lstart text that matches in one of the
    zones it may have been written in, which alone never identifies a process well enough to signal it),
    or None."""
    if not recorded or not actual:
        return None
    recorded, actual = " ".join(str(recorded).split()), " ".join(str(actual).split())
    if not actual.startswith("s:"):
        return "exact" if recorded == actual else None
    if recorded.startswith("s:"):
        mine, theirs = recorded[2:], actual[2:]
        if mine == theirs:
            return "exact"
        if "." in mine and "." in theirs:
            return None  # both exact and different
        mine, theirs = start_seconds(mine), start_seconds(theirs)
        if mine is None or theirs is None:
            return None
        return "exact" if int(mine) == int(theirs) else None
    seconds = start_seconds(actual[2:])
    if seconds is None:
        return None
    return "ambiguous" if int(seconds) in start_epochs(recorded) else None


def start_matches(recorded, actual) -> bool:
    """Whether a recorded start time may name the process whose current identity is `actual`."""
    return start_match(recorded, actual) is not None


def same_start(pid, recorded) -> bool:
    """The live process `pid` is the one recorded (its start time matches, whatever zone it was written in)."""
    return start_matches(recorded, process_start(pid))


# ---------------------------------------------------------------- trusted git

# Variables that would make git read a different repository, object store, ref view or configuration than
# the path Yggdrasil names explicitly with -C.
GIT_SELECTION = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE",
                 "GIT_CONFIG", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM")
# Yggdrasil's own git calls never run a program the repository's config names: hooks, fsmonitor, signing,
# editors, pagers, ssh, credential helpers and network transports are all forced off.
GIT_FORCED = {"core.hooksPath": "/dev/null", "core.fsmonitor": "false", "commit.gpgSign": "false",
              "tag.gpgSign": "false", "gpg.program": "false", "gpg.ssh.program": "false",
              "gpg.x509.program": "false", "core.editor": "false", "sequence.editor": "false",
              "core.pager": "cat", "core.sshCommand": "false", "core.askPass": "false", "credential.helper": "",
              "protocol.allow": "never"}
GIT_SAFETY = tuple(item for key, value in GIT_FORCED.items() for item in ("-c", key + "=" + value))


# Variables that name a program git would run, or point git at other programs or templates.
GIT_PROGRAMS = ("GIT_EXTERNAL_DIFF", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_PAGER", "GIT_SSH", "GIT_SSH_COMMAND",
                "GIT_ASKPASS", "GIT_PROXY_COMMAND", "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR")
_GLOBAL_CONFIG: dict = {}


def trusted_global_config() -> str:
    """A global git config Yggdrasil controls: only the user's identity, copied once per process from the
    real global config (read without includes). Git never reads the real global or system config for
    Yggdrasil's own calls."""
    target = str(state_root() / "git" / "global.gitconfig")
    if _GLOBAL_CONFIG.get("path") == target:
        return target
    import subprocess
    environment = {k: v for k, v in os.environ.items()
                   if k not in GIT_SELECTION and k not in GIT_PROGRAMS and k != "GIT_CONFIG_GLOBAL"}
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    lines = []
    for key in ("name", "email"):
        found = subprocess.run(["git", "config", "--global", "--no-includes", "--get", "user." + key],
                               capture_output=True, text=True, env=environment).stdout.strip()
        if found and "\n" not in found:
            lines.append("\t" + key + " = " + json.dumps(found, ensure_ascii=False))
    atomic_write(Path(target), ("[user]\n" + "\n".join(lines) + "\n") if lines else "", mode=0o600)
    _GLOBAL_CONFIG["path"] = target
    return target


_WRITE_FREE: dict = {}


def write_free(on: bool = True) -> None:
    """Make this process's git environment write-free (v1.1.1): the tender calls it before any git runs. A
    process under `YGG_RELAY` (a Codex agent's own hooks) is write-free without it."""
    _WRITE_FREE["on"] = bool(on)


def is_write_free() -> bool:
    return bool(_WRITE_FREE.get("on")) or bool(os.environ.get("YGG_RELAY")) or _READ_ONLY


def existing_global_config() -> str:
    """The trusted global config path when the file already exists, else /dev/null. It never writes and never
    makes the state root: inside the Codex sandbox the state root is read-only, and the launcher writes the
    file before any agent or helper starts."""
    base = env("YGG_STATE_ROOT") or _configured("state_root") or str(Path.home() / ".local" / "state" / "yggdrasil")
    target = Path(base) / "git" / "global.gitconfig"
    try:
        return str(target) if target.is_file() else os.devnull
    except OSError:
        return os.devnull


def c_quoted(path: str) -> str:
    """`path` as one entry of GIT_ALTERNATE_OBJECT_DIRECTORIES: as it is, or C-quoted when it holds a colon, a
    double quote, a backslash at the start or a control character (git reads an entry that begins with a
    double quote as a C-style quoted path)."""
    text = str(path)
    if not any(ch in text for ch in ':"') and not text.startswith("\\") and \
            not any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return text
    out = []
    for ch in text:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append("\\%03o" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def git_env(home_objects: str | None = None) -> dict:
    """Yggdrasil's git environment. `home_objects` (v1.1.1, a commit-time hook in a registered clone only): the
    registered home's object folder, which this one git process may read through GIT_ALTERNATE_OBJECT_DIRECTORIES
    and never writes. It is set after the filter, so an inherited value never survives."""
    environment = {k: v for k, v in os.environ.items()
                   if k not in GIT_SELECTION and k not in GIT_PROGRAMS
                   and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    # Replacement refs could make a commit look like another; Yggdrasil always reads the real objects.
    environment["GIT_NO_REPLACE_OBJECTS"] = "1"
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    environment["GIT_CONFIG_GLOBAL"] = existing_global_config() if is_write_free() else trusted_global_config()
    # No transport of any kind, no lazy fetch, no user-chosen protocol.
    environment["GIT_ALLOW_PROTOCOL"] = ""
    environment["GIT_PROTOCOL_FROM_USER"] = "0"
    environment["GIT_NO_LAZY_FETCH"] = "1"
    if home_objects is not None:
        if not os.path.isabs(str(home_objects)):
            raise ValueError("home_objects must be an absolute path")
        environment["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = c_quoted(str(home_objects))
    return environment


def trusted_git(*args, check: bool = False, home_objects: str | None = None):
    """Every git call Yggdrasil makes itself: programs the config could name are forced off, no repository
    selection variables, no replace refs, no system config and only Yggdrasil's own global config."""
    import subprocess
    return subprocess.run(["git", *GIT_SAFETY, *map(str, args)], capture_output=True, text=True, check=check,
                          env=git_env(home_objects=home_objects))


OBJECT_FORMATS = ("sha1", "sha256")
ID_LENGTHS = {"sha1": 40, "sha256": 64}


def object_format(repo) -> str:
    """The repository's object format, `sha1` or `sha256`, read from its own config so any git from 2.26 can
    answer: no `extensions.objectformat` means sha1, and sha256 counts only in a version 1 repository (git
    itself refuses a version 0 repository that names it). A config git can't read, more than one value, or a
    format Yggdrasil doesn't know is a refusal: no check goes ahead on a guessed format."""
    found = trusted_git("-C", repo, "config", "--local", "--get-regexp",
                        r"^(extensions\.objectformat|core\.repositoryformatversion)$")
    if found.returncode not in (0, 1) or (found.returncode == 1 and found.stdout.strip()):
        raise refuse("git couldn't read the object format of " + str(repo))
    values: dict = {}
    for line in found.stdout.splitlines():
        key, _, value = line.partition(" ")
        values.setdefault(key, []).append(value.strip())
    formats = values.get("extensions.objectformat", [])
    if not formats:
        return "sha1"
    if len(formats) != 1 or formats[0] not in OBJECT_FORMATS or \
            (formats[0] == "sha256" and values.get("core.repositoryformatversion") != ["1"]):
        raise refuse("git couldn't read the object format of " + str(repo))
    return formats[0]


def zero_id(repo) -> str:
    """The all-zero object id git uses for a missing ref in the repository's format (pre-push and
    reference-transaction lines)."""
    return "0" * ID_LENGTHS[object_format(repo)]


def blob_id(data: bytes, fmt: str) -> str:
    """Git's blob id of the bytes in the repository's object format (the same id the index and trees hold). The
    format is always named; one Yggdrasil doesn't know is an error."""
    import hashlib
    if fmt not in OBJECT_FORMATS:
        raise ValueError("unknown object format: " + str(fmt))
    return hashlib.new(fmt, b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


# The only repository, worktree and global config keys Yggdrasil's own git calls accept. Anything else,
# including every include, refuses the operation, so no repository setting can name a program for git to run.
# core.hooksPath and core.fsmonitor are allowed because GIT_SAFETY forces both off for Yggdrasil's own calls
# (A10 AC-13), and agent worktrees use Yggdrasil's own hooks folder. At a launch, an agent's own git would run an
# fsmonitor program, so there core.fsmonitor is held to AGENT_EXACT_VALUES (AC-41). Yggdrasil's own agent git keys
# are allowed only with the values in EXACT_VALUES.
ALLOWED_KEY = re.compile(r"^(user\.(name|email)"
                         r"|core\.(bare|repositoryformatversion|filemode|ignorecase|precomposeunicode|logallrefupdates"
                         r"|hookspath|fsmonitor|untrackedcache)"
                         r"|remote\.[^\n]+\.(url|pushurl|fetch)"
                         r"|branch\.[^\n]+\.(remote|merge)"
                         # Inert merge-base bookkeeping that gh, T3 and VS Code write per branch; git never runs them.
                         r"|branch\.[^\n]+\.(gh-merge-base|t3-merge-base|t3-merge-base-ref|vscode-merge-base)"
                         r"|core\.(autocrlf|eol|safecrlf|whitespace)"
                         r"|pull\.(rebase|ff)|merge\.ff|fetch\.prune|push\.default|init\.defaultbranch"
                         r"|color\.[^\n]+"
                         r"|submodule\.[^\n]+\.(url|path|branch)"
                         r"|extensions\.worktreeconfig"
                         r"|ygg\.[a-z0-9]+"
                         r"|lfs\.repositoryformatversion)$")
# Keys allowed only with these values (AC-33, AC-41): what Yggdrasil writes into a lane's worktree
# config so agent git never waits on GPG or an editor, and an fsmonitor that is off.
EXACT_VALUES = {"commit.gpgsign": ("false",), "core.editor": ("true",), "sequence.editor": ("true",),
                # A repository's object format: SHA-1 and SHA-256 homes are both supported.
                "extensions.objectformat": ("sha1", "sha256")}
AGENT_EXACT_VALUES = dict(EXACT_VALUES, **{"core.fsmonitor": ("false", "no", "off", "0")})
# The standard Git LFS filter is the one helper allowed, by exact value.
LFS_FILTER = {"filter.lfs.clean": "git-lfs clean -- %f", "filter.lfs.smudge": "git-lfs smudge -- %f",
              "filter.lfs.process": "git-lfs filter-process", "filter.lfs.required": "true"}
_SCANNED_SCOPES = ("local", "worktree", "global", "system")
_GIT_VERSION: dict = {}


def require_git_scopes() -> None:
    """Refuse when git is older than 2.26, which lacks `git config --show-scope` (the allowlist needs it)."""
    if "ok" not in _GIT_VERSION:
        import subprocess
        text = subprocess.run(["git", "--version"], capture_output=True, text=True, env=git_env()).stdout
        match = re.search(r"(\d+)\.(\d+)", text)
        _GIT_VERSION["ok"] = bool(match) and (int(match[1]), int(match[2])) >= (2, 26)
        _GIT_VERSION["text"] = text.strip() or "no git"
    if not _GIT_VERSION["ok"]:
        raise refuse("launch precondition: git 2.26 or later is required (found " + _GIT_VERSION["text"] + ")")


def repository_helpers(path, agents: bool = False) -> list[str]:
    """Every config key git would load at `path` (repository, worktree, and the trusted global config; includes
    followed) that is not on the allowlist, or is on it with a value it doesn't accept, in the order git lists
    them. Yggdrasil refuses git operations at a path that has any (AC-04 row 1 names each one). With `agents`, for a
    launch, the checkout an agent's own git will use is checked, and core.fsmonitor must be off too (AC-41)."""
    require_git_scopes()
    listing = trusted_git("-C", path, "config", "--list", "--show-scope", "-z")
    if listing.returncode != 0:
        # A config git cannot read is never treated as clean.
        return ["config (unreadable: " + (listing.stderr.strip().splitlines() or ["no detail"])[0] + ")"]
    found = []
    exact = AGENT_EXACT_VALUES if agents else EXACT_VALUES
    fields = listing.stdout.split("\0")
    for index in range(0, len(fields) - 1, 2):
        scope, (key, _, value) = fields[index], fields[index + 1].partition("\n")
        key = key.strip().lower()
        if scope not in _SCANNED_SCOPES or not key:
            continue
        bad = False
        if key in LFS_FILTER:
            bad = LFS_FILTER[key] != value.strip()
        elif key in exact:
            bad = value.strip().lower() not in exact[key]
        elif key.startswith("alias."):
            # An alias that runs a shell command ("!...") is a helper; one that names a git command is not,
            # and Yggdrasil's own calls never use aliases.
            bad = value.lstrip().startswith("!")
        else:
            bad = not ALLOWED_KEY.match(key)
        if bad and key not in found:
            found.append(key)
    return found


def repository_helper(path, agents: bool = False) -> str | None:
    """The first key `repository_helpers` finds, or None."""
    found = repository_helpers(path, agents)
    return found[0] if found else None


def helper_refusal(path, label: str, agents: bool = False) -> None:
    """Refuse (exit 3) when `path` defines a repository git helper; `label` is the refusal kind. Every such key
    is named. `agents`: the path is a checkout an agent's own git will use (a launch)."""
    keys = repository_helpers(path, agents)
    if keys:
        raise refuse(label + ": " + str(path) + " defines " + ", ".join(keys) + "; Yggdrasil does not run "
                     "repository-defined git helpers")

