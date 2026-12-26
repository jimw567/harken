"""Private shared display order for authorized canonical Harken threads.

Callers discover, bind /clear continuations, and authorize inside the supplied
callback, under the export lock. Numbers are current one-based order positions,
not stable identities. This registry is not a session router or access source.
"""
from concurrent.futures import Future
from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import threading


MAX_THREADS = 1024
MAX_ORDER_BODY = 80 * 1024
REVISION = re.compile(r'[a-f0-9]{32}')
FIELDS = ('id', 'title', 'project', 'cli', 'status', 'server', 'pane')
ID = re.compile(r'[a-f0-9]{64}')


class Discovery(list):
    """Available authorized rows plus whether all live servers were queried."""
    def __init__(self, rows=(), *, complete=True):
        super().__init__(rows)
        self.complete = complete


class RegistryError(RuntimeError):
    """Safe to surface without leaking paths, identities, or discovery content."""


class OrderConflict(RuntimeError):
    """A stale revision or non-current list; reload rather than retry blindly."""


class DiscoveryIncomplete(RuntimeError):
    """Order saves are unavailable while a provider's live listing is incomplete."""


def order_payload(payload):
    """Exact bounded CAS request; never coerce IDs or accept duplicate keys."""
    if not isinstance(payload, dict) or set(payload) != {'thread_ids', 'revision'}:
        raise ValueError('Exact thread_ids and revision required')
    ids, revision = payload['thread_ids'], payload['revision']
    if (not isinstance(revision, str) or not REVISION.fullmatch(revision)
            or not isinstance(ids, list) or len(ids) > MAX_THREADS
            or any(not isinstance(identity, str) or not ID.fullmatch(identity) for identity in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Invalid thread order or revision')
    return ids, revision


def parse_order_payload(body):
    def unique_keys(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate thread order field')
            value[key] = item
        return value
    if len(body) > MAX_ORDER_BODY:
        raise ValueError('Thread order body too large')
    payload = json.loads(body, object_pairs_hook=unique_keys)
    order_payload(payload)
    return payload


class ThreadRegistry:
    database_name = 'thread-registry.sqlite3'
    export_name = 'thread-map.json'
    lock_name = 'thread-map.lock'

    def __init__(self, directory):
        self.root = Path(directory)
        self._flight_lock = threading.Lock()
        self._read_flight = None
        self._write_generation = 0
        self._read_flight_generation = None
        try:
            with self._locked() as directory_fd:
                self._check_files(directory_fd)
                with self._connect(directory_fd) as db:
                    db.execute('BEGIN IMMEDIATE')
                    db.execute('CREATE TABLE IF NOT EXISTS thread_order ('
                               'singleton INTEGER PRIMARY KEY CHECK(singleton=1), '
                               'ids TEXT NOT NULL, revision TEXT NOT NULL)')
                    db.execute('INSERT OR IGNORE INTO thread_order VALUES (1, ?, ?)',
                               ('[]', secrets.token_hex(16)))
                    db.commit()
        except (OSError, ValueError, sqlite3.Error):
            raise RegistryError('Private thread registry unavailable') from None

    @staticmethod
    def _private(info, directory=False):
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        mode = 0o700 if directory else 0o600
        if (not kind(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != mode
                or (not directory and info.st_nlink != 1)):
            raise RegistryError('Unsafe private thread registry storage')

    @contextmanager
    def _locked(self):
        # The caller's existing state directory must never resolve into HOME.
        if (not self.root.is_absolute() or self.root.is_symlink()
                or self.root.resolve().is_relative_to(Path.home().resolve())):
            raise RegistryError('Unsafe private thread registry directory')
        directory_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self._private(os.fstat(directory_fd), directory=True)
            lock_fd = os.open(self.lock_name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                              0o600, dir_fd=directory_fd)
            try:
                self._private(os.fstat(lock_fd))
                # Separate open descriptions serialize threads as well as processes.
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                try:
                    self._private(os.fstat(directory_fd), directory=True)
                    yield directory_fd
                finally:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)
        finally:
            os.close(directory_fd)

    def _check_files(self, directory_fd):
        # Check without opening, so FIFOs/devices cannot block or be followed.
        for name in (self.export_name, self.database_name, self.database_name + '-journal',
                     self.database_name + '-wal', self.database_name + '-shm'):
            try:
                info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            self._private(info)

    @contextmanager
    def _connect(self, directory_fd):
        fd = os.open(self.database_name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600, dir_fd=directory_fd)
        try:
            self._private(os.fstat(fd))
            # The 0700 parent excludes other users. Recheck its identity before
            # SQLite opens the filename (SQLite has no dir_fd connection API).
            info = os.stat(self.root, follow_symlinks=False)
            pinned = os.fstat(directory_fd)
            if (info.st_dev, info.st_ino) != (pinned.st_dev, pinned.st_ino):
                raise RegistryError('Private thread registry directory changed')
            db = sqlite3.connect(self.root / self.database_name, timeout=10)
            try:
                db.execute('PRAGMA synchronous=FULL')
                yield db
            finally:
                db.close()
        finally:
            os.close(fd)

    @staticmethod
    def _rows(agents):
        if not isinstance(agents, (list, tuple)) or len(agents) > MAX_THREADS:
            raise RegistryError('Invalid or oversized current thread list')
        rows, seen = [], set()
        for agent in agents:
            if not isinstance(agent, dict):
                raise RegistryError('Invalid current thread identity')
            identity = agent.get('id')
            if not isinstance(identity, str) or not ID.fullmatch(identity) or identity in seen:
                raise RegistryError('Invalid or ambiguous current thread identity')
            seen.add(identity)
            row = {}
            for field in FIELDS:
                value = agent.get(field, '')
                limit = 4096 if field in ('title', 'project') else 256
                if not isinstance(value, str) or len(value.encode('utf-8')) > limit:
                    raise RegistryError('Invalid current thread metadata')
                row[field] = value
            rows.append(row)
        return rows

    def _export(self, directory_fd, rows, revision):
        content = {'schema_version': 1, 'order_revision': revision, 'threads': rows}
        try:
            existing_fd = os.open(self.export_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        else:
            with os.fdopen(existing_fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                self._private(info)
                # Bound reads even if the same-user file was replaced manually.
                if info.st_size <= 64 * 1024 * 1024:
                    try:
                        previous = json.loads(stream.read(64 * 1024 * 1024 + 1))
                        if isinstance(previous, dict) and set(previous) == set(content) | {'updated_at'} and all(previous[key] == value for key, value in content.items()):
                            return
                    except (ValueError, UnicodeError):
                        pass
        snapshot = dict(content, updated_at=datetime.now(timezone.utc).isoformat())
        body = (json.dumps(snapshot, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')
        temporary = '.thread-map-' + secrets.token_hex(16) + '.tmp'
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory_fd)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            # Recheck immediately before replacing; do not repair unsafe targets.
            self._check_files(directory_fd)
            os.replace(temporary, self.export_name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            os.fsync(directory_fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory_fd)
            except FileNotFoundError:
                pass

    def lookup(self, discover_authorized, *, reorder=None, fresh=False):
        """Coalesce overlapping read-only listings; never cache later reads.

        One server owns this registry/authorization callback. Clients already
        waiting on the same discovery share its result instead of each repeating
        slow Herdr subprocesses behind the export lock. CAS writes never coalesce.
        fresh=True also bypasses and invalidates flights for a caller performing
        a display-metadata save inside the serialized discovery callback.
        Order saves remain serialized by the existing cross-process registry
        lock and perform their own fresh discovery and revision check.
        """
        if reorder is not None or fresh:
            try:
                return self._lookup(discover_authorized, reorder=reorder)
            finally:
                # A GET begun after any save attempt must not join an older
                # flight that observed pre-save ordering or an older failure.
                with self._flight_lock:
                    self._write_generation += 1
        with self._flight_lock:
            future = self._read_flight if self._read_flight_generation == self._write_generation else None
            leader = future is None
            if leader:
                future = Future()
                self._read_flight = future
                self._read_flight_generation = self._write_generation
        if not leader:
            return copy.deepcopy(future.result())
        try:
            result = self._lookup(discover_authorized)
            future.set_result(result)
            return copy.deepcopy(result)
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._flight_lock:
                if self._read_flight is future:
                    self._read_flight = None

    def _lookup(self, discover_authorized, *, reorder=None):
        """Discover and return canonical order, or compare-and-swap that order.

        Complete discovery removes absent IDs; partial discovery retains their
        saved slots without returning stale rows and rejects order saves. New IDs
        append in discovery order. Unchanged polls do not write SQLite or export;
        metadata-only changes keep the order revision. Export is serialized
        with discovery across processes. Failed exports never report success;
        the prior snapshot may remain stale and a committed order may need a
        fresh GET to reconcile. No CLI actions or automatic retries occur.
        """
        desired, expected = order_payload(reorder) if reorder is not None else (None, None)
        try:
            with self._locked() as directory_fd:
                self._check_files(directory_fd)
                agents = discover_authorized()
                complete = getattr(agents, 'complete', True)
                if type(complete) is not bool:
                    raise RegistryError('Invalid discovery completeness')
                rows = self._rows(agents)
                by_id = {row['id']: row for row in rows}
                with self._connect(directory_fd) as db:
                    saved = db.execute('SELECT ids,revision FROM thread_order WHERE singleton=1').fetchone()
                    if saved is None:
                        raise RegistryError('Invalid stored thread order')
                    persisted, revision = json.loads(saved[0]), saved[1]
                    try:
                        order_payload({'thread_ids': persisted, 'revision': revision})
                    except ValueError:
                        raise RegistryError('Invalid stored thread order') from None
                    order = [identity for identity in persisted if not complete or identity in by_id]
                    known = set(order)
                    order.extend(row['id'] for row in rows if row['id'] not in known)
                    if len(order) > MAX_THREADS:
                        raise RegistryError('Oversized saved thread order')
                    saved_revision = revision
                    if order != persisted:
                        revision = secrets.token_hex(16)
                    incomplete = desired is not None and not complete
                    conflict = desired is not None and (incomplete or expected != revision or set(desired) != set(order))
                    if desired is not None and not conflict and desired != order:
                        order = list(desired)
                        revision = secrets.token_hex(16)
                    if order != persisted or revision != saved_revision:
                        db.execute('UPDATE thread_order SET ids=?,revision=? WHERE singleton=1',
                                   (json.dumps(order, separators=(',', ':')), revision))
                        db.commit()
                ordered_rows = [dict(by_id[identity], number=index)
                                for index, identity in enumerate(order, 1) if identity in by_id]
                self._export(directory_fd, ordered_rows, revision)
                if incomplete:
                    raise DiscoveryIncomplete('Live discovery is incomplete; order cannot be saved')
                if conflict:
                    raise OrderConflict('Thread order changed; reload current threads before reordering')
                by_agent = {a['id']: a for a in agents}
                return {'order_revision': revision, 'discovery_complete': complete,
                        'threads': [dict(by_agent[row['id']], number=row['number']) for row in ordered_rows]}
        except (OSError, ValueError, sqlite3.Error):
            raise RegistryError('Private thread registry lookup or export unavailable') from None
