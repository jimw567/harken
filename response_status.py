"""Optional native status-line capture; no configuration or server imports.

Only explicit capture() or main() calls write files. Reader methods never create
state. Fields describe a snapshot sampled after a saved response, not live cache
state or the cost of that response. Missing or ambiguous evidence stays missing.
"""
import argparse
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import time
import unicodedata
import uuid


MAX_INPUT = 256 * 1024
MAX_TRANSCRIPT = 2 * 1024 * 1024
MAX_STATE = 1024 * 1024
MAX_RECORDS = 128
MAX_RESPONSE_AGE = 120
_USAGE_KEYS = ('input_tokens', 'output_tokens', 'cache_creation_input_tokens',
               'cache_read_input_tokens')
_EMPTY_REVISION = hashlib.sha256(b'{}').hexdigest()
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_NONBLOCK = getattr(os, 'O_NONBLOCK', 0)
_HIDDEN = ('<task-notification>', '<system-reminder>', '<local-command-stdout>',
           '<local-command-caveat>', '<command-name>')


def _string(value, limit=120):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and bool(value.strip()) and value.isprintable()
            and not any(unicodedata.category(c).startswith('C') for c in value))


def _number(value, upper):
    return (type(value) in (int, float) and 0 <= value <= upper
            and math.isfinite(value))


def public_fields(raw):
    """Return only individually valid public fields; never coerce values."""
    if not isinstance(raw, Mapping):
        return {}
    result = {}
    if _string(raw.get('model')) and raw['model'] != '<synthetic>':
        result['model'] = raw['model']
    for key, bound in (('context_used_percentage', 100), ('session_cost_usd', 1e9)):
        if _number(raw.get(key), bound):
            result[key] = raw[key]
    tokens = raw.get('context_input_tokens')
    if type(tokens) is int and 0 <= tokens <= 10**12:
        result['context_input_tokens'] = tokens
    if type(raw.get('cache_state')) is str and raw['cache_state'] in ('warm', 'cold'):
        result['cache_state'] = raw['cache_state']
    return result


def input_context_tokens(usage):
    """Saved input context includes uncached input and cache reads/writes, not output."""
    keys = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')
    if (not isinstance(usage, Mapping) or any(type(usage.get(key)) is not int
            or not 0 <= usage[key] <= 10**12 for key in keys)):
        return None
    total = sum(usage[key] for key in keys)
    return total if total <= 10**12 else None


def fingerprint(message):
    """Hash exactly the saved display [id, text, timestamp], as the server does."""
    raw = json.dumps([message.get('id'), message['text'], message.get('timestamp')],
                     ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('ascii')


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in '0123456789abcdef' for c in value))


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _constant(_value):
    raise ValueError('Non-finite JSON constant')


def _json(data):
    # Strict UTF-8 also rejects UTF-16, BOMs, and replacement-decoded bytes.
    value = json.loads(data.decode('utf-8'), object_pairs_hook=_pairs,
                       parse_constant=_constant)
    if not isinstance(value, dict):
        raise ValueError('Expected JSON object')
    return value


def _absolute(path):
    path = os.fspath(path)
    if (not isinstance(path, str) or not path.startswith('/') or path.startswith('//')
            or len(path) > 4096 or os.path.normpath(path) != path
            or not _string(path, 4096)):
        raise ValueError('Invalid absolute path')
    return path


@contextmanager
def _directory(path):
    """Walk with directory descriptors; reject symlinks in every component."""
    path = _absolute(path)
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW | _NONBLOCK)
    try:
        for component in path.split('/')[1:]:
            if not component:
                continue
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW
                            | _NONBLOCK, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _private(info, directory=False):
    mode = stat.S_IMODE(info.st_mode)
    if (info.st_uid != os.getuid()
            or (not stat.S_ISDIR(info.st_mode) if directory else
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)
            or mode != (0o700 if directory else 0o600)):
        raise ValueError('Unsafe private state')


def _stable(before, after):
    return ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
             before.st_ctime_ns) ==
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
             after.st_ctime_ns))


def _config_root(config_dir=None):
    value = config_dir if config_dir is not None else os.environ.get('CLAUDE_CONFIG_DIR')
    return _absolute(os.fspath(value) if value is not None else str(Path.home() / '.claude'))


def _root_identity(path):
    info = os.stat(path)
    alias = os.lstat(path)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or (stat.S_ISLNK(alias.st_mode) and alias.st_uid != os.getuid())):
        raise ValueError('Unsafe configured source root')
    return (info.st_dev, info.st_ino, alias.st_dev, alias.st_ino,
            alias.st_mtime_ns, alias.st_ctime_ns)


@contextmanager
def _source_path(path, config_dir=None):
    """Resolve only the user-configured root alias, never project/file links.

    Canonical and configured spellings share one source binding. Pin both the
    alias and resolved root around the read, then retain descriptor-based
    O_NOFOLLOW traversal below that root. Generic reader paths outside the
    configured root still use the original strict no-symlink policy.
    """
    path = _absolute(path)
    configured = _config_root(config_dir)
    try:
        physical = _absolute(str(Path(configured).resolve(strict=True)))
    except (OSError, RuntimeError):
        if config_dir is not None or path.startswith(configured + '/projects/'):
            raise ValueError('Configured source root unavailable') from None
        yield path
        return
    prefixes = (configured + '/projects/', physical + '/projects/')
    prefix = next((value for value in prefixes if path.startswith(value)), None)
    if prefix is None:
        if config_dir is not None:
            raise ValueError('Transcript outside configured projects')
        yield path
        return
    identity = _root_identity(configured)
    canonical = physical + '/projects/' + path[len(prefix):]
    # Re-resolve after pinning identity so a concurrent root move cannot bless
    # a different directory under a stale alias identity.
    if str(Path(configured).resolve(strict=True)) != physical:
        raise ValueError('Configured source root changed')
    yield canonical
    if (str(Path(configured).resolve(strict=True)) != physical
            or _root_identity(configured) != identity):
        raise ValueError('Configured source root changed')


@contextmanager
def _source(path, session, config_dir=None):
    path = _absolute(path)
    if not _uuid(session) or os.path.basename(path) != session + '.jsonl':
        raise ValueError('Unbound source')
    with _source_path(path, config_dir) as canonical:
        with _directory(os.path.dirname(canonical)) as parent:
            fd = os.open(os.path.basename(canonical), os.O_RDONLY | _NOFOLLOW | _NONBLOCK,
                         dir_fd=parent)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1):
                    raise ValueError('Unsafe source')
                binding = hashlib.sha256(_canonical([session, canonical, info.st_dev,
                                                     info.st_ino])).hexdigest()
                yield fd, info, binding
                if not _stable(info, os.fstat(fd)) or not _stable(
                        info, os.stat(os.path.basename(canonical), dir_fd=parent,
                                      follow_symlinks=False)):
                    raise ValueError('Source changed')
            finally:
                os.close(fd)


class _Snapshot(dict):
    """Opaque binding travels with the mapping, preventing cross-source reuse."""
    def __init__(self, binding=None, records=None):
        super().__init__(records or {})
        self.binding = binding


class Store:
    """Private, bounded snapshots in an existing owner-only root outside HOME.

    Construction and reads are inert; writes create only response-status children.
    """
    def __init__(self, state_dir):
        self.state_dir = os.fspath(state_dir)

    @contextmanager
    def _directory(self, create=False):
        path = _absolute(self.state_dir)
        home = _absolute(str(Path.home()))
        if os.path.commonpath([path, home]) == home:
            raise ValueError('State directory must be outside the home directory')
        with _directory(path) as base:
            _private(os.fstat(base), directory=True)
            if create:
                try:
                    os.mkdir('response-status', 0o700, dir_fd=base)
                except FileExistsError:
                    pass
            fd = os.open('response-status', os.O_RDONLY | os.O_DIRECTORY
                         | _NOFOLLOW | _NONBLOCK, dir_fd=base)
            try:
                _private(os.fstat(fd), directory=True)
                yield fd
            finally:
                os.close(fd)

    @staticmethod
    def _name(session):
        return hashlib.sha256(session.encode('ascii')).hexdigest()

    @staticmethod
    def _load(directory, name, binding):
        try:
            fd = os.open(name + '.json', os.O_RDONLY | _NOFOLLOW | _NONBLOCK,
                         dir_fd=directory)
        except FileNotFoundError:
            return {}
        try:
            info = os.fstat(fd)
            _private(info)
            if info.st_size > MAX_STATE:
                raise ValueError('Oversized state')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                data = stream.read(MAX_STATE + 1)
            if len(data) > MAX_STATE or not _stable(info, os.fstat(fd)):
                raise ValueError('Unstable state')
            if not _stable(info, os.stat(name + '.json', dir_fd=directory,
                                        follow_symlinks=False)):
                raise ValueError('Replaced state')
            raw = _json(data)
            records = raw.get('records')
            if (type(raw.get('version')) is not int or raw['version'] != 1
                    or raw.get('binding') != binding or not isinstance(records, dict)
                    or len(records) > MAX_RECORDS):
                raise ValueError('Unbound state')
            accepted = {}
            for key, record in records.items():
                if not _uuid(key) or not isinstance(record, dict):
                    continue
                fields = public_fields(record.get('fields'))
                if (_digest(record.get('fingerprint')) and fields
                        and _number(record.get('sampled_at'), 1e12)):
                    accepted[key] = dict(fingerprint=record['fingerprint'], fields=fields,
                                         sampled_at=record['sampled_at'])
            return accepted
        finally:
            os.close(fd)

    def snapshot(self, agent, path):
        """Return (opaque revision, bound records); missing/unsafe state is empty."""
        try:
            if agent.get('cli', 'claude') != 'claude':
                return _EMPTY_REVISION, _Snapshot()
            with _source(path, agent.get('session')) as (_fd, _info, binding):
                with self._directory() as directory:
                    records = self._load(directory, self._name(agent['session']), binding)
            if not records:
                return _EMPTY_REVISION, _Snapshot(binding)
            revision = hashlib.sha256(_canonical(records)).hexdigest()
            return revision, _Snapshot(binding, records)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
            return _EMPTY_REVISION, _Snapshot()

    def decorate(self, agent, path, result, snapshot_mapping=None):
        """Copy messages, merging fields only into a parser-marked final response.

        A supplied mapping must be the bound mapping returned by snapshot().
        No status, activity, readiness, prose, or receipt data is synthesized.
        """
        output = dict(result)
        output['messages'] = [dict(message) for message in result.get('messages', [])]
        for message in output['messages']:
            if isinstance(message.get('response_status'), dict):
                message['response_status'] = dict(message['response_status'])
        try:
            if agent.get('cli', 'claude') != 'claude':
                return output
            if snapshot_mapping is None:
                _, snapshot_mapping = self.snapshot(agent, path)
            if not isinstance(snapshot_mapping, _Snapshot) or not snapshot_mapping:
                return output
            with _source(path, agent.get('session')) as (_fd, _info, binding):
                if snapshot_mapping.binding != binding:
                    return output
                for message in output['messages']:
                    if (message.get('role') != 'assistant' or message.get('kind') == 'command'
                            or not isinstance(message.get('response_status'), dict)
                            or not isinstance(message.get('text'), str)
                            or not message['text'].strip()):
                        continue
                    record = snapshot_mapping.get(message.get('id'))
                    if (isinstance(record, dict)
                            and record.get('fingerprint') == fingerprint(message)):
                        message['response_status'].update(public_fields(record.get('fields')))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
            # Do not return fields tentatively merged before a source race failed.
            return self._copy_result(result)
        return output

    @staticmethod
    def _copy_result(result):
        output = dict(result)
        output['messages'] = [dict(m, **({'response_status': dict(m['response_status'])}
                                       if isinstance(m.get('response_status'), dict) else {}))
                              for m in result.get('messages', [])]
        return output

    def _save(self, session, binding, message_id, record):
        name = self._name(session)
        with self._directory(create=True) as directory:
            lock = os.open(name + '.lock', os.O_CREAT | os.O_RDWR | _NOFOLLOW
                           | _NONBLOCK, 0o600, dir_fd=directory)
            try:
                _private(os.fstat(lock))
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if not _stable(os.fstat(lock), os.stat(name + '.lock', dir_fd=directory,
                                                      follow_symlinks=False)):
                    return False
                records = self._load(directory, name, binding)
                if message_id in records:
                    return False  # Even changed metrics or prose cannot overwrite a UUID.
                records[message_id] = record
                records = dict(list(records.items())[-MAX_RECORDS:])
                # Preserve insertion order on disk; normalize separately for revisions.
                data = json.dumps(dict(version=1, binding=binding, records=records),
                                  ensure_ascii=True, separators=(',', ':'),
                                  allow_nan=False).encode('ascii')
                if len(data) > MAX_STATE:
                    return False
                temporary = name + '.' + secrets.token_hex(16) + '.tmp'
                fd = None
                try:
                    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                                 | _NOFOLLOW | _NONBLOCK, 0o600, dir_fd=directory)
                    _private(os.fstat(fd))
                    with os.fdopen(fd, 'wb', closefd=False) as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(fd)
                    os.close(fd)
                    fd = None
                    os.replace(temporary, name + '.json', src_dir_fd=directory,
                               dst_dir_fd=directory)
                    os.fsync(directory)
                finally:
                    if fd is not None:
                        os.close(fd)
                    try:
                        os.unlink(temporary, dir_fd=directory)
                    except FileNotFoundError:
                        pass
                return True
            finally:
                os.close(lock)


def _usage(raw):
    if (not isinstance(raw, dict) or any(type(raw.get(key)) is not int
            or not 0 <= raw[key] <= 10**12 for key in _USAGE_KEYS)):
        return None
    return tuple(raw[key] for key in _USAGE_KEYS)


def _prose(content):
    if not isinstance(content, list):
        return None
    texts = []
    for block in content:
        if not isinstance(block, dict):
            return None
        if block.get('type') == 'text' and isinstance(block.get('text'), str):
            texts.append(block['text'])
        elif block.get('type') not in ('thinking', 'redacted_thinking'):
            return None
    text = '\n'.join(texts)
    # The server's display_text is the identity for this deliberately narrow subset.
    if (not text.strip() or text.lstrip().startswith(_HIDDEN)
            or any((unicodedata.category(c).startswith('C') and c not in '\n\t')
                   for c in text)):
        return None
    return text[:64000]


def _ordinary_user(row):
    if row.get('type') != 'user' or row.get('isMeta') or row.get('isCompactSummary'):
        return False
    content = row.get('message', {}).get('content')
    if isinstance(content, list):
        if not content or any(not isinstance(b, dict) or b.get('type') != 'text'
                              or not isinstance(b.get('text'), str) for b in content):
            return False
        content = '\n'.join(b['text'] for b in content)
    return (isinstance(content, str) and bool(content.strip())
            and not content.lstrip().startswith(('/',) + _HIDDEN))


def _completion_notice(row):
    """A saved native task notice may start its own prompt-correlated turn.

    It is correlation evidence only, never a user instruction or send permission.
    Arbitrary reminders and local command output are not accepted here.
    """
    if (row.get('type') != 'user' or row.get('isMeta') or row.get('isCompactSummary')
            or not _uuid(row.get('promptId'))):
        return False
    content = row.get('message', {}).get('content')
    if isinstance(content, list):
        if not content or any(not isinstance(block, dict) or block.get('type') != 'text'
                              or not isinstance(block.get('text'), str) for block in content):
            return False
        content = '\n'.join(block['text'] for block in content)
    if not isinstance(content, str):
        return False
    text = content.strip()
    return text.startswith('<task-notification>') and text.endswith('</task-notification>')


def _final(data, session, prompt, now, diagnostic=None):
    def reject(reason):
        if diagnostic is not None:
            diagnostic['reason'] = reason
        return None
    rows, by_id = [], {}
    for line in data.split(b'\n')[:-1]:  # Never trust an incomplete trailing record.
        if not line:
            continue
        row = _json(line)
        if not row.get('uuid') or row.get('isSidechain'):
            continue
        if (not _uuid(row['uuid']) or row['uuid'] in by_id
                or row.get('sessionId') != session):
            return reject('row_identity_mismatch')
        rows.append(row)
        by_id[row['uuid']] = row
    if not rows:
        return reject('no_saved_rows')
    final = rows[-1]
    # Native stop hooks and duration accounting are saved AFTER the answer.
    # Follow only these exact linked bookkeeping shapes, never arbitrary user,
    # tool, attachment or unknown system rows that could hide continued work.
    bookkeeping_seen = set()
    trailing_index = len(rows) - 1
    while (final.get('type') == 'system' and final.get('subtype') in ('turn_duration', 'stop_hook_summary')):
        if final['uuid'] in bookkeeping_seen or (final.get('subtype') == 'stop_hook_summary'
                and final.get('preventedContinuation') is not False):
            return None
        bookkeeping_seen.add(final['uuid'])
        previous = by_id.get(final.get('parentUuid'))
        trailing_index -= 1
        if previous is None or trailing_index < 0 or rows[trailing_index] is not previous:
            return reject('noncontiguous_bookkeeping')
        final = previous
    message = final.get('message')
    if (final.get('type') != 'assistant' or final.get('isMeta')
            or final.get('isCompactSummary') or not isinstance(message, dict)
            or message.get('stop_reason') != 'end_turn'):
        return reject('not_final_assistant')
    native_id = message.get('id')
    if native_id is not None:
        siblings = [r for r in rows if isinstance(r.get('message'), dict)
                    and r['message'].get('id') == native_id]
        if not _string(native_id, 256) or not siblings or siblings[-1] is not final:
            return None
        # A single API response may be serialized as linked thinking-only rows
        # followed by its one prose row. Require exact model/usage agreement and
        # adjacency; duplicated prose, tool calls or detached siblings stay out.
        previous = siblings[0].get('parentUuid')
        for sibling in siblings:
            content = sibling['message'].get('content')
            if (sibling.get('type') != 'assistant' or sibling.get('isMeta')
                    or sibling.get('isCompactSummary') or sibling.get('parentUuid') != previous
                    or sibling['message'].get('model') != message.get('model')
                    or _usage(sibling['message'].get('usage')) != _usage(message.get('usage'))
                    or sibling['message'].get('stop_reason') not in (None, 'end_turn')
                    or (sibling is not final and (not isinstance(content, list) or not content
                        or any(not isinstance(block, dict) or block.get('type') not in
                               ('thinking', 'redacted_thinking') for block in content)))):
                return None
            previous = sibling['uuid']
    text = _prose(message.get('content'))
    stamp = final.get('timestamp')
    if text is None or not isinstance(stamp, str) or not _string(stamp, 120):
        return reject('unsupported_prose_or_timestamp')
    try:
        parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            return None
        seconds = parsed.timestamp()
        if not math.isfinite(seconds) or not 0 <= now - seconds <= MAX_RESPONSE_AGE:
            return reject('response_not_recent')
    except (ValueError, OverflowError, OSError):
        return None
    seen = {final['uuid']}
    current = by_id.get(final.get('parentUuid'))
    while current is not None:
        if current['uuid'] in seen or current.get('isCompactSummary'):
            return None
        seen.add(current['uuid'])
        if _ordinary_user(current) or _completion_notice(current):
            if current.get('promptId') != prompt:
                if diagnostic is not None:
                    value = current.get('promptId')
                    diagnostic['saved_prompt_hash'] = hashlib.sha256(value.encode()).hexdigest() if isinstance(value, str) else None
                return reject('prompt_mismatch')
            return final, dict(id=final['uuid'], text=text, timestamp=stamp)
        current = by_id.get(current.get('parentUuid'))
    return reject('prompt_ancestor_unavailable')


def _payload_fields(payload, saved_model=None):
    model = payload.get('model')
    model = model if isinstance(model, dict) else {}
    window = payload.get('context_window')
    window = window if isinstance(window, dict) else {}
    cost = payload.get('cost')
    cost = cost if isinstance(cost, dict) else {}
    cache = payload.get('prompt_cache')
    cache = cache if isinstance(cache, dict) else {}
    label = model.get('display_name')
    raw = dict(model=label if _string(label) and label != '<synthetic>'
               else saved_model or model.get('id'),
               context_used_percentage=window.get('used_percentage'),
               context_input_tokens=input_context_tokens(window.get('current_usage')),
               session_cost_usd=cost.get('total_cost_usd'))
    if cache.get('caching_observed') is True and type(cache.get('warm')) is bool:
        raw['cache_state'] = 'warm' if cache['warm'] else 'cold'
    return public_fields(raw)


def capture(payload, state_dir, config_dir=None, *, diagnostic=None):
    """Try one evidence-bound capture. Return False without logging private data.

    config_dir defaults to the effective absolute CLAUDE_CONFIG_DIR, otherwise
    ~/.claude. Only a named transcript beneath its projects directory is read.
    A recent final response, exact prompt, model, and usage agreement are required.
    """
    def note(reason, **fields):
        if diagnostic is not None:
            diagnostic.update(reason=reason, **fields)
    try:
        if not isinstance(payload, dict):
            note('invalid_payload')
            return False
        session, prompt = payload.get('session_id'), payload.get('prompt_id')
        note('invalid_identity', session_valid=_uuid(session), prompt_valid=_uuid(prompt),
             version_present=_string(payload.get('version')),
             native_prompt_hash=hashlib.sha256(prompt.encode()).hexdigest() if isinstance(prompt, str) else None)
        if not _uuid(session) or not _uuid(prompt) or not _string(payload.get('version')):
            return False
        config_dir = _config_root(config_dir)
        path = _absolute(payload.get('transcript_path'))
        window = payload.get('context_window')
        usage = _usage(window.get('current_usage')) if isinstance(window, dict) else None
        model = payload.get('model')
        if (not usage or not any(usage) or not isinstance(model, dict)
                or not _string(model.get('id'))):
            note('missing_usage_or_model', usage_present=usage is not None, usage_nonzero=bool(usage and any(usage)),
                 model_present=isinstance(model, dict), model_id_valid=isinstance(model, dict) and _string(model.get('id')),
                 native_usage=list(usage) if usage is not None else None)
            return False
        note('source_unavailable', native_model_id=model['id'])
        with _source(path, session, config_dir) as (fd, info, binding):
            start = max(0, info.st_size - MAX_TRANSCRIPT)
            os.lseek(fd, start, os.SEEK_SET)
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                data = stream.read(MAX_TRANSCRIPT)
            if start:
                newline = data.find(b'\n')
                data = data[newline + 1:] if newline >= 0 else b''
            now = time.time()
            note('final_unmatched')
            if diagnostic is not None:
                diagnostic['native_usage'] = list(usage)
            matched = _final(data, session, prompt, now, diagnostic=diagnostic)
            if matched is None:
                return False
            final, display = matched
            saved = final['message']
            saved_model = saved.get('model')
            # Some native gateways preserve catalog capitalization in statusLine
            # but lowercase the same ID in saved responses. Permit case only,
            # never aliases, changed versions, suffix stripping or substitutions.
            model_match = (isinstance(saved_model, str) and saved_model.isascii()
                           and model['id'].isascii() and saved_model.lower() == model['id'].lower())
            usage_match = _usage(saved.get('usage')) == usage
            if not model_match or not usage_match:
                saved_usage = _usage(saved.get('usage'))
                note('usage_or_model_mismatch', model_match=model_match, usage_match=usage_match,
                     saved_model_id=saved.get('model') if _string(saved.get('model')) else None,
                     input_match=saved_usage is not None and saved_usage[0] == usage[0],
                     output_match=saved_usage is not None and saved_usage[1] == usage[1],
                     cache_write_match=saved_usage is not None and saved_usage[2] == usage[2],
                     cache_read_match=saved_usage is not None and saved_usage[3] == usage[3])
                return False
            # Check both the descriptor and current pathname before any state write.
            if (not _stable(info, os.fstat(fd))
                    or not _stable(info, os.stat(path, follow_symlinks=False))):
                return False
            fields = _payload_fields(payload, saved['model'])
        note('storage_unavailable')
        stored = Store(state_dir)._save(session, binding, display['id'],
                                      dict(fingerprint=fingerprint(display), fields=fields,
                                           sampled_at=now))
        note('captured' if stored else 'unchanged_or_busy')
        return stored
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
            RecursionError, OverflowError):
        return False


def _write_diagnostic(payload, state_dir, diagnostic):
    """Replace one bounded metadata-only diagnostic per native session.

    No raw input, prose, path, session/prompt ID, or exception text is retained.
    This must never interfere with the existing terminal renderer.
    """
    session = payload.get('session_id') if isinstance(payload, dict) else None
    if not _uuid(session):
        return
    try:
        allowed = {'reason', 'session_valid', 'prompt_valid', 'version_present',
                   'usage_present', 'usage_nonzero', 'model_present', 'model_id_valid', 'model_match', 'usage_match',
                   'input_match', 'output_match', 'cache_write_match', 'cache_read_match',
                   'native_prompt_hash', 'saved_prompt_hash', 'native_usage', 'native_model_id', 'saved_model_id'}
        record = {key: value for key, value in diagnostic.items() if key in allowed}
        record['sampled_at'] = time.time()
        data = _canonical(record)
        if len(data) > 1024:
            return
        with Store(state_dir)._directory(create=True) as directory:
            reason = diagnostic.get('reason')
            suffix = '.mismatch' if reason == 'usage_or_model_mismatch' else '.prompt-mismatch' if reason == 'prompt_mismatch' else '.diagnostic'
            name = Store._name(session) + suffix
            try:
                old = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                _private(old)
            temporary = name + '.' + secrets.token_hex(16) + '.tmp'
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass
    except (OSError, ValueError, TypeError, RuntimeError):
        pass


class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('Invalid arguments')


def main(argv=None):
    """Optional entrypoint. Only an explicit '-- command args' runs a child.

    The bounded original stdin bytes are forwarded once, unchanged, with no shell.
    Child stdout/stderr are inherited, preserving an existing terminal status line.
    """
    try:
        argv = list(sys.argv[1:] if argv is None else argv)
        if (len(argv) > 132 or sum(len(a.encode('utf-8')) for a in argv) > 32768
                or any('\x00' in a for a in argv)):
            raise ValueError('Oversized arguments')
        split = argv.index('--') if '--' in argv else len(argv)
        command = argv[split + 1:] if split < len(argv) else []
        parser = _Arguments(prog='harken-statusline', add_help=False)
        parser.add_argument('--state-dir', required=True)
        options = parser.parse_args(argv[:split])
        _absolute(options.state_dir)
        if split < len(argv) and not command:
            raise ValueError('Empty command')
    except (ValueError, TypeError, UnicodeError):
        print('Status snapshot: invalid arguments.', file=sys.stderr)
        return 2
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if not isinstance(raw, bytes) or len(raw) > MAX_INPUT:
        print('Status snapshot: input exceeds limit.', file=sys.stderr)
        return 1  # Never forward truncated input to the chained command.
    payload = {}
    try:
        payload = _json(raw)
        diagnostic = {}
        capture(payload, options.state_dir, diagnostic=diagnostic)
        _write_diagnostic(payload, options.state_dir, diagnostic)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        pass  # A malformed snapshot must not break the existing status line.
    if command:
        try:
            return subprocess.run(command, input=raw, shell=False, timeout=5).returncode
        except (OSError, ValueError, subprocess.SubprocessError):
            print('Status snapshot: downstream command unavailable.', file=sys.stderr)
            return 1
    fields = _payload_fields(payload)
    parts = []
    if 'model' in fields:
        parts.append('Model: ' + fields['model'].encode('ascii', 'backslashreplace').decode('ascii'))
    if 'context_used_percentage' in fields:
        parts.append('Context: %g%%' % fields['context_used_percentage'])
    if 'session_cost_usd' in fields:
        parts.append('Session cost: $%g' % fields['session_cost_usd'])
    if 'cache_state' in fields:
        parts.append('Cache snapshot: ' + fields['cache_state'])
    print(' | '.join(parts) or 'Status snapshot unavailable.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
