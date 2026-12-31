"""Durable display activity, independent of operational agent status.

Callers authorize live agents before calling this store. An agent needs its exact
64-lowercase-hex id and a nonempty session; server/pane/terminal/cli, when present,
are also bound exactly. Display numbers, titles and status never identify a row.

observe(agents, responses, response_times=None) returns shallow agent copies with
activity fields. Optional response_times maps ids to saved response Unix seconds;
missing/invalid-source times stay unknown, never replaced with discovery time.
responses maps ids to fingerprints of actual assistant responses. Missing keys
and None (no assistant response in the available snapshot) preserve prior
response evidence. The initial actual response is unread, not a read baseline.

token_for(agent, response_fingerprint) purely derives a snapshot token (or None)
without observing potentially older response evidence back into the database.

visit(agent, response_token=None, *, visited=False) returns activity fields only.
It requires a previously observed exact binding. Only visited=True records a
visit, and only the current bound token acknowledges a response. None never
acknowledges. Tokens belong with the exact /messages snapshot rendered by the
client; listing callers should omit them. No raw session or response is stored.

Quiet starts 30 minutes after the later of the last visit and the latest response.
Until then recently_completed marks a thread whose response started that period or
came less than 30 minutes before the last visit. Callers show it only when ready.

Identical polls have no writes except an hourly last-observed heartbeat. Rows
not observed for 30 days are purged, at most daily per Store, on observation.
"""
import contextlib
import hashlib
import json
import math
import re
import sqlite3
import time


QUIET_SECONDS = 1800
RECENT_RESPONSE_SECONDS = 2 * 60 * 60
_RETENTION_SECONDS = 30 * 24 * 60 * 60
_HEARTBEAT_SECONDS = 60 * 60
_PURGE_SECONDS = 24 * 60 * 60
_HEX = re.compile(r'[0-9a-f]{64}')


class StorageUnavailable(OSError):
    """Activity storage is unavailable; error details are not public."""


def _hex(value):
    if not isinstance(value, str) or _HEX.fullmatch(value) is None:
        raise ValueError('Expected a 64-character lowercase hex identity or token')
    return value


def _identity_text(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError('Invalid agent identity')
    try:
        if len(value.encode('utf-8')) > 4096:
            raise ValueError('Invalid agent identity')
    except UnicodeError:
        raise ValueError('Invalid agent identity') from None
    return value


def _identity(agent):
    if not isinstance(agent, dict):
        raise ValueError('Expected an authorized agent')
    thread = _hex(agent.get('id'))
    parts = [thread, _identity_text(agent.get('session'))]
    for field in ('server', 'pane', 'terminal', 'cli'):
        parts.append(_identity_text(agent[field]) if field in agent else None)
    binding = hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()
    return thread, binding


def _token(binding, fingerprint):
    return hashlib.sha256((binding + ':' + fingerprint).encode('ascii')).hexdigest()


class Store:
    def __init__(self, journal, clock=time.time):
        self.journal = journal
        if not callable(clock):
            raise ValueError('Expected a clock')
        self.clock = clock
        self._now()
        self._next_purge = 0
        with self._transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS thread_activity ('
                       'thread TEXT PRIMARY KEY, binding TEXT NOT NULL, '
                       'first_seen REAL NOT NULL, last_observed REAL NOT NULL, '
                       'last_visited_at REAL, response_token TEXT, '
                       'unread_response INTEGER NOT NULL CHECK (unread_response IN (0,1)))')
            if 'response_at' not in {row[1] for row in db.execute('PRAGMA table_info(thread_activity)')}:
                db.execute('ALTER TABLE thread_activity ADD COLUMN response_at REAL')
            db.execute('CREATE INDEX IF NOT EXISTS thread_activity_observed ON thread_activity(last_observed)')

    def _now(self):
        value = self.clock()
        if type(value) not in (int, float):
            raise ValueError('Expected finite nonnegative Unix seconds')
        try:
            value = float(value)
        except OverflowError:
            raise ValueError('Expected finite nonnegative Unix seconds') from None
        if not math.isfinite(value) or value < 0:
            raise ValueError('Expected finite nonnegative Unix seconds')
        return value

    @contextlib.contextmanager
    def _transaction(self):
        try:
            # The shared journal lock serializes one journal; SQLite also
            # serializes independent journal/Store instances against this DB.
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        except (OSError, sqlite3.Error):
            raise StorageUnavailable('Activity storage is unavailable') from None

    @staticmethod
    def _load(db, thread):
        row = db.execute('SELECT * FROM thread_activity WHERE thread=?', (thread,)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _save(db, row):
        db.execute('INSERT INTO thread_activity '
                   '(thread,binding,first_seen,last_observed,last_visited_at,response_token,unread_response,response_at) '
                   'VALUES (:thread,:binding,:first_seen,:last_observed,:last_visited_at,:response_token,:unread_response,:response_at) '
                   'ON CONFLICT(thread) DO UPDATE SET binding=excluded.binding,first_seen=excluded.first_seen,'
                   'last_observed=excluded.last_observed,last_visited_at=excluded.last_visited_at,'
                   'response_token=excluded.response_token,unread_response=excluded.unread_response,response_at=excluded.response_at', row)

    @staticmethod
    def _fields(row, now):
        visited, response = row['last_visited_at'], row['response_at']
        active = row['first_seen'] if visited is None else visited
        if response is not None:
            # A finished reply restarts the timer wherever its prompt came from.
            active = max(active, response)
        quiet = now - active >= QUIET_SECONDS
        return dict(unread_response=bool(row['unread_response']), last_visited_at=visited,
                    quiet=quiet,
                    recently_completed=not quiet and response is not None and active - response < QUIET_SECONDS,
                    unread_response_recent=bool(row['unread_response'] and row['response_at'] is not None
                        and 0 <= now - row['response_at'] < RECENT_RESPONSE_SECONDS),
                    response_token=row['response_token'])

    @staticmethod
    def token_for(agent, response_fingerprint):
        """Bind exactly one rendered response snapshot, without changing state."""
        _, binding = _identity(agent)
        if response_fingerprint is None:
            return None
        return _token(binding, _hex(response_fingerprint))

    def observe(self, agents, responses, response_times=None):
        response_times = {} if response_times is None else response_times
        if not isinstance(agents, (list, tuple)) or not isinstance(responses, dict) or not isinstance(response_times, dict):
            raise ValueError('Expected agents and response evidence')
        copies, identities, seen = [], [], set()
        for agent in agents:
            identity = _identity(agent)
            if identity[0] in seen:
                raise ValueError('Duplicate agent identity')
            seen.add(identity[0])
            copies.append(dict(agent))
            identities.append(identity)
        for thread, fingerprint in responses.items():
            _hex(thread)
            if fingerprint is not None:
                _hex(fingerprint)
        for thread, timestamp in response_times.items():
            _hex(thread)
            if timestamp is not None and (type(timestamp) not in (int, float)
                    or not math.isfinite(timestamp) or timestamp < 0):
                raise ValueError('Expected finite nonnegative response Unix seconds')
        with self._transaction() as db:
            now = self._now()
            for agent, (thread, binding) in zip(copies, identities):
                old = self._load(db, thread)
                if old is None or old['binding'] != binding:
                    row = dict(thread=thread, binding=binding, first_seen=now, last_observed=now,
                               last_visited_at=None, response_token=None, unread_response=0, response_at=None)
                else:
                    row = dict(old)
                fingerprint = responses.get(thread)
                if fingerprint is not None:
                    token = _token(binding, fingerprint)
                    stamp = response_times.get(thread)
                    stamp = stamp if stamp is not None and stamp <= now else None
                    if token != row['response_token']:
                        row.update(response_token=token, unread_response=1, response_at=stamp)
                    elif row['response_at'] is None and stamp is not None:
                        # Backfill age after upgrading without changing read state.
                        row['response_at'] = stamp
                if now - row['last_observed'] >= _HEARTBEAT_SECONDS:
                    row['last_observed'] = now
                if row != old:
                    self._save(db, row)
                agent.update(self._fields(row, now))
            purge = now >= self._next_purge
            if purge:
                # Refresh observed rows first, so a long polling gap does not
                # discard a returning live thread's unread/visit state.
                db.execute('DELETE FROM thread_activity WHERE last_observed < ?', (now - _RETENTION_SECONDS,))
        if purge:
            self._next_purge = now + _PURGE_SECONDS
        return copies

    def visit(self, agent, response_token=None, *, visited=False):
        thread, binding = _identity(agent)
        if response_token is not None:
            _hex(response_token)
        if type(visited) is not bool:
            raise ValueError('Expected a deliberate visit flag')
        with self._transaction() as db:
            now = self._now()
            old = self._load(db, thread)
            if old is None or old['binding'] != binding:
                raise ValueError('Unknown or changed agent session; observe it first')
            row = dict(old)
            if visited:
                prior = row['last_visited_at']
                row['last_visited_at'] = max(now, prior) if prior is not None else now
            if response_token is not None and response_token == row['response_token']:
                row['unread_response'] = 0
            if (visited or response_token is not None) and now - row['last_observed'] >= _HEARTBEAT_SECONDS:
                row['last_observed'] = now
            if row != old:
                self._save(db, row)
            return self._fields(row, now)
