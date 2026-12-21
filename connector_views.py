"""Shared PR viewed-version presentation state in the submission journal.

Store(journal).decorate(snapshot) returns snapshot/item copies with update_unseen,
seen_version and per-item updated_fields. Only producer versions are compared;
PR values, source timestamps and export identities never establish a baseline.
Snapshots without change_tracking retain the legacy, unmarked presentation.

acknowledge(snapshot, generation, version, snapshot_id) requires the exact fresh,
complete snapshot the caller just re-read for an authorized project. The caller
owns authorization and re-reading; this module never opens a producer path or
accepts a request-supplied repository. Mismatches raise ValueError for the caller
to translate to a conflict. An older concurrent receipt cannot acknowledge a
newer version or regress an existing receipt. Returned field markers reflect
the saved receipt; a UI may keep already-rendered dots until its next refresh.

Only repository/generation/version and an acknowledgement ordering counter are
stored. Up to 16 acknowledged generations are retained per repository, pruned
only after a successful acknowledgement, never on a display read.
"""
import contextlib
import re
import sqlite3


MAX_VERSION = 9007199254740991
FIELDS = ('number', 'title', 'author', 'base', 'state', 'review', 'my_review',
          'ci', 'created', 'updated', 'p0')
_GENERATION = re.compile(r'[0-9a-f]{32}')
_SNAPSHOT_ID = re.compile(r'[0-9a-f]{64}')
_REPOSITORY = re.compile(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+')
_RETAIN_GENERATIONS = 16


class StorageUnavailable(OSError):
    """View storage is unavailable; database details are not public."""


def _hex(value, pattern):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError('Invalid snapshot identity')
    return value


def _version(value, maximum=MAX_VERSION):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError('Invalid change version')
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
    for item in snapshot['items']:
        if not isinstance(item, dict):
            raise ValueError('Expected a PR item')
        row = dict(item)
        if 'field_versions' in item:
            versions = item['field_versions']
            if (tracking is None or not isinstance(versions, dict)
                    or any(field not in FIELDS for field in versions)):
                raise ValueError('Invalid field versions')
            for version in versions.values():
                _version(version, tracking[2])
            row['field_versions'] = dict(versions)
        items.append(row)
    result['items'] = items
    return result, tracking


def _present(snapshot, top, seen):
    snapshot.update(update_unseen=top > seen, seen_version=seen)
    for item in snapshot['items']:
        versions = item.get('field_versions', {})
        item['updated_fields'] = [field for field in FIELDS if versions.get(field, 0) > seen]
    return snapshot


class Store:
    def __init__(self, journal):
        self.journal = journal
        with self._transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS connector_views ('
                       'repository TEXT NOT NULL, generation TEXT NOT NULL, '
                       'seen_version INTEGER NOT NULL CHECK (seen_version BETWEEN 1 AND 9007199254740991), '
                       'ack_order INTEGER NOT NULL, PRIMARY KEY (repository, generation))')

    @contextlib.contextmanager
    def _transaction(self):
        try:
            # SQLite serializes independent journals too, not just this lock.
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        except (OSError, sqlite3.Error):
            raise StorageUnavailable('PR view storage is unavailable') from None

    @staticmethod
    def _seen(db, repository, generation):
        row = db.execute('SELECT seen_version FROM connector_views '
                         'WHERE repository=? AND generation=?', (repository, generation)).fetchone()
        return row[0] if row is not None else 0

    def decorate(self, snapshot):
        """Copy and mark a snapshot, without storing a baseline or receipt."""
        result, tracking = _prepare(snapshot)
        if tracking is None:
            return _present(result, 0, 0)
        repository, generation, top = tracking
        with self._transaction() as db:
            seen = self._seen(db, repository, generation)
        return _present(result, top, seen)

    def acknowledge(self, snapshot, generation, version, snapshot_id):
        """Record only an exact, freshly re-read producer version, monotonically."""
        result, tracking = _prepare(snapshot)
        _hex(generation, _GENERATION)
        _version(version)
        _hex(snapshot_id, _SNAPSHOT_ID)
        if (tracking is None or tracking[1:] != (generation, version)
                or result.get('snapshot_id') != snapshot_id or result.get('status') != 'ok'
                or result.get('stale') is not False or result.get('truncated') is not False):
            raise ValueError('PR snapshot changed or is not fresh and complete')
        repository = tracking[0]
        with self._transaction() as db:
            order = db.execute('SELECT COALESCE(MAX(ack_order), 0) + 1 FROM connector_views '
                               'WHERE repository=?', (repository,)).fetchone()[0]
            db.execute('INSERT INTO connector_views (repository,generation,seen_version,ack_order) '
                       'VALUES (?,?,?,?) ON CONFLICT(repository,generation) DO UPDATE SET '
                       'seen_version=MAX(connector_views.seen_version,excluded.seen_version), '
                       'ack_order=excluded.ack_order', (repository, generation, version, order))
            db.execute('DELETE FROM connector_views WHERE repository=? AND generation NOT IN '
                       '(SELECT generation FROM connector_views WHERE repository=? '
                       'ORDER BY ack_order DESC LIMIT ?)',
                       (repository, repository, _RETAIN_GENERATIONS))
            seen = self._seen(db, repository, generation)
        return _present(result, version, seen)
