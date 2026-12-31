"""Shared, per-PR action acknowledgments in the submission journal.

Store(journal).decorate(snapshot) returns snapshot/item copies with ack_policy
'action', update_unseen, the legacy seen_version baseline, and per-item
handled_version/updated_fields. Display reads never store acknowledgment state.
Only producer versions are compared; PR values, timestamps and export identities
never establish a baseline. Optional producer attention_fields filters the shared
update_unseen summary, not raw updated_fields or handled watermarks. An explicit
empty list means waiting/no viewer task; missing metadata keeps legacy behavior.
Snapshots without tracking remain unmarked.

acknowledge_action(snapshot, generation, version, snapshot_id, number) requires
the exact fresh, complete current snapshot re-read by the caller. The caller owns
authorization, re-reading, and proof that the corresponding PR action was
successfully forwarded; this helper does not verify action receipts. Only that
PR's action watermark advances, monotonically. acknowledge() is retired and
always rejects view acknowledgments.

The old connector_views table is read only as a migration baseline. New receipts
store only repository/generation/PR number/version and an ordering counter, never
PR text or snapshot tokens. Up to 16 action generations are retained per
repository, pruned only during successful actions. Absent PR numbers are kept
within retained generations so reappearing PRs retain their watermarks.
"""
import contextlib
import re
import sqlite3


MAX_VERSION = 9007199254740991
MAX_NUMBER = 9999999999
FIELDS = ('number', 'title', 'author', 'base', 'state', 'review', 'my_review',
          'ci', 'merge', 'created', 'updated', 'p0')
_GENERATION = re.compile(r'[0-9a-f]{32}')
_SNAPSHOT_ID = re.compile(r'[0-9a-f]{64}')
_REPOSITORY = re.compile(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+')
_RETAIN_GENERATIONS = 16


class StorageUnavailable(OSError):
    """Action storage is unavailable; database details are not public."""


def _hex(value, pattern):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError('Invalid snapshot identity')
    return value


def _version(value, maximum=MAX_VERSION):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError('Invalid change version')
    return value


def _number(value):
    if type(value) is not int or not 1 <= value <= MAX_NUMBER:
        raise ValueError('Invalid PR number')
    return value


def _repository(value):
    if not isinstance(value, str) or _REPOSITORY.fullmatch(value) is None:
        raise ValueError('Expected a canonical host/owner/repo identity')
    host, owner, repo = value.split('/')
    if (owner in ('.', '..') or repo in ('.', '..') or len(host) > 253
            or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                       for part in host.split('.'))):
        raise ValueError('Invalid repository identity')
    return value


def _prepare(snapshot):
    """Validate presentation metadata without normalizing producer PR values."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('items'), list):
        raise ValueError('Expected a PR snapshot')
    for flag in ('stale', 'truncated'):
        if flag in snapshot and type(snapshot[flag]) is not bool:
            raise ValueError('Invalid snapshot freshness flag')
    if 'snapshot_id' in snapshot:
        _hex(snapshot['snapshot_id'], _SNAPSHOT_ID)
    tracking = None
    result = dict(snapshot)
    if 'change_tracking' in snapshot:
        marker = snapshot['change_tracking']
        if not isinstance(marker, dict) or set(marker) != {'generation', 'version'}:
            raise ValueError('Invalid change tracking')
        tracking = (_repository(snapshot.get('repository')),
                    _hex(marker['generation'], _GENERATION), _version(marker['version']))
        result['change_tracking'] = dict(marker)
    items = []
    numbers = set()
    for item in snapshot['items']:
        if not isinstance(item, dict):
            raise ValueError('Expected a PR item')
        row = dict(item)
        if tracking is not None:
            number = _number(item.get('number'))
            if number in numbers:
                raise ValueError('Duplicate PR number')
            numbers.add(number)
        if 'field_versions' in item:
            versions = item['field_versions']
            if (tracking is None or not isinstance(versions, dict)
                    or any(field not in FIELDS for field in versions)):
                raise ValueError('Invalid field versions')
            for version in versions.values():
                _version(version, tracking[2])
            row['field_versions'] = dict(versions)
        if 'attention_fields' in item:
            fields = item['attention_fields']
            if (not isinstance(fields, list) or len(fields) > 4
                    or any(not isinstance(field, str) or field not in ('review', 'my_review', 'ci', 'merge') for field in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError('Invalid producer attention fields')
            row['attention_fields'] = list(fields)
        items.append(row)
    result['items'] = items
    return result, tracking


def _present(snapshot, top, baseline, actions):
    snapshot.update(ack_policy='action', update_unseen=False, seen_version=baseline)
    for item in snapshot['items']:
        handled = max(baseline, actions.get(item.get('number'), 0)) if top else 0
        versions = item.get('field_versions')
        item.update(handled_version=handled,
                    updated_fields=[field for field in FIELDS
                                    if versions is not None and versions.get(field, 0) > handled])
        # A display-only draft has no action with which to clear a watermark.
        # In particular, do not apply the unversioned legacy fallback to it.
        if item.get('state') == 'DRAFT':
            item['updated_fields'] = []
            continue
        attention = item.get('attention_fields')
        if attention is None:  # Unknown/legacy policy preserves existing alerts.
            current = max(versions.values(), default=0) if versions is not None else top
        elif versions is None:
            current = top if attention else 0
        else:
            current = max((versions.get(field, 0) for field in attention), default=0)
        if current > handled:
            snapshot['update_unseen'] = True
    return snapshot


class Store:
    def __init__(self, journal):
        self.journal = journal
        with self._transaction(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS connector_views ('
                       'repository TEXT NOT NULL, generation TEXT NOT NULL, '
                       'seen_version INTEGER NOT NULL CHECK (seen_version BETWEEN 1 AND 9007199254740991), '
                       'ack_order INTEGER NOT NULL, PRIMARY KEY (repository, generation))')
            db.execute('CREATE TABLE IF NOT EXISTS connector_actions ('
                       'repository TEXT NOT NULL, generation TEXT NOT NULL, '
                       'number INTEGER NOT NULL CHECK (number BETWEEN 1 AND 9999999999), '
                       'handled_version INTEGER NOT NULL CHECK (handled_version BETWEEN 1 AND 9007199254740991), '
                       'ack_order INTEGER NOT NULL, PRIMARY KEY (repository, generation, number))')

    @contextlib.contextmanager
    def _transaction(self, *, write=False):
        try:
            # SQLite serializes independent journals too, not just this lock.
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        except (OSError, sqlite3.Error):
            raise StorageUnavailable('PR view storage is unavailable') from None

    @staticmethod
    def _watermarks(db, repository, generation):
        row = db.execute('SELECT seen_version FROM connector_views '
                         'WHERE repository=? AND generation=?', (repository, generation)).fetchone()
        baseline = row[0] if row is not None else 0
        actions = {row[0]: row[1] for row in db.execute(
            'SELECT number,handled_version FROM connector_actions '
            'WHERE repository=? AND generation=?', (repository, generation))}
        return baseline, actions

    def decorate(self, snapshot):
        """Copy and mark sections using the existing per-repository watermarks."""
        result, tracking = _prepare(snapshot)
        if 'repositories' in result:
            sections = result['repositories']
            if (tracking is not None or result.get('repository') is not None or result['items']
                    or not isinstance(sections, list) or len(sections) > 8
                    or any(not isinstance(section, dict) or 'repositories' in section for section in sections)):
                raise ValueError('Invalid repository sections')
            repositories = [_repository(section.get('repository')) for section in sections]
            if len(set(repositories)) != len(repositories):
                raise ValueError('Duplicate repository section')
            result['repositories'] = [self.decorate(section) for section in sections]
            result.update(ack_policy='action', update_unseen=any(
                section['update_unseen'] for section in result['repositories']))
            return result
        if tracking is None:
            return _present(result, 0, 0, {})
        repository, generation, top = tracking
        with self._transaction() as db:
            baseline, actions = self._watermarks(db, repository, generation)
        return _present(result, top, baseline, actions)

    def acknowledge(self, snapshot, generation, version, snapshot_id):
        """Reject the retired view-acknowledgment API without accessing storage."""
        raise ValueError('PR view acknowledgment is retired; a forwarded action is required')

    def acknowledge_action(self, snapshot, generation, version, snapshot_id, number):
        """Acknowledge one PR after the caller verifies a forwarded action receipt."""
        result, tracking = _prepare(snapshot)
        _hex(generation, _GENERATION)
        _version(version)
        _hex(snapshot_id, _SNAPSHOT_ID)
        _number(number)
        if (tracking is None or tracking[1:] != (generation, version)
                or result.get('snapshot_id') != snapshot_id or result.get('status') != 'ok'
                or result.get('stale') is not False or result.get('truncated') is not False
                or not any(item['number'] == number and item.get('state') != 'DRAFT' for item in result['items'])):
            raise ValueError('PR snapshot changed or is not fresh and complete')
        repository = tracking[0]
        with self._transaction(write=True) as db:
            order = db.execute('SELECT COALESCE(MAX(ack_order), 0) + 1 FROM connector_actions '
                               'WHERE repository=?', (repository,)).fetchone()[0]
            db.execute('INSERT INTO connector_actions '
                       '(repository,generation,number,handled_version,ack_order) '
                       'VALUES (?,?,?,?,?) ON CONFLICT(repository,generation,number) DO UPDATE SET '
                       'handled_version=MAX(connector_actions.handled_version,excluded.handled_version), '
                       'ack_order=excluded.ack_order', (repository, generation, number, version, order))
            db.execute('DELETE FROM connector_actions WHERE repository=? AND generation NOT IN '
                       '(SELECT generation FROM connector_actions WHERE repository=? '
                       'GROUP BY generation ORDER BY MAX(ack_order) DESC LIMIT ?)',
                       (repository, repository, _RETAIN_GENERATIONS))
            baseline, actions = self._watermarks(db, repository, generation)
        return _present(result, version, baseline, actions)
