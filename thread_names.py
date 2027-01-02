"""Shared display-only title preferences for already authorized live agents.

Callers supply the current bound id/session/server/pane/terminal/cli and the
native automatic title. This store neither discovers nor renames native sessions.
Numbers, directories, native titles, and status never identify a preference.

Missing preferences have deterministic binding-specific revisions without a row
write. Only explicit saves create rows. Observing a changed binding invalidates
an existing pin permanently; unchanged observations never write preferences.
save() returns only public title fields, not the supplied agent's private fields.
"""
import contextlib
import hashlib
import json
import re
import secrets
import sqlite3


MAX_AGENTS = 1024
MAX_BODY = 1024
MAX_TITLE_BYTES = 120
_ID = re.compile(r'[0-9a-f]{64}')
_REVISION = re.compile(r'[0-9a-f]{32}')


class StorageUnavailable(OSError):
    """Private title storage is unavailable; its details are not public."""


class TitleConflict(RuntimeError):
    """A stale revision or changed binding requires a fresh authorized listing."""


def _hex(value, pattern):
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError('Invalid thread identity or title revision')
    return value


def _preference(mode, title):
    if type(mode) is not str or mode not in ('auto', 'pinned'):
        raise ValueError('Expected auto or pinned title mode')
    if mode == 'auto':
        if title is not None:
            raise ValueError('Automatic title mode requires a null title')
        return
    if (type(title) is not str or not title or len(title) > MAX_TITLE_BYTES
            or title != title.strip() or not title.isprintable()):
        raise ValueError('Invalid pinned title')
    try:
        size = len(title.encode('utf-8'))
    except UnicodeError:
        raise ValueError('Invalid pinned title') from None
    if size > MAX_TITLE_BYTES:
        raise ValueError('Pinned title exceeds 120 UTF-8 bytes')


def parse_payload(raw):
    """Parse an exact, duplicate-free UTF-8 title CAS request without I/O."""
    if type(raw) not in (str, bytes) or len(raw) > MAX_BODY:
        raise ValueError('Invalid or oversized thread title body')
    try:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        elif len(raw.encode('utf-8')) > MAX_BODY:
            raise ValueError('Thread title body exceeds 1024 UTF-8 bytes')
    except UnicodeError:
        raise ValueError('Invalid UTF-8 thread title body') from None

    def unique_keys(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate thread title field')
            value[key] = item
        return value

    def invalid_constant(_value):
        raise ValueError('Invalid JSON constant')

    try:
        payload = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        raise ValueError('Invalid thread title JSON') from None
    if type(payload) is not dict or set(payload) != {'thread', 'mode', 'title', 'revision'}:
        raise ValueError('Exact thread, mode, title and revision fields required')
    _hex(payload['thread'], _ID)
    _hex(payload['revision'], _REVISION)
    _preference(payload['mode'], payload['title'])
    return payload


def _identity(agent):
    if not isinstance(agent, dict):
        raise ValueError('Expected an authorized current agent')
    thread = _hex(agent.get('id'), _ID)
    parts = [thread]
    for field in ('session', 'server', 'pane', 'terminal', 'cli'):
        value = agent.get(field)
        if (type(value) is not str or not value.strip() or not value.isprintable()
                or len(value) > 4096):
            raise ValueError('Invalid agent identity')
        try:
            if len(value.encode('utf-8')) > 4096:
                raise ValueError('Invalid agent identity')
        except UnicodeError:
            raise ValueError('Invalid agent identity') from None
        parts.append(value)
    binding = hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()
    return thread, binding


class AutoTitles:
    """Observe title values only during serialized, authorized thread listings."""
    def __init__(self):
        self.previous = {}
        self.panes = {}  # Last binding per pane, kept after its session leaves.

    def observe(self, agents, complete):
        # Discovery has no per-source clocks. Simultaneous changes use native,
        # not a guess based on activity or polling times. First sight uses an
        # existing display label, which usually predates a server restart. Tools
        # that never clear their label can therefore leave it outdated here
        # until the native title or the label changes.
        seen = {}
        for agent in agents:
            thread, binding = _identity(agent)
            if thread in seen:
                raise ValueError('Duplicate agent identity')
            native = agent.pop('_native_title', None)
            display = agent.pop('_herdr_title', None)
            prior = self.previous.get(thread)
            # A replacement session in a known pane may see its predecessor's
            # label, so only an unknown pane or the same binding is trusted.
            pane = agent['server'], agent['pane']
            use_display = bool(display and not prior and self.panes.get(pane, binding) == binding)
            self.panes.pop(pane, None)
            self.panes[pane] = binding
            if prior and prior[0] == binding:
                _, old_native, old_display, was_display = prior
                # A missing terminal title or a saved-name fallback is not a
                # native rename. Remember the last actual terminal value.
                use_display = bool(display and (display != old_display or was_display)
                                   and not (native and native != old_native))
                native = native or old_native
            if display and (use_display or not native):
                agent['title'] = display
            seen[thread] = (binding, native, display, use_display)
        # A temporarily unreachable server must not reset other bindings.
        if not complete:
            for thread, prior in self.previous.items():
                if len(seen) >= MAX_AGENTS:
                    break
                seen.setdefault(thread, prior)
        self.previous = seen
        while len(self.panes) > MAX_AGENTS:
            self.panes.pop(next(iter(self.panes)))


def _default(thread, binding):
    revision = hashlib.sha256(('harken-title-default-v1:' + binding).encode('ascii')).hexdigest()[:32]
    return dict(thread=thread, binding=binding, mode='auto', title=None, revision=revision)


def _fields(row, agent):
    return dict(title_mode=row['mode'], pinned_title=row['title'], title_revision=row['revision'],
                title=row['title'] if row['mode'] == 'pinned' else agent.get('title', ''))


class Store:
    def __init__(self, journal):
        self.journal = journal
        with self._transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS title_preferences ('
                       'thread TEXT PRIMARY KEY, binding TEXT NOT NULL, '
                       "mode TEXT NOT NULL CHECK (mode IN ('auto','pinned')), "
                       'title TEXT, revision TEXT NOT NULL, '
                       "CHECK ((mode='auto' AND title IS NULL) OR (mode='pinned' AND title IS NOT NULL)))")

    @contextlib.contextmanager
    def _transaction(self):
        try:
            # Match SubmissionJournal's private connection and shared lock.
            # IMMEDIATE also serializes CAS/invalidation across journal instances.
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        except (OSError, sqlite3.Error):
            raise StorageUnavailable('Thread title storage is unavailable') from None

    @staticmethod
    def _load(db, thread):
        saved = db.execute('SELECT * FROM title_preferences WHERE thread=?', (thread,)).fetchone()
        if saved is None:
            return None
        row = dict(saved)
        try:
            _hex(row['thread'], _ID)
            _hex(row['binding'], _ID)
            _hex(row['revision'], _REVISION)
            _preference(row['mode'], row['title'])
        except (ValueError, KeyError):
            raise StorageUnavailable('Thread title storage is unavailable') from None
        return row

    @staticmethod
    def _save(db, row):
        db.execute('INSERT INTO title_preferences (thread,binding,mode,title,revision) '
                   'VALUES (:thread,:binding,:mode,:title,:revision) '
                   'ON CONFLICT(thread) DO UPDATE SET binding=excluded.binding,mode=excluded.mode,'
                   'title=excluded.title,revision=excluded.revision', row)

    def decorate(self, agents):
        """Return shallow copies; never create rows merely by listing threads.

        A changed full identity invalidates an existing preference, including an
        acknowledged /clear that keeps its visible id but changes its session.
        The invalidation is saved so an old pin cannot reappear on identity reuse.
        """
        if not isinstance(agents, (list, tuple)) or len(agents) > MAX_AGENTS:
            raise ValueError('Expected at most 1024 authorized agents')
        copies, identities, seen = [], [], set()
        for agent in agents:
            copy = dict(agent) if isinstance(agent, dict) else agent
            identity = _identity(copy)
            if identity[0] in seen:
                raise ValueError('Duplicate agent identity')
            seen.add(identity[0])
            copies.append(copy)
            identities.append(identity)
        if not copies:
            return []
        with self._transaction() as db:
            for agent, (thread, binding) in zip(copies, identities):
                row = self._load(db, thread)
                if row is None:
                    row = _default(thread, binding)
                elif row['binding'] != binding:
                    # A previously seen binding can return after /clear/resume.
                    # Do not reuse its deterministic never-saved revision (ABA).
                    row = dict(_default(thread, binding), revision=secrets.token_hex(16))
                    self._save(db, row)
                agent.update(_fields(row, agent))
        return copies

    def save(self, agent, mode, title, revision):
        """CAS the currently authorized binding; return only public title fields.

        Automatic titles must come from a fresh caller-supplied native title,
        not from an earlier decorated row whose title may be a pinned override.
        A changed stored binding must first be observed through decorate().
        """
        agent = dict(agent) if isinstance(agent, dict) else agent
        thread, binding = _identity(agent)
        _preference(mode, title)
        _hex(revision, _REVISION)
        with self._transaction() as db:
            old = self._load(db, thread)
            row = _default(thread, binding) if old is None else old
            if row['binding'] != binding or row['revision'] != revision:
                raise TitleConflict('Thread title changed; reload current threads before saving')
            if row['mode'] != mode or row['title'] != title:
                row = dict(row, mode=mode, title=title, revision=secrets.token_hex(16))
                self._save(db, row)
            result = _fields(row, agent)
        return result
