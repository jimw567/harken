"""Read-only, content-pinned code exports from an explicitly configured inbox.

Only <configured inbox>/<configured project key>/code.json is opened. Repository
paths are display metadata, never host paths. There is no discovery, fallback,
producer integration, write, subprocess, network, or model call in this module.
"""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import re
import stat
import unicodedata


MAX_MANIFEST = 2 * 1024 * 1024
MAX_SOURCES = 32
MAX_REFERENCES = 128
MAX_TEXT = 256 * 1024
MAX_LINES = 20000
MAX_INTEGER = 9007199254740991
_DIGEST = re.compile(r'[a-f0-9]{64}')
_REVISION = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})')
_LANGUAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_+.-]{0,31}')
_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
_REQUIRED = frozenset(('id', 'path', 'revision', 'language', 'text', 'start_line',
                       'total_lines', 'complete'))
_IDENTITY = ('id', 'session', 'server', 'pane', 'terminal', 'project')
_EMPTY_REVISION = hashlib.sha256(b'code-viewer:unavailable').hexdigest()
_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError,
           OverflowError)


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('ascii')


def source_id(record):
    """SHA256 canonical complete record excluding id; no normalization/coercion.

    Recipe: json.dumps(record_without_id, ensure_ascii=True, sort_keys=True,
    separators=(',', ':'), allow_nan=False).encode('ascii'), then SHA256 hex.
    Optional pr_number, if supplied, participates in the ID.
    """
    if not isinstance(record, dict):
        raise ValueError('Source record required')
    return hashlib.sha256(_canonical({k: v for k, v in record.items() if k != 'id'})).hexdigest()


def line_count(text):
    """Split only on LF, ignoring one terminal empty segment; empty text is zero.

    CR and Unicode separators are retained, not normalized. This matches browser
    text.split('\\n') with one final empty segment removed.
    """
    return text.count('\n') + (1 if text and not text.endswith('\n') else 0)


def _text(value, limit, *, multiline=False, empty=False):
    if not isinstance(value, str) or (not empty and not value) or len(value) > limit:
        return False
    if any(unicodedata.category(c).startswith('C') and
           (not multiline or c not in '\t\r\n') for c in value):
        return False
    return len(value.encode('utf-8')) <= limit


def _path(value):
    return (_text(value, 512) and not any(c in value for c in '\\:?#')
            and all(part not in ('', '.', '..') for part in value.split('/'))
            and not any(c.isspace() and c != ' ' for c in value))


def binding(agent):
    """Exact live identity used around all reads, including project and terminal."""
    if (not isinstance(agent, dict) or any(not _text(agent.get(k), 4096) for k in _IDENTITY)
            or not _DIGEST.fullmatch(agent['id'])):
        return None
    return tuple(agent[k] for k in _IDENTITY) + (agent.get('cli', 'claude'),
                                                agent.get('conversation'))


def _integer(value, minimum=0, maximum=MAX_INTEGER):
    return type(value) is int and minimum <= value <= maximum


def _source(raw):
    if (not isinstance(raw, dict) or not _REQUIRED <= set(raw)
            or set(raw) - _REQUIRED - {'pr_number'} or not _path(raw.get('path'))
            or not isinstance(raw.get('id'), str) or not _DIGEST.fullmatch(raw['id'])
            or not isinstance(raw.get('revision'), str) or not _REVISION.fullmatch(raw['revision'])
            or not isinstance(raw.get('language'), str) or not _LANGUAGE.fullmatch(raw['language'])
            or not _text(raw.get('text'), MAX_TEXT, multiline=True, empty=True)
            or not _integer(raw.get('start_line'), 1) or not _integer(raw.get('total_lines'))
            or type(raw.get('complete')) is not bool
            or ('pr_number' in raw and not _integer(raw['pr_number'], 1, 9999999999))):
        raise ValueError('Invalid code source')
    count = line_count(raw['text'])
    if (count > MAX_LINES or (not raw['complete'] and count == 0)
            or raw['start_line'] + count - 1 > raw['total_lines']
            or (raw['complete'] and (raw['start_line'] != 1 or raw['total_lines'] != count))
            or raw['id'] != source_id(raw)):
        raise ValueError('Invalid code range or content identity')
    return dict(raw)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('Non-finite JSON constant')


def validate_manifest(data, repository):
    """Validate a complete export or reject it as a unit, including all IDs."""
    raw = json.loads(data.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_constant)
    if (not isinstance(raw, dict) or set(raw) != {'schema_version', 'repository', 'sources', 'references'}
            or type(raw['schema_version']) is not int or raw['schema_version'] != 1
            or raw['repository'] != repository or not isinstance(raw['sources'], list)
            or len(raw['sources']) > MAX_SOURCES or not isinstance(raw['references'], list)
            or len(raw['references']) > MAX_REFERENCES):
        raise ValueError('Invalid code manifest')
    sources, references, seen = {}, [], set()
    for item in raw['sources']:
        source = _source(item)
        if source['id'] in sources:
            raise ValueError('Duplicate code source')
        sources[source['id']] = source
    for item in raw['references']:
        if (not isinstance(item, dict) or set(item) != {'message_id', 'text_sha256', 'label', 'line', 'source'}
                or not _text(item.get('message_id'), 256) or not _integer(item.get('line'), 1)
                or not isinstance(item.get('text_sha256'), str) or not _DIGEST.fullmatch(item['text_sha256'])
                or not isinstance(item.get('source'), str) or item['source'] not in sources):
            raise ValueError('Invalid code reference')
        source = sources[item['source']]
        if (item['label'] != source['path'] + ':' + str(item['line'])
                or not source['start_line'] <= item['line'] < source['start_line'] + line_count(source['text'])):
            raise ValueError('Unbound code reference')
        identity = (item['message_id'], item['text_sha256'], item['label'])
        if identity in seen:
            raise ValueError('Duplicate or ambiguous code reference')
        seen.add(identity)
        references.append(dict(item))
    return sources, references


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _private(info, directory=False):
    if (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
            or (not stat.S_ISDIR(info.st_mode) if directory else
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)):
        raise ValueError('Unsafe code export')


@contextmanager
def _directory(path):
    """NOFOLLOW on every absolute component; private policy begins at inbox."""
    if (not _text(path, 4096) or not path.startswith('/') or path.startswith('//')
            or os.path.normpath(path) != path or path == '/'):
        raise ValueError('Invalid configured inbox')
    descriptors, entries = [], []
    try:
        current = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
        descriptors.append(current)
        for component in path.split('/')[1:]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK,
                            dir_fd=current)
            descriptors.append(child)
            entries.append((current, component, child, os.fstat(child)))
            current = child
        _private(os.fstat(current), directory=True)
        yield current
        # Ancestor directory timestamps can change for unrelated users. Pin each
        # ancestor's inode/type/owner and its pathname, not its contents/mtime.
        for parent, name, child, before in entries:
            now = os.fstat(child)
            linked = os.stat(name, dir_fd=parent, follow_symlinks=False)
            expected = (before.st_dev, before.st_ino, before.st_mode, before.st_uid)
            if any((info.st_dev, info.st_ino, info.st_mode, info.st_uid) != expected for info in (now, linked)):
                raise ValueError('Configured inbox changed')
        _private(os.fstat(current), directory=True)
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


class _Snapshot:
    def __init__(self, owner, agent, revision=_EMPTY_REVISION, repository=None, sources=None, references=None):
        self.owner, self.agent, self.revision = owner, dict(agent), revision
        self.binding = binding(agent)
        self.repository = repository
        self.sources, self.references = sources or {}, references or []


class Store:
    """Inert reader using only an existing ProjectPRs mapping; no cached fallback."""
    def __init__(self, project_prs):
        self.project_prs = project_prs
        self._owner = object()

    def snapshot(self, agent):
        """Return an opaque snapshot whose revision includes export identity/bytes."""
        empty = _Snapshot(self._owner, agent)
        try:
            if empty.binding is None or not self.project_prs.enabled:
                return empty
            mapping = self.project_prs.project_mapping(agent.get('project'))
            if mapping is None:
                return empty
            key, repository = mapping
            if not isinstance(key, str) or not _KEY.fullmatch(key):
                return empty
            with _directory(os.fspath(self.project_prs.inbox)) as inbox:
                project = os.open(key, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                  dir_fd=inbox)
                try:
                    project_info = os.fstat(project)
                    _private(project_info, directory=True)
                    fd = os.open('code.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=project)
                    try:
                        before = os.fstat(fd)
                        _private(before)
                        if before.st_size > MAX_MANIFEST:
                            raise ValueError('Oversized code manifest')
                        with os.fdopen(fd, 'rb', closefd=False) as stream:
                            data = stream.read(MAX_MANIFEST + 1)
                        if len(data) > MAX_MANIFEST:
                            raise ValueError('Oversized code manifest')
                        sources, references = validate_manifest(data, repository)
                        for after in (os.fstat(fd), os.stat('code.json', dir_fd=project, follow_symlinks=False)):
                            if _signature(before) != _signature(after):
                                raise ValueError('Code export changed')
                    finally:
                        os.close(fd)
                    for after in (os.fstat(project), os.stat(key, dir_fd=inbox, follow_symlinks=False)):
                        if _signature(project_info) != _signature(after):
                            raise ValueError('Code project changed')
                finally:
                    os.close(project)
            revision = hashlib.sha256(_canonical([empty.binding, repository, _signature(before),
                                                   hashlib.sha256(data).hexdigest()])).hexdigest()
            return _Snapshot(self._owner, agent, revision, repository, sources, references)
        except _ERRORS:
            return empty

    def is_current(self, snapshot):
        """A deleted, replaced, unsafe, or remapped export never revives old bytes."""
        return (isinstance(snapshot, _Snapshot) and snapshot.owner is self._owner
                and snapshot.binding is not None and snapshot.revision != _EMPTY_REVISION
                and self.snapshot(snapshot.agent).revision == snapshot.revision)

    def read_source(self, snapshot, identity):
        """Copy one exact content ID, or None; never resolve a path/revision input."""
        if (not isinstance(identity, str) or not _DIGEST.fullmatch(identity)
                or not self.is_current(snapshot)):
            return None
        source = snapshot.sources.get(identity)
        return dict(source) if source is not None else None

    @staticmethod
    def _literal(text, label):
        # Require actual bounded prose/code literals, not URL/path suffixes or
        # line-number prefixes. No scan of arbitrary file-looking text occurs.
        return re.search(r'(?:^|[\s`\'"(\[{])' + re.escape(label)
                         + r'(?=$|[\s`\'")\]},;.!])', text) is not None

    def decorate_messages(self, snapshot, messages):
        """Copy messages, linking only exact saved parser-final assistant prose."""
        output = copy.deepcopy(messages)
        for message in output:
            message.pop('code_references', None)
        if not self.is_current(snapshot):
            return output
        for message in output:
            if (message.get('role') != 'assistant' or message.get('kind') == 'command'
                    or not isinstance(message.get('response_status'), dict)
                    or not isinstance(message.get('text'), str) or not message['text'].strip()):
                continue
            digest = hashlib.sha256(message['text'].encode('utf-8')).hexdigest()
            references = []
            for item in snapshot.references:
                if (item['message_id'] != message.get('id') or item['text_sha256'] != digest
                        or not self._literal(message['text'], item['label'])):
                    continue
                source = snapshot.sources[item['source']]
                references.append({**{k: item[k] for k in ('label', 'line', 'source')},
                                   'path': source['path'], 'revision': source['revision']})
            if references:
                message['code_references'] = references
        return output

    def decorate_prs(self, snapshot, prsnapshot):
        """Copy rows; expose metadata only for exact repository, PR, and head."""
        output = copy.deepcopy(prsnapshot)
        for row in output.get('items', []):
            row.pop('code_sources', None)
        if (not self.is_current(snapshot) or output.get('repository') != snapshot.repository
                or output.get('status') not in ('ok', 'stale')):
            return output
        fields = ('id', 'path', 'revision', 'language', 'start_line', 'total_lines', 'complete')
        for row in output.get('items', []):
            sources = [{key: source[key] for key in fields} for source in snapshot.sources.values()
                       if source.get('pr_number') == row.get('number')
                       and source['revision'] == row.get('head_sha')]
            if sources:
                row['code_sources'] = sources
        return output
