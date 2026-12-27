"""Opt-in native scheduler snapshots, never a scheduler or a source of liveness.

Only capture() writes. Explicit valid Stop.session_crons counts survive generic
invalidations and age as unverified last-known evidence, never as current
scheduler truth. Lifecycle/owner changes clear them. No prompts, task IDs,
schedules, or transcript contents are saved. The CLI is a silent, exit-zero
observational hook, not a Stop hook decision. This module imports only the
adjacent stdlib-only secure IO helpers, not the application server.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import math
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time


_spec = importlib.util.spec_from_file_location(
    '_loop_status_io', Path(__file__).with_name('response_status.py'))
_io = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_io)

MAX_INPUT = 1024 * 1024
MAX_STATE = 4096
MAX_CRONS = 50
MAX_AGE = 30
MAX_ENTRIES = 64
_ROUTE = ('HERDR_SESSION', 'HERDR_PANE_ID', 'HERDR_SOCKET_PATH')
_INVALIDATE = frozenset(('SessionStart', 'SessionEnd', 'UserPromptSubmit',
                         'PreToolUse', 'PostToolUse', 'PostToolUseFailure',
                         'StopFailure', 'Interrupt'))
_OPEN = os.O_NOFOLLOW | os.O_NONBLOCK


def _text(value, limit=256):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and value.isascii() and all(32 <= ord(c) < 127 for c in value)
            and value == value.strip())


def _positive(value):
    return type(value) is int and 0 < value < 2**63


def _clock(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < 1e12:
        raise ValueError('Invalid observation time')
    return value


def _read_at(directory, name, limit):
    fd = os.open(name, os.O_RDONLY | _OPEN, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('Unsafe process metadata')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Oversized process metadata')
        return data
    finally:
        os.close(fd)


def _proc(pid, proc_root):
    if not _positive(pid):
        raise ValueError('Invalid native process')
    with _io._directory(_io._absolute(os.fspath(proc_root))) as root:
        directory = os.open(str(pid), os.O_RDONLY | os.O_DIRECTORY | _OPEN, dir_fd=root)
        try:
            if os.fstat(directory).st_uid != os.getuid():
                raise ValueError('Foreign native process')
            def identity():
                raw = _read_at(directory, 'stat', 8192).decode('ascii')
                end = raw.rfind(')')
                fields = raw[end + 2:].split()
                if (end < 0 or raw[:raw.find('(')].strip() != str(pid)
                        or len(fields) < 20 or fields[0] in ('Z', 'X', 'x')):
                    raise ValueError('Invalid process identity')
                parent, start = int(fields[1]), int(fields[19])
                if not _positive(start) or parent < 0:
                    raise ValueError('Invalid process lifetime')
                return parent, start
            parent, start = identity()
            comm = _read_at(directory, 'comm', 256).decode('ascii').rstrip('\n')
            argv = _read_at(directory, 'cmdline', 32768).split(b'\0')
            # Never search shell command text or arbitrary arguments for a name.
            binary = os.path.basename(os.fsdecode(argv[0])) if argv else ''
            native = comm == 'claude' or binary == 'claude'
            route = {}
            if native:
                for item in _read_at(directory, 'environ', 256 * 1024).split(b'\0'):
                    key, separator, value = item.partition(b'=')
                    if separator and key.decode('ascii', 'ignore') in _ROUTE:
                        key = key.decode('ascii')
                        if key in route:
                            raise ValueError('Duplicate process binding')
                        route[key] = value.decode('utf-8')
            if identity() != (parent, start):
                raise ValueError('Process changed')
            return dict(pid=pid, parent=parent, start=start, native=native, route=route)
        finally:
            os.close(directory)


def _boot_id():
    # Process start ticks are comparable only within one Linux boot. Never
    # publish the host's raw boot ID in private records or API responses.
    with open('/proc/sys/kernel/random/boot_id', 'rb') as stream:
        value = stream.read(38).rstrip(b'\n')
    if not _io._uuid(value.decode('ascii')):
        raise ValueError('Invalid boot identity')
    return hashlib.sha256(b'harken-loop\0' + value).hexdigest()


def _native_binding(env, hook_pid, proc_root):
    route = {key: env.get(key) for key in _ROUTE}
    if (not _text(route['HERDR_SESSION'])
            or not re.fullmatch(r'w[0-9]+:p[0-9]+', route['HERDR_PANE_ID'] or '')
            or not _text(route['HERDR_SOCKET_PATH'], 4096)):
        raise ValueError('Missing native routing binding')
    _io._absolute(route['HERDR_SOCKET_PATH'])
    seen, child = set(), None
    pid = hook_pid
    for _ in range(64):
        if pid in seen:
            break
        seen.add(pid)
        current = _proc(pid, proc_root)
        if current['native']:
            if child is None or current['route'] != route:
                raise ValueError('Unbound native ancestor')
            # The branch directly beneath the native process predates all its
            # shell/Python descendants and survives delayed descendant startup.
            if child['start'] < current['start']:
                raise ValueError('Invalid hook ancestry')
            return (dict(server=route['HERDR_SESSION'], pane=route['HERDR_PANE_ID'],
                         socket=route['HERDR_SOCKET_PATH'], pid=current['pid'],
                         start=current['start'], uid=os.getuid()), child['start'])
        child = current
        pid = current['parent']
        if pid <= 1:
            break
    raise ValueError('Native main process not found')


@contextmanager
def _directory(state_dir, session, create=False):
    path = _io._absolute(os.fspath(state_dir))
    homes = {str(Path.home()), str(Path.home().resolve())}
    if any(os.path.commonpath((path, _io._absolute(home))) == home for home in homes):
        raise ValueError('State must be outside the home directory')
    with _io._directory(path) as root:
        _io._private(os.fstat(root), directory=True)
        name = hashlib.sha256(session.encode('ascii')).hexdigest()
        with _child(root, 'loop-status', create) as base:
            with _child(base, name, create) as directory:
                yield directory


@contextmanager
def _child(parent, name, create):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | _OPEN, dir_fd=parent)
    try:
        _io._private(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


def _valid_binding(binding):
    if (not isinstance(binding, dict)
            or set(binding) - {'boot'} != {'server', 'pane', 'socket', 'pid', 'start', 'uid'}
            or 'boot' in binding and not _io._digest(binding['boot'])
            or not _text(binding.get('server'))
            or not re.fullmatch(r'w[0-9]+:p[0-9]+', binding.get('pane') or '')
            or not _text(binding.get('socket'), 4096)
            or not _positive(binding.get('pid')) or not _positive(binding.get('start'))
            or type(binding.get('uid')) is not int or binding['uid'] != os.getuid()):
        raise ValueError('Invalid scheduler binding')
    _io._absolute(binding['socket'])
    return binding


def _legacy_boot(info, boot):
    # Legacy files have no boot ID. Accept only timestamps consistent with
    # this boot, never future-dated evidence after a wall-clock correction.
    now = time.time()
    if not now - time.clock_gettime(time.CLOCK_BOOTTIME) <= info.st_mtime <= now:
        return None
    return boot


def _owner(binding):
    # Boot is a separate fence field. Preserve same-boot legacy owner hashes.
    identity = {key: value for key, value in binding.items() if key != 'boot'}
    return hashlib.sha256(_io._canonical(identity)).hexdigest()


def _last_known(record):
    """Normalize old known records without making legacy freshness claims."""
    if record['version'] == 1:
        if record['state'] != 'known':
            return None
        values = [record.get(key) for key in
                  ('count', 'fixed_recurring_count', 'one_shot_count')]
        if (any(type(value) is not int or not 0 <= value <= MAX_CRONS for value in values)
                or values[0] != values[1] + values[2]):
            raise ValueError('Invalid legacy scheduler counts')
        known = dict(count=values[0], source=record.get('source'),
                     observed_at=record.get('observed_at'), order=record['order'])
    else:
        known = record.get('last_known')
    if known is not None:
        if (not isinstance(known, dict)
                or set(known) != {'count', 'source', 'observed_at', 'order'}
                or type(known.get('count')) is not int or not 0 <= known['count'] <= MAX_CRONS
                or not _io._digest(known.get('source')) or not _positive(known.get('order'))
                or known['order'] > record['order']):
            raise ValueError('Invalid last-known scheduler snapshot')
        _clock(known.get('observed_at'))
    return known


def _load(directory, current_boot):
    try:
        fd = os.open('snapshot.json', os.O_RDONLY | _OPEN, dir_fd=directory)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        _io._private(info)
        if info.st_size > MAX_STATE:
            raise ValueError('Oversized scheduler state')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(MAX_STATE + 1)
        if (len(raw) > MAX_STATE or not _io._stable(info, os.fstat(fd))
                or not _io._stable(info, os.stat('snapshot.json', dir_fd=directory,
                                               follow_symlinks=False))):
            raise ValueError('Scheduler state changed')
        record = _io._json(raw)
        if (type(record.get('version')) is not int or record['version'] not in (1, 2)
                or record.get('state') not in ('known', 'unknown', 'cleared')
                or (record['version'] == 1 and record['state'] == 'cleared')
                or not _positive(record.get('order'))
                or not _io._digest(record.get('nonce'))):
            raise ValueError('Invalid scheduler state')
        binding = _valid_binding(record.get('binding'))
        known = _last_known(record)
        if record['version'] == 2:
            boundary = record.get('boundary')
            if boundary is not None and (not isinstance(boundary, dict)
                    or set(boundary) != {'kind', 'order'}
                    or boundary.get('kind') not in ('start', 'end')
                    or not _positive(boundary.get('order')) or boundary['order'] > record['order']):
                raise ValueError('Invalid lifecycle boundary')
            if ((record['state'] == 'known' and (known is None or known['order'] != record['order']))
                    or (record['state'] == 'cleared' and known is not None)
                    or (boundary and (boundary['kind'] == 'end' and known is not None
                                     or known is not None and known['order'] <= boundary['order']))):
                raise ValueError('Inconsistent scheduler state')
        if 'boot' not in binding:
            binding['boot'] = _legacy_boot(info, current_boot)
            # Legacy observations can migrate as history but never as fresh.
            if record['version'] == 2 and record['state'] == 'known':
                record['state'] = 'unknown'
        return record
    finally:
        os.close(fd)


def _fences(directory, current_boot):
    """Contended events leave immutable fences; scanning is bounded and private."""
    result = []
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= MAX_ENTRIES:
                raise ValueError('Too many scheduler state entries')
            if entry.name == 'overflow':
                raise ValueError('Scheduler event overflow')
            if not entry.name.startswith('invalid.'):
                continue
            parts = entry.name.split('.')[1:]
            boot = None
            if len(parts) == 5:
                boot = parts.pop()
                if boot != 'missed' and not _io._digest(boot):
                    raise ValueError('Invalid scheduler fence boot')
            if (len(parts) not in (1, 4) or not parts[0].isascii()
                    or not parts[0].isdigit() or not _positive(int(parts[0]))):
                raise ValueError('Invalid scheduler fence')
            fence = dict(order=int(parts[0]), name=entry.name, start=None, owner=None,
                         kind='unknown', boot=boot)
            if len(parts) == 4:
                if (not parts[1].isascii() or not parts[1].isdigit()
                        or not _positive(int(parts[1])) or not _io._digest(parts[2])
                        or parts[3] not in ('unknown', 'start', 'end')):
                    raise ValueError('Invalid scheduler fence')
                fence.update(start=int(parts[1]), owner=parts[2], kind=parts[3])
            info = entry.stat(follow_symlinks=False)
            _io._private(info)
            if info.st_size:
                raise ValueError('Invalid scheduler fence')
            if boot == 'missed':
                # Keep the veto despite wall-clock changes unless the event's
                # process ticks exceed this boot's uptime.
                uptime = time.clock_gettime(time.CLOCK_BOOTTIME)
                if fence['order'] / os.sysconf('SC_CLK_TCK') <= uptime:
                    fence['boot'] = current_boot
            elif boot is None:
                fence['boot'] = _legacy_boot(info, current_boot)
            result.append(fence)
    return result


def _fence(directory, order, binding=None, event=None):
    name = 'invalid.' + str(order)
    if binding is not None:
        kind = {'SessionStart': 'start', 'SessionEnd': 'end'}.get(event, 'unknown')
        name += '.' + str(binding['start']) + '.' + _owner(binding) + '.' + kind
        if 'boot' in binding:
            name += '.' + binding['boot']
    # Do not stat other entries here: a lock holder may retire one between
    # enumeration and stat, losing this lock-free invalidation to ENOENT.
    # Readers still validate every immutable fence and fail closed on overflow.
    with os.scandir(directory) as entries:
        for index, _entry in enumerate(entries):
            if index >= MAX_ENTRIES - 4:
                name = 'overflow'
                break
    try:
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _OPEN, 0o600,
                     dir_fd=directory)
    except FileExistsError:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        _io._private(info)
        if info.st_size:
            raise ValueError('Invalid scheduler fence')
    else:
        try:
            _io._private(os.fstat(fd))
        finally:
            os.close(fd)


def _owner_fences(fences, binding):
    identity = _owner(binding)
    return [fence for fence in fences if fence['owner'] in (None, identity)]


def _boundary(record, fences):
    boundaries = ([record['boundary']] if record and record.get('boundary') else [])
    boundaries += [dict(kind=fence['kind'], order=fence['order']) for fence in fences
                   if fence['kind'] in ('start', 'end')]
    # End wins ambiguous lifecycle ties; a strictly later Start is required.
    return max(boundaries, key=lambda value: (value['order'], value['kind'] == 'end'), default=None)


@contextmanager
def _lock(directory, write=False):
    flags = os.O_RDWR | os.O_CREAT if write else os.O_RDONLY
    fd = os.open('lock', flags | _OPEN, 0o600, dir_fd=directory)
    try:
        _io._private(os.fstat(fd))
        if os.fstat(fd).st_size:
            raise ValueError('Invalid scheduler lock')
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        if not _io._stable(os.fstat(fd), os.stat('lock', dir_fd=directory,
                                                follow_symlinks=False)):
            raise ValueError('Scheduler lock replaced')
        yield
    finally:
        os.close(fd)


def _save(directory, record):
    data = _io._canonical(record)
    if len(data) > MAX_STATE:
        raise ValueError('Oversized scheduler state')
    name = secrets.token_hex(16) + '.tmp'
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _OPEN, 0o600,
                 dir_fd=directory)
    try:
        _io._private(os.fstat(fd))
        with os.fdopen(fd, 'wb', closefd=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        os.replace(name, 'snapshot.json', src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        os.close(fd)
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass


def _counts(payload):
    crons = payload.get('session_crons')
    if not isinstance(crons, list) or len(crons) > MAX_CRONS:
        return None
    ids, recurring = set(), 0
    for cron in crons:
        if (not isinstance(cron, dict) or not _text(cron.get('id'))
                or cron['id'] in ids or not _text(cron.get('schedule'), 256)
                or type(cron.get('recurring')) is not bool):
            return None
        ids.add(cron['id'])
        recurring += int(cron['recurring'])
    # IDs, expressions, and prompt fields are not retained, even as diagnostics.
    return dict(count=len(crons), fixed_recurring_count=recurring,
                one_shot_count=len(crons) - recurring)


def capture(payload, state_dir, *, event=None, env=None, proc_root='/proc',
            hook_pid=None, now=None, config_dir=None):
    """Capture one authenticated hook observation; validation failures raise.

    env/proc_root/hook_pid/now support synthetic tests. In production these are
    the hook's environment, /proc, this process, and wall time. Ordering uses
    the hook branch's kernel start ticks, not receipt time: an older Stop can
    never override a newer event. Equal-tick events are ambiguous and invalidate.
    SubagentStop is ignored because its arrays belong to the parent session.
    All tool events invalidate, including CronCreate/Delete and ScheduleWakeup;
    only a subsequent, strictly newer main Stop can refresh known state.
    """
    if not isinstance(payload, dict):
        raise ValueError('Expected hook object')
    actual = payload.get('hook_event_name')
    if event is not None and actual is not None and event != actual:
        raise ValueError('Hook event mismatch')
    event = event if event is not None else actual
    if event == 'SubagentStop':
        return False
    if not isinstance(event, str) or event not in _INVALIDATE | {'Stop'}:
        raise ValueError('Unsupported hook event')
    session = payload.get('session_id')
    if not _io._uuid(session):
        raise ValueError('Invalid native session')
    if event == 'Stop' and (payload.get('agent_id') or payload.get('agent_transcript_path')):
        return False
    observed = _clock(time.time() if now is None else now)
    binding, order = _native_binding(os.environ if env is None else env,
                                     os.getpid() if hook_pid is None else hook_pid, proc_root)
    # A delayed hook descendant cannot renew the age of its old Stop. Linux
    # process start ticks and CLOCK_BOOTTIME share the since-boot time base.
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - order / os.sysconf('SC_CLK_TCK')
    if not math.isfinite(age) or age < 0:
        raise ValueError('Invalid hook lifetime')
    observed = _clock(observed - age)
    try:
        binding['boot'] = _boot_id()
    except (OSError, ValueError):
        # Even the exact owner tuple can recur after reboot. Do not borrow
        # the snapshot's boot identity for an event that could be newer.
        with _directory(state_dir, session, create=True) as directory:
            _fence(directory, order, dict(binding, boot='missed'), event)
        raise
    counts, source = None, None
    if event == 'Stop':
        try:
            path = _io._absolute(payload.get('transcript_path'))
            _io._absolute(payload.get('cwd'))
            with _io._source(path, session, config_dir) as (_fd, _info, source):
                pass  # Source identity only, never transcript text.
            counts = _counts(payload)
        except (OSError, ValueError, TypeError, RuntimeError):
            # Bad source evidence invalidates freshness, never proves removal.
            with _directory(state_dir, session, create=True) as directory:
                _fence(directory, order, binding, event)
            raise
    with _directory(state_dir, session, create=True) as directory:
        try:
            with _lock(directory, write=True):
                previous = _load(directory, binding['boot'])
                all_fences = _fences(directory, binding['boot'])
                fences = [f for f in all_fences if f['boot'] == binding['boot']]
                # Ticks order owners within one boot only. A new boot never
                # inherits last_known or a lifecycle boundary from a prior one.
                if (previous and binding['boot'] == previous['binding']['boot']
                        and binding != previous['binding']
                        and binding['start'] <= previous['binding']['start']):
                    return False
                if any(fence['start'] is not None and
                       (fence['start'] > binding['start'] or
                        fence['start'] == binding['start'] and fence['owner'] != _owner(binding))
                       for fence in fences):
                    return False
                same_owner = previous is not None and previous['binding'] == binding
                relevant = _owner_fences(fences, binding)
                latest = max([previous['order'] if same_owner else 0]
                             + [fence['order'] for fence in relevant])
                if order < latest:
                    return False
                known = _last_known(previous) if same_owner else None
                boundary = _boundary(previous if same_owner else None, relevant)
                if event in ('SessionStart', 'SessionEnd'):
                    candidate = dict(kind='start' if event == 'SessionStart' else 'end', order=order)
                    boundary = _boundary({'boundary': candidate},
                                         [dict(kind=boundary['kind'], order=boundary['order'])]
                                         if boundary else [])
                    known = None
                if boundary and (boundary['kind'] == 'end'
                                 or known is not None and known['order'] <= boundary['order']):
                    known = None
                authoritative = (event == 'Stop' and counts is not None and order > latest
                                 and (not boundary or boundary['kind'] == 'start'
                                      and order > boundary['order']))
                if authoritative:
                    known = dict(count=counts['count'], source=source,
                                 observed_at=observed, order=order)
                record = dict(version=2, state='known' if authoritative else
                              'unknown' if known is not None else
                              'cleared' if boundary or previous and
                              (not same_owner or previous['state'] == 'cleared') else 'unknown',
                              binding=binding, order=order, nonce=secrets.token_hex(32))
                if known is not None:
                    record['last_known'] = known
                if boundary:
                    record['boundary'] = boundary
                _save(directory, record)
                for fence in all_fences:
                    # No prior-boot hook can arrive after this durable update.
                    if (fence['boot'] != binding['boot'] or fence['order'] < order
                            or fence['start'] is not None
                            and fence['start'] < binding['start']):
                        os.unlink(fence['name'], dir_fd=directory)
                return True
        except BlockingIOError:
            _fence(directory, order, binding, event)
            return False


def has_snapshot(session, state_dir, *, now=None):
    """Inert opt-in preflight, including historical counts and clear tombstones.

    True never establishes live identity or freshness. Unknown-only records
    cannot manufacture history. The clock is validated but does not expire it.
    """
    try:
        if not _io._uuid(session):
            return False
        _clock(time.time() if now is None else now)
        with _directory(state_dir, session) as directory:
            with _lock(directory):
                # Inert preflight validates structure, not current boot identity.
                record = _load(directory, None)
                _fences(directory, None)
                return bool(record and (_last_known(record) is not None or record['state'] == 'cleared'))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
        return False


def has_recent_snapshot(session, state_dir, *, now=None):
    """Legacy preflight for fresh v2 observations; prefer has_snapshot()."""
    try:
        if not _io._uuid(session):
            return False
        observed = _clock(time.time() if now is None else now)
        with _directory(state_dir, session) as directory:
            with _lock(directory):
                boot = _boot_id()
                record = _load(directory, boot)
                known = _last_known(record) if record else None
                return bool(known and record['version'] == 2 and record['state'] == 'known'
                            and record['binding']['boot'] == boot
                            and 0 <= observed - known['observed_at'] <= MAX_AGE
                            and not any(fence['boot'] is None or
                                        (fence['boot'] == boot and fence['order'] >= record['order'])
                                        for fence in _fences(directory, boot)))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
        return False


def read_loop_observation(agent, native_pid, process_start_time, *, state_dir,
                          transcript_path=None, socket_path=None, now=None, max_age=MAX_AGE):
    """Return an internal {state, fields} envelope, without scheduler queries.

    observed carries exactly pending/count/observed_at/verified. unknown means
    unavailable/unsafe evidence; reset means a conclusively changed binding or
    lifecycle clear, allowing a caller to drop its own historical cache.
    The caller MUST freshly verify agent.{server,pane,terminal,session,cli}
    against the native pane and supply its exact main PID. Terminal association
    is a caller check because hooks do not carry it. Process start is checked
    around IO; only latest authoritative observations up to 30s old are verified.
    """
    unknown = dict(state='unknown', fields={})
    result = unknown
    try:
        if (not isinstance(agent, dict) or agent.get('cli') != 'claude'
                or not _io._uuid(agent.get('session')) or not _text(agent.get('server'))
                or not re.fullmatch(r'w[0-9]+:p[0-9]+', agent.get('pane') or '')
                or not _text(agent.get('terminal')) or not _positive(native_pid)):
            return unknown
        observed = _clock(time.time() if now is None else now)
        if type(max_age) not in (int, float) or not math.isfinite(max_age) or not 0 <= max_age <= 600:
            return unknown
        start = process_start_time(native_pid)
        if not _positive(start):
            return unknown
        with _directory(state_dir, agent['session']) as directory:
            with _lock(directory):
                boot = _boot_id()
                record = _load(directory, boot)
                if not record:
                    return unknown
                binding = record['binding']
                all_fences = _fences(directory, boot)
                # An undated invalidation can suppress freshness, but its
                # ticks must not block a new observation on this boot.
                uncertain = any(f['boot'] is None for f in all_fences)
                fences = [f for f in all_fences if f['boot'] == boot]
                expected = dict(server=agent['server'], pane=agent['pane'], boot=boot,
                                pid=native_pid, start=start, uid=os.getuid())
                relevant = _owner_fences(fences, binding)
                boundary = _boundary(record, relevant)
                known = _last_known(record)
                changed = (any(binding[key] != value for key, value in expected.items())
                           or socket_path is not None and binding['socket'] != socket_path
                           or any(fence['start'] is not None and
                                  (fence['start'] > binding['start'] or
                                   fence['start'] == binding['start'] and fence['owner'] != _owner(binding))
                                  for fence in fences))
                cleared = (record['state'] == 'cleared' or boundary is not None
                           and (boundary['kind'] == 'end' or known is None
                                or boundary['order'] >= known['order']))
                if changed or cleared:
                    # A validated lifecycle/owner clear does not depend on a
                    # transcript still being available after that session ends.
                    result = dict(state='reset', fields={})
                elif known is not None:
                    with _io._source(transcript_path, agent['session']) as (_fd, _info, source):
                        if known['source'] != source:
                            result = dict(state='reset', fields={})
                        else:
                            sampled = known['observed_at']
                            if observed < sampled:
                                return unknown
                            verified = (not uncertain and record['version'] == 2 and record['state'] == 'known'
                                        and observed - sampled <= min(max_age, MAX_AGE)
                                        and not any(fence['order'] >= known['order'] for fence in relevant))
                            result = dict(state='observed', fields=dict(
                                pending=known['count'] > 0, count=known['count'],
                                observed_at=datetime.fromtimestamp(sampled, timezone.utc).isoformat(),
                                verified=verified))
        after = process_start_time(native_pid)
        if not _positive(after):
            return unknown
        if after != start:
            return dict(state='reset', fields={})
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
        return unknown


def read_loop_status(*args, **kwargs):
    """Return exactly {pending, count, observed_at, verified}, or {}.

    Historical positive and zero snapshots do not expire while their exact live
    owner/source matches. Generic invalidations only remove verified freshness.
    Use read_loop_observation() to distinguish reset from temporary unavailability.
    """
    observation = read_loop_observation(*args, **kwargs)
    return observation['fields'] if observation['state'] == 'observed' else {}


class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('Invalid hook arguments')


def main(argv=None):
    """Silent observer: no hook output or nonzero code can affect native work."""
    try:
        parser = _Arguments(add_help=False)
        parser.add_argument('--state-dir', required=True)
        parser.add_argument('--event')
        options = parser.parse_args(sys.argv[1:] if argv is None else argv)
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            return 0
        capture(_io._json(raw), options.state_dir, event=options.event)
    except (OSError, ValueError, TypeError, UnicodeError, RuntimeError, RecursionError, OverflowError):
        pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
