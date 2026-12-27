"""Two independent read-only code views, with no cached fallback.

Store reads only configured inbox/project-key/code.json exports: their repository
paths are display metadata, never host paths. read_project separately reads one
currently authorized live agent's selected project, with descriptor containment,
filename policy, runtime private-path exclusions and bounded complete text reads.
It supplies a local file digest, not source-control provenance. Neither reader
performs discovery, producer integration, writes, subprocesses, network or models.
"""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import re
import stat
import unicodedata
from urllib.parse import unquote_to_bytes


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


# Live project browsing is deliberately separate from exported, provenance-pinned
# code sources. This is a filename policy, NOT general secret-content detection.
PROJECT_PATH_BYTES = 512
PROJECT_COMPONENT_BYTES = 128
PROJECT_COMPONENTS = 32
PROJECT_SCAN_ENTRIES = 2000
PROJECT_LIST_ENTRIES = 500
PROJECT_NAME_BYTES = 64 * 1024
PROJECT_RESPONSE_BYTES = 2 * 1024 * 1024
_PROJECT_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_. ()+@,=-]{0,127}')
_PROJECT_PRIVATE = frozenset(('auth', 'authentication', 'authorization', 'authz', 'credential',
    'credentials', 'secret', 'secrets', 'password', 'passwords', 'passwd', 'shadow',
    'token', 'tokens', 'key', 'keys', 'keychain', 'keystore', 'private', 'env', 'dotenv',
    'config', 'configs', 'configuration', 'settings', 'session', 'sessions', 'cookie',
    'cookies', 'history', 'transcript', 'transcripts', 'state', 'states', 'log', 'logs',
    'cache', 'caches', 'build', 'builds', 'dist', 'target', 'out', 'coverage', 'vendor',
    'vendors', 'dependency', 'dependencies', 'node_modules', 'venv', 'virtualenv',
    'site-packages', 'bower_components', 'ssh', 'gnupg', 'gpg', 'aws', 'azure', 'kube',
    'docker', 'npmrc', 'pypirc', 'netrc', 'terraform', 'vault', 'oauth', 'oauth2',
    'envrc', 'appsettings', 'appconfig', 'localsettings', 'apikey', 'accesskey', 'clientsecret'))
_PROJECT_EXTENSIONS = frozenset(('pem', 'key', 'p12', 'pfx', 'p8', 'p7b', 'p7c', 'jks',
    'keystore', 'crt', 'cer', 'der', 'asc', 'gpg', 'kdbx', 'sqlite', 'sqlite3', 'db',
    'log', 'jsonl', 'har', 'pcap', 'pcapng', 'tfstate'))
_PROJECT_FILENAMES = frozenset(('directory', 'identity', 'identities', 'people',
    'recipients', 'accounts', 'account', 'connections', 'connection', 'id_rsa',
    'id_dsa', 'id_ecdsa', 'id_ed25519', 'authorized_keys', 'known_hosts', 'htpasswd',
    'htaccess', 'serviceaccount', 'service-account', 'kubeconfig'))
_PROJECT_SYSTEM_ROOTS = ('/etc', '/proc', '/sys', '/dev', '/run', '/var', '/root', '/boot')
_PROJECT_LANGUAGES = {'py': 'python', 'js': 'javascript', 'mjs': 'javascript', 'cjs': 'javascript',
    'ts': 'typescript', 'tsx': 'tsx', 'jsx': 'jsx', 'rs': 'rust', 'c': 'c', 'h': 'c',
    'cc': 'cpp', 'cpp': 'cpp', 'hpp': 'cpp', 'css': 'css', 'html': 'html', 'json': 'json',
    'md': 'markdown', 'toml': 'toml', 'yaml': 'yaml', 'yml': 'yaml', 'sh': 'bash',
    'txt': 'text', 'xml': 'xml', 'sql': 'sql', 'go': 'go', 'java': 'java'}


class ProjectFileError(Exception):
    """Only fixed sanitized messages may cross the HTTP boundary."""
    def __init__(self, status):
        self.status = status
        self.detail = {400: 'Exact live thread and safe relative path required',
                       403: 'Project path blocked by safety policy',
                       404: 'Project files unavailable',
                       415: 'Unsupported project file (text and size limits apply)'}[status]
        super().__init__(self.detail)


def project_path(value):
    """Validate an already once-decoded, bounded ASCII relative path."""
    if (not isinstance(value, str) or len(value) > PROJECT_PATH_BYTES
            or (value and (len(value.split('/')) > PROJECT_COMPONENTS
                or any(not _PROJECT_NAME.fullmatch(part) or part.endswith((' ', '.'))
                       for part in value.split('/'))))):
        raise ProjectFileError(400)
    return value


def project_parameters(query, fragment=''):
    """Exact raw keys; decode the path once only, refusing encoded escapes."""
    if not isinstance(query, str) or len(query) > 2048 or fragment:
        raise ProjectFileError(400)
    fields = query.split('&')
    values = {}
    for field in fields:
        key, separator, value = field.partition('=')
        if not separator or key not in ('thread', 'path') or key in values:
            raise ProjectFileError(400)
        values[key] = value
    if (len(fields) != 2 or set(values) != {'thread', 'path'}
            or not _DIGEST.fullmatch(values['thread'])):
        raise ProjectFileError(400)
    raw = values['path']
    # Native/browser callers percent-encode spaces and separators. Literal safe
    # ASCII characters are also accepted; malformed or nested encoding is not.
    if re.search(r'%(?![A-Fa-f0-9]{2})', raw) or any(ord(c) < 33 or ord(c) > 126 for c in raw):
        raise ProjectFileError(400)
    try:
        path = unquote_to_bytes(raw.replace('+', ' ')).decode('ascii')
    except (UnicodeError, ValueError):
        raise ProjectFileError(400) from None
    return values['thread'], project_path(path)


def _project_sensitive(name):
    if not name or name.startswith('.'):
        return True
    lower = name.lower()
    # CamelCase and punctuation/suffix variants are checked before any open.
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1-\2', name).lower()
    tokens = set(re.split(r'[^a-z0-9]+', words))
    joined = re.sub(r'[^a-z0-9]', '', lower)
    private = _PROJECT_PRIVATE | _PROJECT_FILENAMES
    return (bool(tokens & private) or bool(tokens & _PROJECT_EXTENSIONS)
            or any(token.startswith(('credential', 'secret', 'password', 'passwd', 'token',
                                     'apikey', 'accesskey', 'clientsecret', 'kubeconfig')) for token in tokens)
            or lower.startswith(('pr-list', 'pr_list', 'pr-team', 'pr_team'))
            or any(item in lower for item in ('node_modules', 'site-packages', 'bower_components'))
            or joined.startswith(('idrs', 'iddsa', 'idecdsa', 'ided25519', 'authorizedkeys',
                                   'knownhosts', 'serviceaccount', 'kubeconfig'))
            or joined in ('cmakefiles', 'cmakecache', 'pipfilelock', 'packagelock', 'yarnlock'))


def _project_root_policy(path, protected):
    if (not isinstance(path, str) or not _text(path, 4096) or not path.startswith('/')
            or path.startswith('//') or path == '/' or os.path.normpath(path) != path
            or any(_project_sensitive(part) for part in path.split('/')[1:])
            or any(path == root or path.startswith(root + '/') for root in _PROJECT_SYSTEM_ROOTS)
            or path == os.path.realpath(os.path.expanduser('~'))):
        raise ProjectFileError(403)
    _project_protected(path, protected)


def _project_protected(path, protected):
    for root in protected:
        reserved = os.path.realpath(os.fspath(root))
        if path == reserved or path.startswith(reserved + '/'):
            raise ProjectFileError(403)


def _mount_identity(fd):
    """Linux mount IDs catch same-device bind mounts as well as st_dev changes.

    No portable safe fallback: unknown mount identity makes browsing unavailable.
    The only proc read is this bounded, process-owned descriptor metadata file.
    """
    info = os.open('/proc/self/fdinfo/' + str(fd), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        data = os.read(info, 4097)
        if len(data) > 4096:
            raise ProjectFileError(404)
        match = re.search(rb'^mnt_id:\s+(\d+)\s*$', data, re.MULTILINE)
        if not match:
            raise ProjectFileError(404)
        return int(match[1])
    finally:
        os.close(info)


def _project_revalidate(parent, name, before, mount):
    """Reopen only metadata, detecting same-inode bind mounts at the pathname."""
    linked = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
    try:
        after = os.fstat(linked)
        if (_signature(before) != _signature(after) or before.st_gid != after.st_gid
                or _mount_identity(linked) != mount):
            raise ProjectFileError(404)
    finally:
        os.close(linked)


def _project_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)


def _project_link_snapshot(path):
    # Save every lexical alias component too: canonicalization must not silently
    # authorize a new root if an alias or intermediate directory is replaced.
    result = []
    current = ''
    for part in path.split('/')[1:]:
        current += '/' + part
        info = os.lstat(current)
        # Sibling churn changes directory timestamps, not ancestor identity.
        # Keep the full root check and detect even same-target symlink swaps.
        link = stat.S_ISLNK(info.st_mode)
        result.append((current, _project_identity(info),
                       info.st_ctime_ns if link or current == path else None,
                       os.readlink(current) if link else None))
    return result


@contextmanager
def _project_tree(root, relative, protected):
    """Verified root aliases; NOFOLLOW requested components; no mount crossing."""
    descriptors, chain = [], []
    try:
        _project_root_policy(root, protected)
        aliases = _project_link_snapshot(root)
        canonical = os.path.realpath(root, strict=True)
        _project_root_policy(canonical, protected)
        _project_protected(canonical + ('/' + relative if relative else ''), protected)
        current = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
        descriptors.append(current)
        components = canonical.split('/')[1:]
        root_depth = len(components)
        components += relative.split('/') if relative else []
        root_mount = None
        for index, component in enumerate(components):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if index < root_depth or index < len(components) - 1:
                flags |= os.O_DIRECTORY
            else:
                flags = os.O_PATH | os.O_NOFOLLOW
            before = os.stat(component, dir_fd=current, follow_symlinks=False)
            if stat.S_ISLNK(before.st_mode):
                raise ProjectFileError(403)
            if not (stat.S_ISDIR(before.st_mode) or stat.S_ISREG(before.st_mode)):
                raise ProjectFileError(415)
            if stat.S_ISREG(before.st_mode) and before.st_nlink != 1:
                raise ProjectFileError(403)
            child = os.open(component, flags, dir_fd=current)
            descriptors.append(child)
            info = os.fstat(child)
            mount = _mount_identity(child)
            full = index >= root_depth - 1
            if (_project_identity(before) != _project_identity(info)
                    or full and _signature(before) != _signature(info)):
                raise ProjectFileError(404)
            if flags & os.O_PATH:
                # Reopen the pinned, type-checked inode, not its mutable name.
                # This proc descriptor reference is intentionally followed.
                child = os.open('/proc/self/fd/' + str(child), os.O_RDONLY | os.O_NONBLOCK
                                | (os.O_DIRECTORY if stat.S_ISDIR(info.st_mode) else 0))
                descriptors.append(child)
                if (_signature(os.fstat(child)) != _signature(info)
                        or _mount_identity(child) != mount):
                    raise ProjectFileError(404)
            if index == root_depth - 1:
                root_mount = mount
            if index >= root_depth and (mount != root_mount or info.st_dev != root_device):
                raise ProjectFileError(403)
            if index == root_depth - 1:
                root_device = info.st_dev
            chain.append((current, component, child, info, mount, full))
            current = child
        if (_project_link_snapshot(root) != aliases or os.path.realpath(root, strict=True) != canonical):
            raise ProjectFileError(404)
        yield current, root_mount, canonical + ('/' + relative if relative else '')
        for parent, name, child, before, mount, full in reversed(chain):
            for after in (os.fstat(child), os.stat(name, dir_fd=parent, follow_symlinks=False)):
                if (_project_identity(before) != _project_identity(after)
                        or full and _signature(before) != _signature(after)):
                    raise ProjectFileError(404)
            if _mount_identity(child) != mount:
                raise ProjectFileError(404)
            if full:
                _project_revalidate(parent, name, before, mount)
            else:
                linked = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
                try:
                    if (_project_identity(os.fstat(linked)) != _project_identity(before)
                            or _mount_identity(linked) != mount):
                        raise ProjectFileError(404)
                finally:
                    os.close(linked)
        if (_project_link_snapshot(root) != aliases or os.path.realpath(root, strict=True) != canonical):
            raise ProjectFileError(404)
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def _project_directory(fd, path, mount, absolute, protected):
    entries, pins, names = [], [], 0
    truncated = False
    with os.scandir(fd) as scan:
        for count, entry in enumerate(scan):
            if count >= PROJECT_SCAN_ENTRIES:
                truncated = True
                break
            names += len(entry.name.encode('utf-8', errors='surrogatepass'))
            if names > PROJECT_NAME_BYTES:
                truncated = True
                break
            candidate = path + '/' + entry.name if path else entry.name
            try:
                project_path(candidate)
                _project_protected(absolute + '/' + entry.name, protected)
                if _project_sensitive(entry.name):
                    raise ProjectFileError(403)
                before = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(before.st_mode) or (stat.S_ISREG(before.st_mode) and before.st_nlink != 1):
                    raise ProjectFileError(403)
                if not (stat.S_ISDIR(before.st_mode) or stat.S_ISREG(before.st_mode)):
                    raise ProjectFileError(415)
                # O_PATH inspects directories/files without touching their data
                # or risking device/FIFO behavior during a metadata race.
                child = os.open(entry.name, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    after = os.fstat(child)
                    if _signature(before) != _signature(after) or before.st_gid != after.st_gid:
                        raise ProjectFileError(404)
                    if after.st_dev != os.fstat(fd).st_dev or _mount_identity(child) != mount:
                        raise ProjectFileError(403)
                finally:
                    os.close(child)
                if len(entries) >= PROJECT_LIST_ENTRIES:
                    truncated = True
                    break
                pins.append((entry.name, before))
                entries.append({'name': entry.name, 'path': candidate,
                                'kind': 'directory' if stat.S_ISDIR(before.st_mode) else 'file'})
            except ProjectFileError as exc:
                if exc.status == 404:
                    raise
                truncated = True  # Omission is generic: never disclose hidden names.
        for name, before in pins:
            _project_revalidate(fd, name, before, mount)
    entries.sort(key=lambda item: (item['kind'] != 'directory', item['name'].lower(), item['name']))
    return {'kind': 'directory', 'path': path, 'entries': entries, 'truncated': truncated}


def _project_file(fd, path):
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode):
        raise ProjectFileError(415)
    if before.st_nlink != 1:
        raise ProjectFileError(403)
    if before.st_size > MAX_TEXT:
        raise ProjectFileError(415)
    blocks, remaining = [], MAX_TEXT + 1
    while remaining:
        block = os.read(fd, min(65536, remaining))
        if not block:
            break
        blocks.append(block)
        remaining -= len(block)
    data = b''.join(blocks)
    if len(data) > MAX_TEXT:
        raise ProjectFileError(415)
    try:
        text = data.decode('utf-8')
    except UnicodeError:
        raise ProjectFileError(415) from None
    if not _text(text, MAX_TEXT, multiline=True, empty=True) or line_count(text) > MAX_LINES:
        raise ProjectFileError(415)
    if len(data) != before.st_size or _signature(before) != _signature(os.fstat(fd)):
        raise ProjectFileError(404)
    return {'kind': 'file', 'path': path, 'language': _PROJECT_LANGUAGES.get(path.rsplit('.', 1)[-1].lower(), 'text'),
            'text': text, 'start_line': 1, 'total_lines': line_count(text), 'complete': True,
            'sha256': hashlib.sha256(data).hexdigest()}


def read_project(agent, path, protected=()):
    """Read one live authorized project's disk snapshot; caller pins live binding.

    No caller root, config discovery, git, subprocess, write, or cached fallback.
    The digest is local filebytes only, never commit/revision/provenance evidence.
    """
    project_path(path)
    if binding(agent) is None or any(not hasattr(os, flag) for flag in ('O_PATH', 'O_NOFOLLOW', 'O_DIRECTORY')):
        raise ProjectFileError(404)
    if any(_project_sensitive(part) for part in path.split('/') if part):
        raise ProjectFileError(403)
    try:
        with _project_tree(agent['project'], path, protected) as (fd, mount, absolute):
            info = os.fstat(fd)
            result = (_project_directory(fd, path, mount, absolute, protected) if stat.S_ISDIR(info.st_mode)
                      else _project_file(fd, path))
            if len(json.dumps(result).encode('utf-8')) > PROJECT_RESPONSE_BYTES:
                raise ProjectFileError(415)
        return result
    except ProjectFileError:
        raise
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        raise ProjectFileError(404) from None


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
