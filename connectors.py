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
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit


MAX_CONFIG = 64 * 1024
MAX_SNAPSHOT = 512 * 1024
MAX_ROWS = 100
MAX_REPOSITORIES = 8
RECENT_MERGE_WINDOW = timedelta(hours=72)
RECENT_MERGE_FIELDS = frozenset(('number', 'url', 'title', 'author', 'base', 'merged_at', 'tracked_at'))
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


def explicit_stamp(value):
    """History timestamps require a literal ISO date/time and explicit UTC offset."""
    if (not isinstance(value, str) or re.fullmatch(
            r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
            r'(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', value) is None):
        return None
    return stamp(value)


def validate_recent_merges(value, repo, seen, source_time):
    """The producer attests prior project membership; Harken validates, never infers it."""
    if not isinstance(value, list) or len(value) + len(seen) > MAX_ROWS:
        raise ValueError('Invalid recently merged PR list')
    rows = []
    for row in value:
        if not isinstance(row, dict) or set(row) != RECENT_MERGE_FIELDS:
            raise ValueError('Invalid recently merged PR row')
        number = row['number']
        merged, tracked = explicit_stamp(row['merged_at']), explicit_stamp(row['tracked_at'])
        if (type(number) is not int or pr_url(row['url']) != (repo, number) or number in seen
                or merged is None or tracked is None or source_time is None
                or not tracked <= merged <= source_time or source_time - merged > RECENT_MERGE_WINDOW):
            raise ValueError('Invalid recently merged PR identity or timestamps')
        seen.add(number)
        rows.append(dict(row, title=clean(row['title'], 500), author=clean(row['author'], 100),
                         base=clean(row['base'], 100)))
    return rows


def current_recent_merges(snapshot, now=None):
    """Expire passive history on every read, including last-good fallback paths."""
    now = now if now is not None else datetime.now(timezone.utc)
    result = dict(snapshot)
    if 'repositories' in snapshot:
        result['repositories'] = [current_recent_merges(section, now) for section in snapshot_sections(snapshot)]
    else:
        result['recently_merged'] = [row for row in snapshot.get('recently_merged', [])
                                     if (merged := explicit_stamp(row['merged_at'])) is not None
                                     and timedelta(0) <= now - merged <= RECENT_MERGE_WINDOW]
        result['items'] = []
        for source in snapshot.get('items', []):
            row = dict(source)
            fresh = (snapshot.get('status') == 'ok' and snapshot.get('stale') is False
                     and snapshot.get('truncated') is False)
            if 'next_step' in row and (not fresh or row['next_step_expires_at'] <= now.timestamp()):
                row.pop('next_step')
                row.pop('next_step_expires_at')
                discard_step_attention(row)
            reports = readiness_reports(row, now) if fresh else {}
            for field in ('approval_classification', 'merge_readiness'):
                row.pop(field, None)
            row.update(reports)
            if 'approval_classification' in source and ('approval_classification' not in reports
                    or reports['approval_classification']['state'] == 'unknown'):
                row.pop('approval_presentation', None)
            result['items'].append(row)
    return result


def readiness_reports(row, now):
    """Validate supplied display facts only; never query a forge or authorize actions."""
    result = {}
    digest = lambda value: value is None or isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value)
    sha = lambda value: isinstance(value, str) and re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', value)
    literal = lambda value: isinstance(value, str) and 0 < len(value) <= 1000 and clean(value, 1000) == value
    for field in ('approval_classification', 'merge_readiness'):
        if field not in row:
            continue
        value = row[field]
        if (not isinstance(value, dict) or row.get('state') != 'OPEN' or not sha(row.get('head_sha'))
                or value.get('head_sha') != row['head_sha']):
            raise ValueError('Invalid readiness identity')
        if field == 'approval_classification':
            if (set(value) != {'state', 'head_sha', 'review_decision', 'summary', 'checked_at', 'review_ids', 'evidence_sha256'}
                    or value.get('state') not in ('clean', 'followups', 'unknown')
                    or value.get('review_decision') not in ('APPROVED', 'UNKNOWN') or not literal(value.get('summary'))
                    or not isinstance(value.get('review_ids'), list) or len(value['review_ids']) > 100
                    or any(type(identity) is not int or identity <= 0 for identity in value['review_ids'])
                    or len(set(value['review_ids'])) != len(value['review_ids']) or not digest(value.get('evidence_sha256'))
                    or value['state'] != 'unknown' and (value['review_decision'] != 'APPROVED'
                        or not value['review_ids'] or value['evidence_sha256'] is None)):
                raise ValueError('Invalid approval classification')
            checked = explicit_stamp(value['checked_at'])
            if checked is None:
                raise ValueError('Invalid approval classification timestamp')
            if 0 <= (now - checked).total_seconds() < 900:
                result[field] = dict(value)
        else:
            if (set(value) != {'state', 'head_sha', 'base_sha', 'base_ref', 'checked_at', 'expires_at', 'reasons',
                    'policy_sha256', 'evidence_sha256', 'executor', 'required_approvals', 'qualifying_approvals',
                    'conversation_required', 'unresolved'}
                    or value.get('state') not in ('ELIGIBLE', 'BLOCKED', 'UNKNOWN', 'UNSUPPORTED')
                    or not digest(value.get('policy_sha256')) or not digest(value.get('evidence_sha256'))
                    or value.get('base_sha') is not None and not sha(value['base_sha'])
                    or value.get('base_ref') is not None and not safe_base_ref(value['base_ref'])
                    or not isinstance(value.get('reasons'), list) or not 1 <= len(value['reasons']) <= 30
                    or not all(literal(reason) for reason in value['reasons'])
                    or not isinstance(value.get('executor'), dict) or set(value['executor']) != {'state', 'reasons'}
                    or value['executor'].get('state') not in ('SUPPORTED', 'UNSUPPORTED', 'UNKNOWN')
                    or not isinstance(value['executor'].get('reasons'), list) or len(value['executor']['reasons']) > 30
                    or not all(literal(reason) for reason in value['executor']['reasons'])
                    or any(value.get(key) is not None and (type(value[key]) is not int or not 0 <= value[key] <= 10000)
                           for key in ('required_approvals', 'qualifying_approvals', 'unresolved'))
                    or value.get('conversation_required') is not None and type(value['conversation_required']) is not bool):
                raise ValueError('Invalid merge readiness')
            checked, expires = explicit_stamp(value['checked_at']), explicit_stamp(value['expires_at'])
            if checked is None or expires is None or not checked < expires <= checked + timedelta(seconds=900):
                raise ValueError('Invalid merge readiness timestamps')
            if value['state'] == 'ELIGIBLE' and (not sha(value['base_sha']) or not value['base_ref']
                    or value['policy_sha256'] is None or value['evidence_sha256'] is None
                    or value['required_approvals'] is None or value['qualifying_approvals'] is None
                    or value['qualifying_approvals'] < value['required_approvals']
                    or value['conversation_required'] is None or value['unresolved'] is None
                    or value['conversation_required'] and value['unresolved']):
                raise ValueError('Incomplete eligible readiness')
            if value['state'] == 'ELIGIBLE' and 'review_resolution' in row:
                # Policy is independent of pagination. Only a complete count
                # is an exact total, including outdated unresolved threads.
                resolution = row['review_resolution']
                if (not isinstance(resolution, dict) or resolution.get('head_sha') != value['head_sha']
                        or type(resolution.get('complete')) is not bool
                        or 'required' not in resolution
                        or (resolution['required'] is not None and resolution['required'] is not value['conversation_required'])
                        or (resolution['complete'] and (type(resolution.get('unresolved')) is not int
                            or resolution['unresolved'] != value['unresolved']))):
                    raise ValueError('Conflicting review resolution and merge readiness')
            if checked <= now < expires:
                result[field] = dict(value)
    return result


def discard_step_attention(item):
    # Only a supplied personal turn expires. Legacy highlights and unrelated
    # attention evidence are independent, as are all action watermarks.
    if 'attention_fields' in item:
        item['attention_fields'] = [field for field in item['attention_fields'] if field != 'my_review']


def next_step_fields(row, item, source_time, now, complete):
    """Validate producer-owned display evidence independently of action gates."""
    fields = {}
    if 'viewer_is_reviewer' in row:
        if (row['viewer_is_reviewer'] is not True or item.get('viewer_is_author') is not False
                or item['state'] != 'OPEN' or not item.get('head_sha')):
            raise ValueError('Invalid PR reviewer binding')
        fields['viewer_is_reviewer'] = True
    if 'next_step' not in row and 'next_step_expires_at' not in row:
        return fields
    step, expires = row.get('next_step'), row.get('next_step_expires_at')
    role = 'mine' if item.get('viewer_is_author') else 'reviewing' if fields else 'other'
    if (item['state'] != 'OPEN' or 'viewer_is_author' not in item or not item.get('head_sha')
            or not item['base'] or not item['author'] or not isinstance(step, dict)
            or set(step) != {'role', 'needs_me', 'head_sha', 'label', 'detail', 'secondary'}
            or step['head_sha'] != item['head_sha'] or step['role'] != role
            or type(step['needs_me']) is not bool or type(expires) is not int
            or not isinstance(step['secondary'], list) or len(step['secondary']) > 16
            or not source_time or not 0 < expires <= source_time.timestamp() + 7200):
        raise ValueError('Invalid PR next step')
    label = clean(step['label'], 100)
    detail = clean(step['detail'], 2000)
    secondary = [clean(text, 100) for text in step['secondary']]
    if not label or not all(secondary):
        raise ValueError('Empty PR next step label')
    if complete and source_time <= now and now.timestamp() < expires:
        fields.update(next_step=dict(step, label=label, detail=detail, secondary=secondary),
                      next_step_expires_at=expires)
    return fields


def validate_snapshot(blob, repo, *, now=None):
    """Small normalized contract, produced and filtered outside Harken."""
    if (not isinstance(blob, dict) or type(blob.get('schema_version')) is not int or blob['schema_version'] != 1
            or blob.get('repository') != repo or type(blob.get('stale')) is not bool
            or stamp(blob.get('updated_at')) is None or not isinstance(blob.get('items'), list)
            or len(blob['items']) > MAX_ROWS or type(blob.get('truncated', False)) is not bool):
        raise ValueError('Invalid PR snapshot')
    source_time = explicit_stamp(blob['updated_at'])
    if 'recently_merged' in blob and (source_time is None or source_time > (
            now if now is not None else datetime.now(timezone.utc))):
        raise ValueError('Invalid recently merged PR source timestamp')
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
        for field in ('review_tooltip', 'my_review_tooltip'):
            if field in row:
                items[-1][field] = clean(row[field], 2000)
        if 'head_sha' in row:
            head = row['head_sha']
            if not isinstance(head, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', head):
                raise ValueError('Invalid PR head')
            items[-1]['head_sha'] = head
        if 'approval_presentation' in row:
            value = row['approval_presentation']
            if (not isinstance(value, dict) or set(value) != {'head_sha', 'review_decision', 'state', 'summary'}
                    or row['state'] != 'OPEN' or 'head_sha' not in items[-1]
                    or value.get('head_sha') != items[-1]['head_sha']
                    or value.get('review_decision') != 'APPROVED'
                    or value.get('state') not in ('clean', 'followups')):
                raise ValueError('Invalid approval presentation')
            summary = clean(value.get('summary'), 1000)
            if not summary:
                raise ValueError('Approval presentation requires a summary')
            items[-1]['approval_presentation'] = {**value, 'summary': summary}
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
        items[-1].update(next_step_fields(row, items[-1], source_time, now or datetime.now(timezone.utc),
                                          not blob['stale'] and not blob.get('truncated')))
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
            if 'next_step' in row and 'next_step' not in items[-1]:
                discard_step_attention(items[-1])
        items[-1].update(readiness_reports(row, now or datetime.now(timezone.utc)))
        if (items[-1].get('approval_classification', {}).get('state') == 'unknown'
                or 'approval_classification' in row and 'approval_classification' not in items[-1]):
            items[-1].pop('approval_presentation', None)
        items[-1]['title_links'] = title_links(row.get('title_links', []), items[-1]['title'])
        if 'field_versions' in row:
            versions = row['field_versions']
            if (tracking is None or not isinstance(versions, dict) or set(versions) - CHANGE_FIELDS
                    or any(type(version) is not int or not 1 <= version <= tracking['version']
                           for version in versions.values())):
                raise ValueError('Invalid producer field versions')
            items[-1]['field_versions'] = dict(versions)
    recent = validate_recent_merges(blob.get('recently_merged', []), repo, seen, source_time)
    result = {'repository': repo, 'items': items, 'recently_merged': recent, 'updated_at': blob['updated_at'],
              'stale': blob['stale'], 'truncated': blob.get('truncated', False)}
    if tracking is not None:
        result['change_tracking'] = tracking
    return result


def validate_envelope(blob, repositories, *, now=None):
    """Schema 2 is an exact allowlisted set of independently validated v1 sections."""
    if (not isinstance(blob, dict) or set(blob) != {'schema_version', 'repositories'}
            or type(blob['schema_version']) is not int or blob['schema_version'] != 2
            or not isinstance(blob['repositories'], list)
            or len(blob['repositories']) != len(repositories)):
        raise ValueError('Invalid PR snapshot envelope')
    now = now if now is not None else datetime.now(timezone.utc)
    sections, seen = [], set()
    for section in blob['repositories']:
        if (not isinstance(section, dict) or not isinstance(section.get('repository'), str)
                or section['repository'] not in repositories or section['repository'] in seen
                or 'truncated' not in section):
            raise ValueError('Invalid PR repository section')
        seen.add(section['repository'])
        sections.append(validate_snapshot(section, section['repository'], now=now))
    if (seen != set(repositories)
            or sum(len(section['items']) + len(section['recently_merged']) for section in sections) > MAX_ROWS):
        raise ValueError('Invalid PR snapshot aggregate')
    return {'repository': None, 'repositories': sections, 'items': [],
            'updated_at': min((section['updated_at'] for section in sections), key=stamp),
            'stale': any(section['stale'] for section in sections),
            'truncated': any(section['truncated'] for section in sections)}


def snapshot_sections(snapshot):
    """Return normalized v1 API sections, preserving v1 callers unchanged."""
    if not isinstance(snapshot, dict):
        return []
    if 'repositories' in snapshot:
        sections = snapshot['repositories']
        return sections if isinstance(sections, list) and all(isinstance(section, dict) for section in sections) else []
    return [snapshot]


def action_snapshot(snapshot, action):
    """Select one fresh, complete child by the existing action identity, or fail closed."""
    if not isinstance(action, dict):
        return None
    try:
        marker = change_tracking({key: action[key] for key in ('generation', 'version')})
    except (KeyError, ValueError):
        return None
    if (not isinstance(action.get('snapshot_id'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', action['snapshot_id'])
            or type(action.get('number')) is not int or not 1 <= action['number'] <= 9999999999):
        return None
    matches = [section for section in snapshot_sections(snapshot)
               if section.get('snapshot_id') == action['snapshot_id']
               and section.get('change_tracking') == marker
               and sum(row.get('number') == action['number'] and row.get('state') != 'DRAFT' for row in section.get('items', [])
                       if isinstance(row, dict)) == 1]
    if len(matches) != 1:
        return None
    selected = matches[0]
    return selected if (selected.get('status') == 'ok' and selected.get('stale') is False
                        and selected.get('truncated') is False) else None


def unavailable_snapshot(snapshot):
    """Retain last-good data without leaving any cached child actionable."""
    result = dict(snapshot, status='unavailable', stale=True)
    if 'repositories' in snapshot:
        result['repositories'] = [dict(section, status='unavailable', stale=True)
                                  for section in snapshot_sections(snapshot)]
    return current_recent_merges(result)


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
                if (not isinstance(item, dict) or set(item) not in (
                        {'root', 'key', 'repository'}, {'root', 'key', 'repositories'})):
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
                if 'repositories' in item:
                    repos = item['repositories']
                    if (not isinstance(repos, list) or not 1 <= len(repos) <= MAX_REPOSITORIES
                            or any(repository(value) != value for value in repos)
                            or len(set(repos)) != len(repos)):
                        raise ValueError()
                    repo = tuple(sorted(repos))
                else:
                    repo = repository(item['repository'])
                if key in keys and keys[key] != repo:
                    raise ValueError()
                keys[key] = repo
                self.projects.append((root, key, repo))
            self.projects.sort(key=lambda item: len(item[0].parts), reverse=True)
            self.inbox = inbox
        except (OSError, ValueError, TypeError, RecursionError):
            raise ValueError('Invalid connectors config: private 0600 JSON with inbox and project root/key/repository or repositories mappings required') from None

    @property
    def enabled(self):
        return self.inbox is not None

    def project_mapping(self, project):
        if not isinstance(project, str) or not Path(project).is_absolute():
            return None
        path = Path(os.path.normpath(project))
        return next(((key, repo) for root, key, repo in self.projects if path == root or root in path.parents), None)

    def summaries(self, projects, views=None, *, revisions=None):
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
            sections = snapshot_sections(snapshot)
            if revisions is not None:
                # Replacement invalidates exact action pins even if no field changed.
                # Freshness can also lapse without a replacement.
                revisions[project] = [[section.get('snapshot_id'), section['status']] for section in sections]
            if snapshot.get('status') in ('ok', 'stale'):
                counts[project] = sum(len(section['items']) for section in sections)
            markers = [{'repository':section['repository'], **section['change_tracking'],
                        'unseen':section.get('update_unseen') is True}
                       for section in sections if section.get('change_tracking')]
            if 'repositories' in snapshot:
                updates[project] = {'repositories': markers}
            elif markers:
                updates[project] = markers[0]
        return counts, updates

    def counts(self, projects):
        """Delivered snapshot row counts for current authorized projects only."""
        return self.summaries(projects)[0]

    def read(self, project):
        mapping = self.project_mapping(project)
        multi = mapping is not None and isinstance(mapping[1], tuple)
        result = {'repository': mapping[1] if mapping and not multi else None,
                  'items': [], 'recently_merged': [], 'updated_at': None, 'stale': True,
                  'status': 'unmapped' if self.enabled else 'disabled', 'truncated': False}
        if multi:
            result['repositories'] = []
        if not self.enabled or mapping is None:
            return result
        key, repo = mapping
        # Overlapping polls wait for a short read. A stuck one still fails closed.
        if not self.lock.acquire(timeout=0.25):
            return unavailable_snapshot(self.last_good.get(key, result))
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
            now = datetime.now(timezone.utc)
            parsed = validate_envelope(blob, repo, now=now) if multi else validate_snapshot(blob, repo, now=now)
            # File replacement identifies an export, even when cached source
            # data and its collection timestamp are unchanged. Never expose
            # host paths/inodes or freshen the producer's source timestamp.
            identity = (key, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            for section in snapshot_sections(parsed):
                section_identity = (*identity, section['repository']) if multi else identity
                section['snapshot_id'] = hashlib.sha256(repr(section_identity).encode()).hexdigest()
                age = (now - stamp(section['updated_at'])).total_seconds()
                section['stale'] = section['stale'] or not 0 <= age <= 7200
                section['status'] = 'stale' if section['stale'] else 'ok'
            if multi:
                parsed['stale'] = any(section['stale'] for section in parsed['repositories'])
                parsed['status'] = 'stale' if parsed['stale'] else 'ok'
            parsed = current_recent_merges(parsed, now)
            self.last_good[key] = parsed
            return parsed
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return unavailable_snapshot(self.last_good.get(key, result))
        finally:
            self.lock.release()
