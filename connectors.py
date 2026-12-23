"""Read project snapshots landed in Harken's private inbox by other processes.

No dashboard parsing, source discovery, collectors, subprocesses, credentials,
network requests, or background jobs. Reads only <inbox>/<project-key>/prs.json.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit


MAX_CONFIG = 64 * 1024
MAX_SNAPSHOT = 512 * 1024
MAX_ROWS = 100
PROJECT_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
CHANGE_FIELDS = frozenset(('number', 'title', 'author', 'base', 'state', 'review', 'my_review',
                          'ci', 'merge', 'created', 'updated', 'p0'))
MAX_CHANGE_VERSION = 9007199254740991


def change_tracking(value):
    if (not isinstance(value, dict) or set(value) != {'generation', 'version'}
            or not isinstance(value['generation'], str) or not re.fullmatch(r'[a-f0-9]{32}', value['generation'])
            or type(value['version']) is not int or not 1 <= value['version'] <= MAX_CHANGE_VERSION):
        raise ValueError('Invalid producer change version')
    return dict(value)


def decode_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def read_fd(fd, limit):
    """Private bounded regular file; detect in-place writes, never follow links."""
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or stat.S_IMODE(before.st_mode) != 0o600 or before.st_size > limit):
            raise ValueError('Private bounded regular file required')
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(raw) > limit or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Snapshot changed during read')
    return decode_json(raw)


def private_directory(path, dir_fd=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        os.close(fd)
        raise ValueError('Private owner-only directory required')
    return fd


def clean(value, limit=300):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('Bounded text required')
    return ' '.join(''.join(c for c in value if ord(c) >= 32 and not 127 <= ord(c) <= 159).split())


def repository(value):
    """Exact forge/repository identity, never an owner/repo substring match."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', value):
        raise ValueError('Expected host/owner/repo')
    host, owner, repo = value.split('/')
    if (owner in ('.', '..') or repo in ('.', '..') or len(host) > 253
            or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', part) for part in host.split('.'))):
        raise ValueError('Invalid repository')
    return '/'.join((host, owner, repo)).lower()


def pr_url(value):
    try:
        if (not isinstance(value, str) or len(value) > 2048 or '\\' in value
                or any(ord(c) <= 32 or ord(c) >= 127 for c in value)):
            return None
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port is not None
                or '?' in value or '#' in value or not parsed.hostname or parsed.netloc.lower() != parsed.hostname.lower()):
            return None
        match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]{0,9})', parsed.path)
        if not match:
            return None
        return repository(parsed.hostname + '/' + match[1] + '/' + match[2]), int(match[3])
    except ValueError:
        return None


def title_link_url(value):
    """Passive HTTPS navigation only; no service-specific destinations or lookup."""
    try:
        if (not isinstance(value, str) or not 1 <= len(value) <= 2048
                or re.search(r'[^\x21-\x7e]|[\\\\<>"`]', value)
                or re.search(r'%(?![0-9A-Fa-f]{2})|%(?:0[0-9A-Fa-f]|1[0-9A-Fa-f]|20|7[fF]|5[cC])', value)):
            return None
        parsed = urlsplit(value)
        if (not value.startswith('https://') or parsed.scheme != 'https' or not parsed.hostname
                or parsed.username is not None or parsed.password is not None or parsed.port is not None
                or parsed.netloc.lower() != parsed.hostname.lower() or len(parsed.hostname) > 253
                or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', part)
                           for part in parsed.hostname.split('.'))):
            return None
        return value
    except ValueError:
        return None


def title_links(value, title):
    if not isinstance(value, list) or len(value) > 16:
        raise ValueError('Bounded title links required')
    links, labels, spans = [], set(), []
    for link in value:
        if not isinstance(link, dict):
            raise ValueError('Invalid title link')
        text = clean(link.get('text'), 100)
        url = title_link_url(link.get('url'))
        if not text or text != link['text'] or text not in title or text in labels or url is None:
            raise ValueError('Invalid title link')
        labels.add(text)
        links.append({'text': text, 'url': url})
        spans.extend((match.start(), match.end()) for match in re.finditer(re.escape(text), title))
    ordered = sorted(spans)
    if any(right[0] < left[1] for left, right in zip(ordered, ordered[1:])):
        raise ValueError('Overlapping title links')
    return links


def safe_base_ref(value):
    """Validate a producer's literal Git ref without resolving or invoking Git."""
    return (isinstance(value, str) and 1 <= len(value) <= 200
            and value != '@' and not value.startswith(('-', '/')) and not value.endswith(('/', '.'))
            and not any(ord(char) <= 32 or ord(char) >= 127 or char in '\\~^:?*[' for char in value)
            and not any(part in value for part in ('..', '@{', '//'))
            and all(not part.startswith('.') and not part.endswith('.lock') for part in value.split('/')))


def stamp(value):
    if not isinstance(value, str) or len(value) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def validate_snapshot(blob, repo):
    """Small normalized contract, produced and filtered outside Harken."""
    if (not isinstance(blob, dict) or type(blob.get('schema_version')) is not int or blob['schema_version'] != 1
            or blob.get('repository') != repo or type(blob.get('stale')) is not bool
            or stamp(blob.get('updated_at')) is None or not isinstance(blob.get('items'), list)
            or len(blob['items']) > MAX_ROWS or type(blob.get('truncated', False)) is not bool):
        raise ValueError('Invalid PR snapshot')
    tracking = change_tracking(blob['change_tracking']) if 'change_tracking' in blob else None
    items, seen = [], set()
    for row in blob['items']:
        if not isinstance(row, dict):
            raise ValueError('Invalid PR row')
        identity = pr_url(row.get('url'))
        number = row.get('number')
        if (type(number) is not int or identity != (repo, number) or number in seen
                or row.get('state') not in ('OPEN', 'DRAFT', 'MERGED', 'CLOSED', 'UNKNOWN')
                or type(row.get('p0', False)) is not bool):
            raise ValueError('Invalid PR identity')
        seen.add(number)
        items.append({'number': number, 'url': row['url'], 'title': clean(row.get('title', ''), 500),
                      'author': clean(row.get('author', ''), 100), 'base': clean(row.get('base', ''), 100),
                      'state': row['state'], 'review': clean(row.get('review', '-'), 100),
                      'ci': clean(row.get('ci', '-'), 40), 'p0': row.get('p0', False),
                      'my_review': clean(row.get('my_review', '-'), 100),
                      'created': clean(row.get('created', '-'), 80),
                      'updated': clean(row.get('updated', '-'), 80)})
        if 'review_tooltip' in row:
            items[-1]['review_tooltip'] = clean(row['review_tooltip'], 2000)
        if 'head_sha' in row:
            head = row['head_sha']
            if not isinstance(head, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', head):
                raise ValueError('Invalid PR head')
            items[-1]['head_sha'] = head
        if 'merge_status' in row:
            value = row['merge_status']
            if (not isinstance(value, dict) or set(value) != {'state', 'head_sha', 'base_sha', 'base_ref', 'can_update'}
                    or row['state'] != 'OPEN' or 'head_sha' not in items[-1]
                    or value['head_sha'] != items[-1]['head_sha']
                    or value['state'] not in ('CONFLICTING', 'CLEAN', 'BEHIND', 'UNKNOWN')
                    or not isinstance(value['base_sha'], str)
                    or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', value['base_sha'])
                    or not safe_base_ref(value['base_ref'])
                    or (value['can_update'] is not None and type(value['can_update']) is not bool)):
                raise ValueError('Invalid PR merge status')
            items[-1]['merge_status'] = dict(value)
        if 'review_followup' in row:
            followup = row['review_followup']
            if (not isinstance(followup, dict)
                    or set(followup) != {'state', 'head_sha', 'requested_at', 'reviewers'}
                    or followup['state'] != 'AWAITING_REREVIEW' or row['state'] != 'OPEN'
                    or 'head_sha' not in items[-1] or followup['head_sha'] != items[-1]['head_sha']
                    or stamp(followup['requested_at']) is None or stamp(followup['requested_at']) > stamp(blob['updated_at'])
                    or not isinstance(followup['reviewers'], list) or not 1 <= len(followup['reviewers']) <= 50
                    or any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', name) for name in followup['reviewers'])
                    or len({name.lower() for name in followup['reviewers']}) != len(followup['reviewers'])):
                raise ValueError('Invalid PR review follow-up')
            items[-1]['review_followup'] = {key: followup[key] for key in ('state', 'head_sha', 'requested_at', 'reviewers')}
        if 'viewer_is_author' in row:
            if type(row['viewer_is_author']) is not bool:
                raise ValueError('Invalid PR ownership')
            items[-1]['viewer_is_author'] = row['viewer_is_author']
        if 'review_resolution' in row:
            value = row['review_resolution']
            if (not isinstance(value, dict) or set(value) != {'head_sha', 'review_decision', 'complete', 'unresolved', 'outdated', 'can_resolve', 'required'}
                    or row['state'] != 'OPEN' or value.get('head_sha') != items[-1].get('head_sha')
                    or 'head_sha' not in items[-1]
                    or value.get('review_decision') not in ('APPROVED', 'REVIEW_REQUIRED', 'CHANGES_REQUESTED', 'UNKNOWN')
                    or type(value.get('complete')) is not bool or type(value.get('can_resolve')) is not bool
                    or (value.get('required') is not None and type(value['required']) is not bool)
                    or type(value.get('unresolved')) is not int or not 0 <= value['unresolved'] <= 10000
                    or type(value.get('outdated')) is not int or not 0 <= value['outdated'] <= value['unresolved']
                    or (value['can_resolve'] and (not value['complete'] or value['unresolved'] == 0
                        or value['review_decision'] != 'APPROVED' or items[-1].get('viewer_is_author') is not True))):
                raise ValueError('Invalid review resolution metadata')
            items[-1]['review_resolution'] = dict(value)
        if 'attention_fields' in row:
            fields = row['attention_fields']
            if (not isinstance(fields, list) or len(fields) > 4
                    or any(not isinstance(field, str) or field not in ('review', 'my_review', 'ci', 'merge') for field in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError('Invalid producer attention fields')
            items[-1]['attention_fields'] = list(fields)
        items[-1]['title_links'] = title_links(row.get('title_links', []), items[-1]['title'])
        if 'field_versions' in row:
            versions = row['field_versions']
            if (tracking is None or not isinstance(versions, dict) or set(versions) - CHANGE_FIELDS
                    or any(type(version) is not int or not 1 <= version <= tracking['version']
                           for version in versions.values())):
                raise ValueError('Invalid producer field versions')
            items[-1]['field_versions'] = dict(versions)
    result = {'repository': repo, 'items': items, 'updated_at': blob['updated_at'],
              'stale': blob['stale'], 'truncated': blob.get('truncated', False)}
    if tracking is not None:
        result['change_tracking'] = tracking
    return result


class ProjectPRs:
    """Serve only a configured project's landed inbox file; never search sources."""
    def __init__(self, config_path=None):
        self.projects = []
        self.inbox = None
        self.last_good = {}
        self.lock = threading.Lock()
        if config_path is None:
            return
        try:
            path = Path(config_path)
            if not path.is_absolute():
                raise ValueError()
            config = read_fd(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), MAX_CONFIG)
            if not isinstance(config, dict) or set(config) != {'inbox', 'projects'}:
                raise ValueError()
            inbox = config['inbox']
            if (not isinstance(inbox, str) or not Path(inbox).is_absolute()
                    or Path(inbox).resolve().is_relative_to(Path.home().resolve())):
                raise ValueError()
            os.close(private_directory(inbox))
            projects = config['projects']
            if not isinstance(projects, list) or not 1 <= len(projects) <= 128:
                raise ValueError()
            seen, keys = set(), {}
            for item in projects:
                if not isinstance(item, dict) or set(item) != {'root', 'key', 'repository'}:
                    raise ValueError()
                root, key = item['root'], item['key']
                if (not isinstance(root, str) or not Path(root).is_absolute() or root == '/'
                        or not isinstance(key, str) or not PROJECT_KEY.fullmatch(key)):
                    raise ValueError()
                # Lexical roots: do not walk project trees or invoke git to map.
                root = Path(os.path.normpath(root))
                if root == Path('/') or root in seen:
                    raise ValueError()
                seen.add(root)
                repo = repository(item['repository'])
                if key in keys and keys[key] != repo:
                    raise ValueError()
                keys[key] = repo
                self.projects.append((root, key, repo))
            self.projects.sort(key=lambda item: len(item[0].parts), reverse=True)
            self.inbox = inbox
        except (OSError, ValueError, TypeError, RecursionError):
            raise ValueError('Invalid connectors config: private 0600 JSON with inbox and project root/key/repository mappings required') from None

    @property
    def enabled(self):
        return self.inbox is not None

    def project_mapping(self, project):
        if not isinstance(project, str) or not Path(project).is_absolute():
            return None
        path = Path(os.path.normpath(project))
        return next(((key, repo) for root, key, repo in self.projects if path == root or root in path.parents), None)

    def summaries(self, projects, views=None):
        """Local producer versions and counts; never compare PR field values."""
        counts, updates, snapshots = {}, {}, {}
        for project in dict.fromkeys(projects):
            mapping = self.project_mapping(project)
            if mapping is None:
                continue
            if mapping not in snapshots:
                snapshot = self.read(project)
                snapshots[mapping] = views.decorate(snapshot) if views else snapshot
            snapshot = snapshots[mapping]
            if snapshot.get('status') in ('ok', 'stale'):
                counts[project] = len(snapshot['items'])
            if snapshot.get('change_tracking'):
                updates[project] = {'repository':snapshot['repository'], **snapshot['change_tracking'],
                                    'unseen':snapshot.get('update_unseen') is True}
        return counts, updates

    def counts(self, projects):
        """Delivered snapshot row counts for current authorized projects only."""
        return self.summaries(projects)[0]

    def read(self, project):
        mapping = self.project_mapping(project)
        result = {'repository': mapping[1] if mapping else None, 'items': [], 'updated_at': None, 'stale': True,
                  'status': 'unmapped' if self.enabled else 'disabled', 'truncated': False}
        if not self.enabled or mapping is None:
            return result
        key, repo = mapping
        if not self.lock.acquire(blocking=False):
            return dict(self.last_good.get(key, result), status='unavailable', stale=True)
        try:
            inbox_fd = private_directory(self.inbox)
            try:
                project_fd = private_directory(key, dir_fd=inbox_fd)
                try:
                    fd = os.open('prs.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=project_fd)
                    info = os.fstat(fd)
                    blob = read_fd(fd, MAX_SNAPSHOT)
                finally:
                    os.close(project_fd)
            finally:
                os.close(inbox_fd)
            parsed = validate_snapshot(blob, repo)
            # File replacement identifies an export, even when cached source
            # data and its collection timestamp are unchanged. Never expose
            # host paths/inodes or freshen the producer's source timestamp.
            identity = (key, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            parsed['snapshot_id'] = hashlib.sha256(repr(identity).encode()).hexdigest()
            observed = stamp(parsed['updated_at'])
            age = (datetime.now(timezone.utc) - observed).total_seconds()
            parsed['stale'] = parsed['stale'] or not 0 <= age <= 7200
            parsed['status'] = 'stale' if parsed['stale'] else 'ok'
            self.last_good[key] = parsed
            return parsed
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return dict(self.last_good.get(key, result), status='unavailable', stale=True)
        finally:
            self.lock.release()
