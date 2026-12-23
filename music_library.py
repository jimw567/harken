"""Private, same-account music storage; HTTP callers must authenticate first.

Store(journal) uses only journal.path.parent, journal.lock and journal.connect().
list() and update() return a library snapshot. upload() returns
{'track': {id, name, mime, size}, 'library': snapshot}; a new track is appended
and selected if the playlist was empty, without changing enabled or volume.
Snapshots include saved_playlists: up to 20 named {id, name, tracks} entries.
Names are literal labels, nonblank and at most 120 UTF-8 bytes, without control
characters. Names must be unique case-insensitively after trimming whitespace.
update() accepts the original settings fields, optionally plus saved_playlists;
omitting it preserves saved playlists. Replacing it is atomic with settings.
Every mutation increments revision, except an identical upload retry.
open_track() returns (fd, track); the caller owns and must close the descriptor.

Uploads consume exactly length bytes, never probing beyond an HTTP body boundary.
Signatures are a basic non-HTML media check, not a full decoder or safety scan.
No media parser is run. Failed/crashed publications can leave quota-counted
orphans; nothing deletes recorded songs or reclaims orphan files automatically.
"""
import contextlib
import hashlib
import io
import json
import math
import os
import sqlite3
import stat
import time
import unicodedata
import uuid


UPLOAD_SECONDS = 180
MAX_FILE = 256 * 1024 * 1024
MAX_TOTAL = 1024 * 1024 * 1024
MAX_TRACKS = 50
MAX_PLAYLISTS = 20
_CHUNK = 1024 * 1024
_PREFIX = 64
_SETTINGS = {'revision', 'playlist', 'selected', 'volume', 'enabled'}
_MIMES = {
    'audio/mpeg': 'audio/mpeg', 'audio/mp3': 'audio/mpeg',
    'audio/x-mp3': 'audio/mpeg', 'audio/x-mpeg': 'audio/mpeg',
    'audio/mp4': 'audio/mp4', 'audio/m4a': 'audio/mp4',
    'audio/x-m4a': 'audio/mp4', 'audio/x-mp4': 'audio/mp4',
    'audio/aac': 'audio/aac', 'audio/x-aac': 'audio/aac',
    'audio/wav': 'audio/wav', 'audio/wave': 'audio/wav',
    'audio/x-wav': 'audio/wav', 'audio/vnd.wave': 'audio/wav',
    'audio/ogg': 'audio/ogg', 'audio/x-ogg': 'audio/ogg',
    'application/ogg': 'audio/ogg',
    'audio/flac': 'audio/flac', 'audio/x-flac': 'audio/flac',
}


class ValidationError(ValueError):
    """Invalid client input or an exhausted library limit."""


class Conflict(ValueError):
    """Stale preferences revision or a reused upload identity."""


class UploadTimeout(TimeoutError):
    """The entire upload body exceeded its monotonic deadline."""


class StorageUnavailable(OSError):
    """Storage is missing, unsafe or unavailable; details are not public."""


def _identity(value):
    if not isinstance(value, str):
        raise ValidationError('Invalid track identity')
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise ValidationError('Invalid track identity') from None
    return value


def _name(value):
    if not isinstance(value, str) or not value.strip() or value in ('.', '..'):
        raise ValidationError('Invalid display name')
    if '/' in value or '\\' in value or any(unicodedata.category(c).startswith('C') for c in value):
        raise ValidationError('Invalid display name')
    if len(value.encode('utf-8')) > 512:
        raise ValidationError('Display name is too long')
    return value


def _mime(value):
    if not isinstance(value, str) or value.strip().lower() not in _MIMES:
        raise ValidationError('Unsupported audio type')
    return _MIMES[value.strip().lower()]


def _playlist_tracks(value, known):
    if not isinstance(value, list) or len(value) > MAX_TRACKS:
        raise ValidationError('Invalid playlist')
    ids = [_identity(item) for item in value]
    if len(set(ids)) != len(ids) or not set(ids).issubset(known):
        raise ValidationError('Playlist must contain unique known tracks')
    return ids


def _saved_playlists(value, known):
    if not isinstance(value, list) or len(value) > MAX_PLAYLISTS:
        raise ValidationError('Invalid saved playlists')
    playlists, ids, names = [], set(), set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {'id', 'name', 'tracks'}:
            raise ValidationError('Invalid saved playlist fields')
        uid = _identity(item['id'])
        name = item['name']
        if (not isinstance(name, str) or not name.strip()
                or any(unicodedata.category(c).startswith('C') for c in name)):
            raise ValidationError('Invalid saved playlist name')
        if len(name.encode('utf-8')) > 120:
            raise ValidationError('Saved playlist name is too long')
        key = name.strip().casefold()
        if uid in ids or key in names:
            raise ValidationError('Saved playlists must have unique identities and names')
        playlists.append(dict(id=uid, name=name, tracks=_playlist_tracks(item['tracks'], known)))
        ids.add(uid)
        names.add(key)
    return playlists


def _preferences(payload, known):
    if not isinstance(payload, dict) or not _SETTINGS <= set(payload) <= _SETTINGS | {'saved_playlists'}:
        raise ValidationError('Invalid preference fields')
    if type(payload['revision']) is not int or not 0 <= payload['revision'] < 2 ** 63 - 1:
        raise ValidationError('Invalid revision')
    ids = _playlist_tracks(payload['playlist'], known)
    selected = payload['selected']
    if selected is not None:
        _identity(selected)
    if (ids and selected not in ids) or (not ids and selected is not None):
        raise ValidationError('Selection must belong to a nonempty playlist')
    volume = payload['volume']
    if type(volume) not in (int, float) or not 0 <= volume <= 1 or not math.isfinite(volume):
        raise ValidationError('Invalid volume')
    if type(payload['enabled']) is not bool:
        raise ValidationError('Invalid enabled setting')
    preferences = dict(revision=payload['revision'], playlist=ids, selected=selected,
                       volume=float(volume), enabled=payload['enabled'])
    if 'saved_playlists' in payload:
        preferences['saved_playlists'] = _saved_playlists(payload['saved_playlists'], known)
    return preferences


def _media(mime, data, length):
    if mime == 'audio/mpeg':
        return ((len(data) >= 10 and data[:3] == b'ID3') or
                (len(data) >= 4 and data[0] == 255 and data[1] & 224 == 224
                 and data[1] & 24 != 8 and data[1] & 6 != 0
                 and data[2] & 240 != 240 and data[2] & 12 != 12))
    if mime == 'audio/mp4':
        return len(data) >= 16 and data[4:8] == b'ftyp' and 16 <= int.from_bytes(data[:4], 'big') <= length
    if mime == 'audio/aac':
        return len(data) >= 7 and data[0] == 255 and data[1] & 246 == 240 and (data[2] >> 2) & 15 <= 12
    if mime == 'audio/wav':
        return len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WAVE'
    if mime == 'audio/ogg':
        return len(data) >= 27 and data[:5] == b'OggS\0'
    return mime == 'audio/flac' and data[:4] == b'fLaC'


def _consume(stream, length, fd=None, *, deadline, set_timeout=None):
    """Hash a bounded body without letting incremental reads renew its deadline."""
    digest, prefix, remaining = hashlib.sha256(), b'', length
    # BufferedReader.read(n) can hide arbitrarily many trickling socket receives.
    # read1 performs at most one underlying read, so the deadline is rechecked.
    read = stream.read1 if isinstance(stream, io.BufferedReader) else stream.read
    while remaining:
        budget = deadline - time.monotonic()
        if budget <= 0:
            raise UploadTimeout('Music upload deadline exceeded')
        if set_timeout is not None:
            set_timeout(min(120, budget))
        amount = min(_CHUNK, remaining)
        try:
            chunk = read(amount)
        except TimeoutError:
            raise UploadTimeout('Music upload deadline exceeded') from None
        except ValueError:
            raise ValidationError('Invalid audio stream') from None
        if time.monotonic() >= deadline:
            raise UploadTimeout('Music upload deadline exceeded')
        if not isinstance(chunk, bytes) or not 0 < len(chunk) <= amount:
            raise ValidationError('Invalid or truncated audio body')
        remaining -= len(chunk)
        digest.update(chunk)
        prefix += chunk[:max(0, _PREFIX - len(prefix))]
        if fd is not None:
            view = memoryview(chunk)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise StorageUnavailable('Music storage is unavailable')
                view = view[written:]
    return digest.hexdigest(), prefix


class Store:
    def __init__(self, journal):
        self.journal = journal
        # The journal already validated its parent. Never resolve client paths.
        self.root = journal.path.parent / 'music'
        with self._transaction(write=True) as db:
            try:
                self.root.mkdir(mode=0o700)
            except FileExistsError:
                pass
            with self._directory() as directory:
                db.execute('CREATE TABLE IF NOT EXISTS music_tracks (id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS music_settings (singleton INTEGER PRIMARY KEY CHECK (singleton=1), revision INTEGER NOT NULL, playlist TEXT NOT NULL, selected TEXT, volume REAL NOT NULL, enabled INTEGER NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS music_playlists (id TEXT PRIMARY KEY, name TEXT NOT NULL, tracks TEXT NOT NULL)')
                db.execute("INSERT OR IGNORE INTO music_settings VALUES (1,0,'[]',NULL,0.5,0)")
                self._usage(directory)
                self._snapshot(db, directory)

    @contextlib.contextmanager
    def _transaction(self, write=False):
        try:
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        except (OSError, sqlite3.Error):
            # Do not expose OS/database exceptions containing filenames or paths.
            raise StorageUnavailable('Music storage is unavailable') from None

    @contextlib.contextmanager
    def _directory(self):
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise StorageUnavailable('Music storage is unavailable')
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _file(directory, filename, size=None):
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or (size is not None and (not 0 < size <= MAX_FILE or info.st_size != size))):
                raise StorageUnavailable('Music storage is unavailable')
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _usage(self, directory):
        count = total = 0
        for filename in os.listdir(directory):
            fd = self._file(directory, filename)
            try:
                total += os.fstat(fd).st_size
                count += 1
            finally:
                os.close(fd)
        return count, total

    @staticmethod
    def _track(row):
        try:
            track = dict(id=_identity(row['id']), name=_name(row['name']), mime=_mime(row['mime']), size=row['size'])
            digest = row['digest']
            if (type(track['size']) is not int or not 0 < track['size'] <= MAX_FILE
                    or track['mime'] != row['mime'] or not isinstance(digest, str)
                    or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)):
                raise ValidationError('Invalid stored track')
            return track
        except (ValueError, TypeError, KeyError):
            raise StorageUnavailable('Music storage is unavailable') from None

    def _snapshot(self, db, directory):
        tracks = [self._track(row) for row in db.execute('SELECT * FROM music_tracks ORDER BY rowid')]
        if len(tracks) > MAX_TRACKS:
            raise StorageUnavailable('Music storage is unavailable')
        for track in tracks:
            os.close(self._file(directory, track['id'] + '.audio', track['size']))
        row = db.execute('SELECT * FROM music_settings WHERE singleton=1').fetchone()
        try:
            if row is None or type(row['enabled']) is not int or row['enabled'] not in (0, 1):
                raise ValidationError('Invalid stored preferences')
            saved = [dict(id=item['id'], name=item['name'], tracks=json.loads(item['tracks']))
                     for item in db.execute('SELECT * FROM music_playlists ORDER BY rowid LIMIT ?',
                                            (MAX_PLAYLISTS + 1,))]
            preferences = _preferences(dict(revision=row['revision'], playlist=json.loads(row['playlist']),
                                            selected=row['selected'], volume=row['volume'], enabled=bool(row['enabled']),
                                            saved_playlists=saved),
                                       {track['id'] for track in tracks})
        except (ValueError, TypeError, KeyError, RecursionError):
            raise StorageUnavailable('Music storage is unavailable') from None
        return dict(preferences, tracks=tracks)

    @staticmethod
    def _save(db, preferences):
        db.execute('UPDATE music_settings SET revision=?,playlist=?,selected=?,volume=?,enabled=? WHERE singleton=1',
                   (preferences['revision'] + 1, json.dumps(preferences['playlist']), preferences['selected'],
                    preferences['volume'], int(preferences['enabled'])))
        if 'saved_playlists' in preferences:
            db.execute('DELETE FROM music_playlists')
            db.executemany('INSERT INTO music_playlists (id,name,tracks) VALUES (?,?,?)',
                           [(item['id'], item['name'], json.dumps(item['tracks']))
                            for item in preferences['saved_playlists']])

    def list(self):
        with self._transaction() as db, self._directory() as directory:
            return self._snapshot(db, directory)

    def update(self, payload):
        with self._transaction(write=True) as db, self._directory() as directory:
            current = self._snapshot(db, directory)
            preferences = _preferences(payload, {track['id'] for track in current['tracks']})
            if preferences['revision'] != current['revision']:
                raise Conflict('Music library revision conflict')
            self._save(db, preferences)
            return self._snapshot(db, directory)

    def upload(self, stream, length, upload_id, name, mime, *, set_timeout=None):
        deadline = time.monotonic() + UPLOAD_SECONDS
        uid, name, mime = _identity(upload_id), _name(name), _mime(mime)
        if type(length) is not int or not 0 < length <= MAX_FILE:
            raise ValidationError('Invalid audio length')
        if not callable(getattr(stream, 'read', None)):
            raise ValidationError('Binary audio stream required')
        try:
            with self._directory() as directory:
                temporary, fd = None, None
                try:
                    # Reserve the declared quota briefly. Sparse size accounts for
                    # in-flight bodies across independent stores/processes too.
                    with self._transaction(write=True) as db:
                        existing = db.execute('SELECT * FROM music_tracks WHERE id=?', (uid,)).fetchone()
                        if existing is None:
                            current = self._snapshot(db, directory)
                            count, used = self._usage(directory)
                            if count >= MAX_TRACKS or len(current['tracks']) >= MAX_TRACKS or used + length > MAX_TOTAL:
                                raise ValidationError('Music library is full; no songs were deleted')
                            temporary = str(uuid.uuid4()) + '.tmp'
                            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                                         0o600, dir_fd=directory)
                            os.fchmod(fd, 0o600)
                            os.ftruncate(fd, length)
                    # Network reads and file writes never hold the shared session
                    # journal lock or a SQLite transaction, including retry bodies.
                    digest, prefix = _consume(stream, length, fd, deadline=deadline, set_timeout=set_timeout)
                    if fd is not None:
                        info = os.fstat(fd)
                        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != length or info.st_nlink != 1):
                            raise StorageUnavailable('Music storage is unavailable')
                        os.fsync(fd)
                        os.close(fd)
                        fd = None
                    with self._transaction(write=True) as db:
                        # Settings, quotas and upload identity may have changed
                        # while the body arrived; publish against current state.
                        existing = db.execute('SELECT * FROM music_tracks WHERE id=?', (uid,)).fetchone()
                        if existing is not None:
                            track = self._track(existing)
                            if track != dict(id=uid, name=name, mime=mime, size=length) or digest != existing['digest']:
                                raise Conflict('Music upload identity conflict')
                            if not _media(mime, prefix, length):
                                raise ValidationError('Invalid audio signature')
                            return dict(track=track, library=self._snapshot(db, directory))
                        if not _media(mime, prefix, length):
                            raise ValidationError('Invalid audio signature')
                        if temporary is None:
                            raise Conflict('Music upload identity conflict')
                        current = self._snapshot(db, directory)
                        count, used = self._usage(directory)
                        if count > MAX_TRACKS or len(current['tracks']) >= MAX_TRACKS or used > MAX_TOTAL:
                            raise ValidationError('Music library is full; no songs were deleted')
                        try:
                            # Portable no-replace move; never overwrite an orphan.
                            os.link(temporary, uid + '.audio', src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                        except FileExistsError:
                            raise Conflict('Music upload identity conflict') from None
                        os.unlink(temporary, dir_fd=directory)
                        temporary = None
                        os.fsync(directory)
                        db.execute('INSERT INTO music_tracks VALUES (?,?,?,?,?)', (uid, name, mime, length, digest))
                        current['playlist'].append(uid)
                        if current['selected'] is None:
                            current['selected'] = uid
                        self._save(db, {key: current[key] for key in _SETTINGS})
                        return dict(track=dict(id=uid, name=name, mime=mime, size=length), library=self._snapshot(db, directory))
                finally:
                    if fd is not None:
                        os.close(fd)
                    if temporary is not None:
                        # Only this request's temporary reservation is disposable.
                        # Serialize removal with other stores' quota scans.
                        with self._transaction(write=True):
                            try:
                                os.unlink(temporary, dir_fd=directory)
                            except FileNotFoundError:
                                pass
        except UploadTimeout:
            raise
        except (OSError, sqlite3.Error):
            raise StorageUnavailable('Music storage is unavailable') from None

    def open_track(self, track_id):
        uid = _identity(track_id)
        fd = None
        try:
            with self._transaction() as db, self._directory() as directory:
                row = db.execute('SELECT * FROM music_tracks WHERE id=?', (uid,)).fetchone()
                if row is None:
                    raise ValidationError('Unknown music track')
                track = self._track(row)
                fd = self._file(directory, uid + '.audio', track['size'])
            return fd, track
        except BaseException:
            if fd is not None:
                os.close(fd)
            raise
