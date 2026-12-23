"""Synthetic audio prefixes only; no songs, HTTP, services or media parsers.

Authentication belongs to the HTTP parent, not to this same-account store.
The fixture implements the journal's existing SQLite and lock contract.
"""
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import importlib.util

_spec = importlib.util.spec_from_file_location('test_music_store', Path(__file__).resolve().parents[1] / 'music_library.py')
music = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(music)


MP3 = b'ID3\x04\x00\x00\x00\x00\x00\x00synthetic fixture'


class Journal:
    def __init__(self, root):
        self.path = root / 'journal.sqlite3'
        self.lock = threading.RLock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        return db


class ShortReads(io.BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.requests = []

    def read(self, size):
        if not 0 < size <= 1024 * 1024:
            raise AssertionError('Unbounded read')
        self.requests.append(size)
        return super().read(min(size, 3))


class MusicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root)
        self.store = music.Store(self.journal)

    def upload(self, data=MP3, uid=None, name='Fixture.mp3', mime='audio/mpeg', **kwargs):
        return self.store.upload(io.BytesIO(data), len(data), uid or str(uuid.uuid4()), name, mime, **kwargs)

    def preferences(self, **changes):
        payload = self.store.list()
        payload.pop('tracks')
        payload.update(changes)
        return payload

    @staticmethod
    def saved_playlist(name='Saved', tracks=(), uid=None):
        return dict(id=uid or str(uuid.uuid4()), name=name, tracks=list(tracks))

    def assert_clean(self):
        self.assertEqual(self.store.list()['tracks'], [])
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_upload_deadline_cleans_reservation_and_preserves_existing_retry(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                uid = str(uuid.uuid4())
                if retry:
                    self.upload(uid=uid)
                before = self.store.list()
                clock = [0.0]
                class Trickle(io.BytesIO):
                    def read(inner, size):
                        clock[0] += 1
                        return super().read(1)
                timeouts = []
                with patch.object(music, 'UPLOAD_SECONDS', 2), patch.object(music.time, 'monotonic', side_effect=lambda: clock[0]):
                    with self.assertRaises(music.UploadTimeout):
                        self.store.upload(Trickle(MP3), len(MP3), uid, 'Fixture.mp3', 'audio/mpeg', set_timeout=timeouts.append)
                self.assertEqual(timeouts, [2, 1])
                self.assertEqual(self.store.list(), before)
                self.assertFalse(list(self.store.root.glob('*.tmp')))

    def test_buffered_socket_read_checks_deadline_between_trickles(self):
        clock = [0.0]
        class Raw(io.RawIOBase):
            def readable(inner):
                return True
            def readinto(inner, buffer):
                clock[0] += 1
                buffer[0] = 65
                return 1
        with io.BufferedReader(Raw()) as stream, patch.object(music, 'UPLOAD_SECONDS', 2), patch.object(music.time, 'monotonic', side_effect=lambda: clock[0]):
            with self.assertRaises(music.UploadTimeout):
                self.store.upload(stream, len(MP3), str(uuid.uuid4()), 'Fixture.mp3', 'audio/mpeg')
        self.assertEqual(clock[0], 2, 'read(n) must not hide an entire slowly arriving body')
        self.assert_clean()

    def test_socket_timeout_is_not_misreported_as_storage_failure(self):
        class TimedOut:
            def read(inner, size):
                raise TimeoutError('socket timeout')
        with self.assertRaises(music.UploadTimeout):
            self.store.upload(TimedOut(), len(MP3), str(uuid.uuid4()), 'Fixture.mp3', 'audio/mpeg')
        self.assert_clean()

    def test_defaults_and_public_contract(self):
        self.assertEqual(self.store.list(), dict(revision=0, tracks=[], playlist=[], selected=None, volume=0.5,
                                                 enabled=False, saved_playlists=[]))
        uid = str(uuid.uuid4())
        result = self.upload(uid=uid)
        self.assertEqual(set(result), {'track', 'library'})
        self.assertEqual(result['track'], dict(id=uid, name='Fixture.mp3', mime='audio/mpeg', size=len(MP3)))
        self.assertEqual(result['library'], self.store.list())
        self.assertEqual(result['library']['playlist'], [uid])
        self.assertEqual(result['library']['selected'], uid)
        self.assertEqual(result['library']['revision'], 1)
        self.assertFalse(result['library']['enabled'])
        self.assertEqual([p.name for p in self.store.root.iterdir()], [uid + '.audio'])
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.store.root / (uid + '.audio')).stat().st_mode), 0o600)
        fd, metadata = self.store.open_track(uid)
        try:
            self.assertEqual(metadata, result['track'])
            self.assertEqual(os.read(fd, len(MP3) + 1), MP3)
        finally:
            os.close(fd)

    def test_restart_preferences_playlist_subset_no_delete_or_reset(self):
        first = self.upload()['track']['id']
        second = self.upload()['track']['id']
        third = self.upload()['track']['id']
        self.store.update(self.preferences(playlist=[third, first], selected=first, volume=0.125, enabled=True))
        before = self.store.list()
        self.store = music.Store(Journal(self.root))
        self.assertEqual(self.store.list(), before)
        self.assertEqual(len(self.store.list()['tracks']), 3)
        self.assertNotIn(second, self.store.list()['playlist'])
        cleared = self.store.update(self.preferences(playlist=[], selected=None))
        self.assertEqual(cleared['playlist'], [])
        self.assertTrue(cleared['enabled'])
        self.assertEqual(len(list(self.store.root.iterdir())), 3)
        new = self.upload()
        self.assertEqual(new['library']['playlist'], [new['track']['id']])
        self.assertTrue(new['library']['enabled'])
        self.assertEqual(new['library']['volume'], 0.125)
        self.assertEqual(music.Store(Journal(self.root)).list(), self.store.list())

    def test_saved_playlists_create_rename_reorder_empty_and_restart(self):
        first = self.upload()['track']['id']
        second = self.upload()['track']['id']
        third = self.upload()['track']['id']
        original = self.store.list()
        morning = self.saved_playlist('Morning', [second, first])
        evening = self.saved_playlist('Evening', [third, first])
        empty = self.saved_playlist('Later')
        saved = [morning, evening, empty]
        result = self.store.update(self.preferences(saved_playlists=saved))
        self.assertEqual(result['saved_playlists'], saved)
        self.assertEqual(result['revision'], original['revision'] + 1)
        for field in ['tracks', 'playlist', 'selected', 'volume', 'enabled']:
            self.assertEqual(result[field], original[field])

        morning = dict(morning, name='Renamed', tracks=[third, first])
        evening = dict(evening, tracks=[])
        replacement = [empty, evening, morning]
        result = self.store.update(self.preferences(saved_playlists=replacement, volume=0.25, enabled=True))
        self.assertEqual(result['saved_playlists'], replacement)
        self.assertEqual(result['volume'], 0.25)
        self.assertTrue(result['enabled'])
        self.assertEqual(music.Store(Journal(self.root)).list(), result)

        files = {path.name: path.read_bytes() for path in self.store.root.iterdir()}
        cleared = self.store.update(self.preferences(saved_playlists=[], playlist=[], selected=None))
        self.assertEqual(cleared['saved_playlists'], [])
        self.assertEqual(len(cleared['tracks']), 3)
        self.assertEqual({path.name: path.read_bytes() for path in self.store.root.iterdir()}, files)
        self.assertEqual(music.Store(Journal(self.root)).list(), cleared)

    def test_legacy_settings_update_preserves_saved_playlists(self):
        uid = self.upload()['track']['id']
        saved = [self.saved_playlist('Keep', [uid]), self.saved_playlist('Empty')]
        before = self.store.update(self.preferences(saved_playlists=saved))
        legacy = {key: before[key] for key in ['revision', 'playlist', 'selected', 'volume', 'enabled']}
        result = self.store.update(dict(legacy, playlist=[], selected=None, volume=0.75, enabled=True))
        self.assertEqual(result['saved_playlists'], saved)
        self.assertEqual(result['revision'], before['revision'] + 1)
        self.assertEqual(result['playlist'], [])
        self.assertEqual(result['volume'], 0.75)
        self.assertTrue(result['enabled'])
        self.assertEqual(music.Store(Journal(self.root)).list(), result)
        invalid = [dict(legacy, revision=result['revision'], extra=True),
                   {key: value for key, value in legacy.items() if key != 'selected'}]
        for payload in invalid:
            with self.assertRaises(music.ValidationError):
                self.store.update(payload)
        self.assertEqual(self.store.list(), result)

    def test_existing_database_adds_saved_playlists_without_resetting_settings(self):
        uid = self.upload()['track']['id']
        before = self.store.update(self.preferences(volume=0.125, enabled=True))
        with self.journal.connect() as db:
            db.execute('DROP TABLE music_playlists')
        restarted = music.Store(Journal(self.root))
        self.assertEqual(restarted.list(), before)
        self.assertEqual(restarted.list()['selected'], uid)
        self.assertEqual(restarted.list()['saved_playlists'], [])
        self.assertEqual(music.Store(Journal(self.root)).list(), before)

    def test_saved_playlists_conflicts_preserve_collection_and_settings(self):
        uid = self.upload()['track']['id']
        stale = self.preferences(saved_playlists=[self.saved_playlist('Stale', [uid])], enabled=True)
        saved = [self.saved_playlist('Current', [uid])]
        before = self.store.update(self.preferences(saved_playlists=saved, volume=0.125))
        with self.assertRaises(music.Conflict):
            music.Store(Journal(self.root)).update(stale)
        self.assertEqual(self.store.list(), before)
        stale = self.preferences(saved_playlists=[])
        uploaded = self.upload()['library']
        with self.assertRaises(music.Conflict):
            self.store.update(stale)
        self.assertEqual(self.store.list(), uploaded)
        self.assertEqual(uploaded['saved_playlists'], saved)

    def test_saved_playlists_independent_store_cas(self):
        other = music.Store(Journal(self.root))
        payloads = [self.preferences(saved_playlists=[self.saved_playlist(name)]) for name in ['First', 'Second']]

        def save(pair):
            store, payload = pair
            try:
                return store.update(payload)
            except music.Conflict:
                return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, zip([self.store, other], payloads)))
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]['revision'], 1)
        self.assertEqual(self.store.list(), winners[0])
        self.assertEqual(other.list(), winners[0])

    def test_saved_playlist_names_are_literal_and_utf8_bounded(self):
        names = ['<script>alert("fixture")</script>', "x'); DROP TABLE music_tracks; --",
                 '../folder/playlist\\label', '.', '..', 'x' * 120, '\u00e9' * 60, '  Keep spaces  ']
        saved = [self.saved_playlist(name) for name in names]
        result = self.store.update(self.preferences(saved_playlists=saved))
        self.assertEqual(result['saved_playlists'], saved)
        self.assertEqual(music.Store(Journal(self.root)).list(), result)
        self.assertEqual(self.store.list()['tracks'], [])
        self.assertEqual(list(self.store.root.iterdir()), [])
        for name in ['', '  ', '\t', 'line\nname', 'nul\0name', 'del\x7fname', chr(0x85),
                     chr(0x202e) + 'name', chr(0xd800), 'x' * 121, chr(0xe9) * 61, None, 1, []]:
            with self.subTest(name=repr(name)), self.assertRaises(music.ValidationError):
                self.store.update(self.preferences(saved_playlists=[self.saved_playlist(name)]))
            self.assertEqual(self.store.list(), result)

    def test_saved_playlist_ids_and_casefolded_trimmed_names_must_be_unique(self):
        uid = str(uuid.uuid4())
        before = self.store.list()
        invalid = [
            [self.saved_playlist('One', uid=uid), self.saved_playlist('Two', uid=uid)],
            [self.saved_playlist('Morning'), self.saved_playlist('morning')],
            [self.saved_playlist('Morning'), self.saved_playlist('  MORNING  ')],
            [self.saved_playlist('Stra' + chr(0xdf) + 'e'), self.saved_playlist('STRASSE')],
        ]
        for value in ['../escape', uid.upper(), uid.replace('-', ''), '{' + uid + '}', '', None, 1, []]:
            invalid.append([dict(id=value, name='Name', tracks=[])])
        for saved in invalid:
            with self.subTest(saved=repr(saved)), self.assertRaises(music.ValidationError):
                self.store.update(self.preferences(saved_playlists=saved))
            self.assertEqual(self.store.list(), before)

    def test_saved_playlist_collection_validation_is_atomic(self):
        uid = self.upload()['track']['id']
        valid = self.saved_playlist('Valid', [uid])
        before = self.store.update(self.preferences(saved_playlists=[self.saved_playlist('Existing', [uid])]))
        invalid_items = [None, [], {}, dict(valid, extra=True),
                         {'id': valid['id'], 'name': 'Missing tracks'},
                         dict(valid, tracks=None), dict(valid, tracks=uid),
                         dict(valid, tracks=[uid, uid]), dict(valid, tracks=[str(uuid.uuid4())]),
                         dict(valid, tracks=[uid.upper()]), dict(valid, tracks=[[]]),
                         dict(valid, tracks=[uid] * 51)]
        invalid = [None, {}, '', [valid] * 21]
        invalid.extend([[self.saved_playlist('First'), item] for item in invalid_items])
        for saved in invalid:
            with self.subTest(saved=repr(saved)), self.assertRaises(music.ValidationError):
                self.store.update(self.preferences(saved_playlists=saved, volume=0.125, enabled=True,
                                                   playlist=[], selected=None))
            self.assertEqual(self.store.list(), before)
        self.assertEqual(music.Store(Journal(self.root)).list(), before)

    def test_saved_playlist_quotas_include_empty_entries_and_fifty_tracks(self):
        saved = [self.saved_playlist('Playlist ' + str(index)) for index in range(20)]
        before = self.store.update(self.preferences(saved_playlists=saved))
        self.assertEqual(len(before['saved_playlists']), 20)
        with self.assertRaises(music.ValidationError):
            self.store.update(self.preferences(saved_playlists=saved + [self.saved_playlist('Overflow')]))
        self.assertEqual(self.store.list(), before)
        tracks = [self.upload()['track']['id'] for _ in range(50)]
        saved[0] = dict(saved[0], tracks=tracks)
        result = self.store.update(self.preferences(saved_playlists=saved))
        self.assertEqual(result['saved_playlists'], saved)
        self.assertEqual(len(result['saved_playlists'][0]['tracks']), 50)
        self.assertEqual(music.Store(Journal(self.root)).list(), result)

    def test_saved_playlist_partial_database_failure_rolls_back_entire_batch(self):
        uid = self.upload()['track']['id']
        before = self.store.update(self.preferences(saved_playlists=[self.saved_playlist('Original', [uid])]))
        with self.journal.connect() as db:
            db.execute("CREATE TRIGGER fail_saved_playlist BEFORE INSERT ON music_playlists "
                       "WHEN NEW.name='Fail' BEGIN SELECT RAISE(ABORT, 'sensitive/private/path'); END")
        replacement = [self.saved_playlist('Inserted first'), self.saved_playlist('Fail')]
        with self.assertRaises(music.StorageUnavailable) as caught:
            self.store.update(self.preferences(saved_playlists=replacement, playlist=[], selected=None,
                                               volume=0.125, enabled=True))
        self.assertEqual(str(caught.exception), 'Music storage is unavailable')
        self.assertEqual(self.store.list(), before)
        self.assertEqual(music.Store(Journal(self.root)).list(), before)

    def test_saved_playlist_post_write_failure_rolls_back(self):
        before = self.store.update(self.preferences(saved_playlists=[self.saved_playlist('Original')]))
        save = self.store._save

        def write_then_fail(db, payload):
            save(db, payload)
            raise sqlite3.OperationalError('sensitive/private/path')

        with patch.object(self.store, '_save', side_effect=write_then_fail), self.assertRaises(music.StorageUnavailable):
            self.store.update(self.preferences(saved_playlists=[self.saved_playlist('Replacement')], enabled=True))
        self.assertEqual(self.store.list(), before)
        self.assertEqual(music.Store(Journal(self.root)).list(), before)

    def test_upload_and_retry_include_saved_playlists_without_rewriting_them(self):
        first = self.upload()['track']['id']
        saved = [self.saved_playlist('Keep', [first]), self.saved_playlist('Empty')]
        before = self.store.update(self.preferences(saved_playlists=saved, volume=0.125, enabled=True))
        with self.journal.connect() as db:
            for operation in ['DELETE', 'INSERT', 'UPDATE']:
                db.execute('CREATE TRIGGER saved_no_' + operation + ' BEFORE ' + operation +
                           " ON music_playlists BEGIN SELECT RAISE(ABORT, 'unexpected saved playlist write'); END")
        result = self.upload()
        self.assertEqual(result['library']['saved_playlists'], saved)
        self.assertEqual(result['library']['revision'], before['revision'] + 1)
        self.assertEqual(result['library']['playlist'], [first, result['track']['id']])
        self.assertEqual(result['library']['volume'], 0.125)
        self.assertTrue(result['library']['enabled'])
        self.assertEqual(self.upload(uid=result['track']['id']), result)
        self.assertEqual(music.Store(Journal(self.root)).list(), result['library'])

    def test_corrupt_saved_playlists_fail_closed_with_path_free_errors(self):
        uid = self.upload()['track']['id']
        valid = self.saved_playlist('Valid', [uid])
        before = self.store.list()
        payload = {key: before[key] for key in ['revision', 'playlist', 'selected', 'volume', 'enabled']}
        invalid_rows = [
            [dict(valid, id='../sensitive/private/path')],
            [dict(valid, id=valid['id'].upper())],
            [dict(valid, id=None)],
            [dict(valid, name='sensitive/private/path\n')],
            [dict(valid, name='x' * 121)],
            [dict(valid, tracks='sensitive/private/path')],
            [dict(valid, tracks=[str(uuid.uuid4())])],
            [dict(valid, tracks=[uid, uid])],
            [dict(valid, tracks=[uid] * 51)],
            [valid, self.saved_playlist('  VALID  ')],
            [self.saved_playlist('Playlist ' + str(index)) for index in range(21)],
        ]
        for rows in invalid_rows:
            with self.subTest(rows=repr(rows)):
                with self.journal.connect() as db:
                    db.execute('DELETE FROM music_playlists')
                    db.executemany('INSERT INTO music_playlists VALUES (?,?,?)',
                                   [(item['id'], item['name'], json.dumps(item['tracks'])) for item in rows])
                for call in [self.store.list, lambda: music.Store(Journal(self.root)),
                             lambda: self.store.update(payload), lambda: self.upload()]:
                    with self.assertRaises(music.StorageUnavailable) as caught:
                        call()
                    self.assertEqual(str(caught.exception), 'Music storage is unavailable')
                with self.journal.connect() as db:
                    db.execute('DELETE FROM music_playlists')
                self.assertEqual(self.store.list(), before)
        for value in ['["sensitive/private/path"', 'null', '"sensitive/private/path"',
                      '[' * 2000 + ']' * 2000]:
            with self.subTest(json=value[:40]):
                with self.journal.connect() as db:
                    db.execute('INSERT INTO music_playlists VALUES (?,?,?)', (valid['id'], 'Valid', value))
                for call in [self.store.list, lambda: music.Store(Journal(self.root))]:
                    with self.assertRaises(music.StorageUnavailable) as caught:
                        call()
                    self.assertEqual(str(caught.exception), 'Music storage is unavailable')
                with self.journal.connect() as db:
                    db.execute('DELETE FROM music_playlists')
                self.assertEqual(self.store.list(), before)

    def test_cas_and_upload_revision(self):
        old = self.preferences()
        saved = self.store.update(old)
        self.assertEqual(saved['revision'], 1)
        with self.assertRaises(music.Conflict):
            self.store.update(old)
        stale = self.preferences()
        self.upload()
        with self.assertRaises(music.Conflict):
            self.store.update(stale)
        self.assertEqual(self.store.list()['revision'], 2)

    def test_atomic_preferences_validate_every_field(self):
        uid = self.upload()['track']['id']
        before = self.store.list()
        cases = [
            None, [], {}, dict(self.preferences(), extra=True),
            self.preferences(revision=True), self.preferences(revision=-1),
            self.preferences(revision=1.0), self.preferences(revision=2 ** 63),
            self.preferences(playlist='bad'), self.preferences(playlist=[uid, uid]),
            self.preferences(playlist=[str(uuid.uuid4())]), self.preferences(playlist=[[]]),
            self.preferences(playlist=[uid] * 51), self.preferences(selected=None),
            self.preferences(selected=str(uuid.uuid4())), self.preferences(selected=[]),
            self.preferences(playlist=[], selected=uid),
            self.preferences(volume=True), self.preferences(volume='0.5'),
            self.preferences(volume=-0.1), self.preferences(volume=1.1),
            self.preferences(volume=float('nan')), self.preferences(volume=float('inf')),
            self.preferences(enabled=1), self.preferences(enabled=None),
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(music.ValidationError):
                self.store.update(payload)
            self.assertEqual(self.store.list(), before)
        self.store.update(self.preferences(volume=0))
        self.assertEqual(self.store.update(self.preferences(volume=1))['volume'], 1)

    def test_independent_store_cas_serialization(self):
        other = music.Store(Journal(self.root))
        initial = self.preferences()

        def save(store):
            try:
                return store.update(initial)['revision']
            except music.Conflict:
                return 'conflict'

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, [self.store, other]))
        self.assertCountEqual(results, [1, 'conflict'])

    def test_identity_canonical_and_name_validation(self):
        uid = str(uuid.uuid4())
        for value in ['../escape', uid.upper(), uid.replace('-', ''), '{' + uid + '}', '', None, 1, []]:
            with self.subTest(value=value), self.assertRaises(music.ValidationError):
                self.store.upload(io.BytesIO(MP3), len(MP3), value, 'track.mp3', 'audio/mpeg')
            with self.assertRaises(music.ValidationError):
                self.store.open_track(value)
        for value in ['', '  ', '.', '..', '../secret.mp3', 'folder/track', 'folder\\track', 'secret\0.mp3',
                      'line\nname', 'line\rname', 'tab\tname', 'del\x7fname', '\u0085', '\u202ename',
                      '\ud800', 'x' * 513, '\u00e9' * 257, None, 4, []]:
            with self.subTest(name=repr(value)), self.assertRaises(music.ValidationError):
                self.upload(name=value)
        self.assert_clean()
        result = self.upload(name='\u00e9' * 256)
        self.assertEqual(len(result['track']['name'].encode('utf-8')), 512)
        with self.assertRaises(music.ValidationError):
            self.store.open_track(str(uuid.uuid4()))

    def test_lengths_types_empty_and_short_stream(self):
        for length in [0, -1, True, 1.0, '1', None, music.MAX_FILE + 1]:
            with self.subTest(length=length), self.assertRaises(music.ValidationError):
                self.store.upload(io.BytesIO(MP3), length, str(uuid.uuid4()), 't', 'audio/mpeg')
        for stream in [None, MP3, 'text', object(), io.StringIO('not bytes')]:
            with self.subTest(stream=type(stream).__name__), self.assertRaises(music.ValidationError):
                self.store.upload(stream, len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        for data in [b'', MP3[:-1]]:
            with self.assertRaises(music.ValidationError):
                self.store.upload(io.BytesIO(data), len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        self.assert_clean()

    def test_bounded_stream_reads_no_body_overread(self):
        stream = ShortReads(MP3 + b'next request')
        result = self.store.upload(stream, len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        self.assertEqual(stream.tell(), len(MP3))
        self.assertGreater(len(stream.requests), 1)
        large = MP3 + b'x' * (2 * 1024 * 1024)

        class Bounded(io.BytesIO):
            def read(self, size):
                if not 0 < size <= 1024 * 1024:
                    raise AssertionError('Unbounded read')
                return super().read(size)

        uid = str(uuid.uuid4())
        self.store.upload(Bounded(large), len(large), uid, 'large', 'audio/mpeg')
        retry = self.store.upload(Bounded(large), len(large), uid, 'large', 'audio/mpeg')
        self.assertEqual(retry['library']['revision'], result['library']['revision'] + 1)
        with self.journal.connect() as db:
            digest = db.execute('SELECT digest FROM music_tracks WHERE id=?', (uid,)).fetchone()[0]
        self.assertEqual(digest, hashlib.sha256(large).hexdigest())

    def test_overproducing_stream_is_rejected(self):
        class Overproducing:
            def read(self, size):
                return MP3 + b'extra'

        with self.assertRaises(music.ValidationError):
            self.store.upload(Overproducing(), len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        self.assert_clean()

    def test_magic_and_alias_normalization(self):
        cases = [
            ('audio/mp3', 'audio/mpeg', MP3),
            (' Audio/X-MPEG ', 'audio/mpeg', b'\xff\xfb\x90\x00fixture'),
            ('audio/x-m4a', 'audio/mp4', b'\x00\x00\x00\x10ftypM4A \x00\x00\x00\x00'),
            ('audio/x-aac', 'audio/aac', b'\xff\xf1\x50\x80\x00\xff\xfcfixture'),
            ('audio/x-wav', 'audio/wav', b'RIFF\x24\x00\x00\x00WAVEfixture'),
            ('audio/wave', 'audio/wav', b'RIFF\x24\x00\x00\x00WAVEfixture'),
            ('application/ogg', 'audio/ogg', b'OggS\0' + b'\0' * 22),
            ('audio/x-flac', 'audio/flac', b'fLaCfixture'),
        ]
        for supplied, canonical, data in cases:
            with self.subTest(mime=supplied):
                self.assertEqual(self.upload(data=data, mime=supplied)['track']['mime'], canonical)

    def test_invalid_magic_mime_and_type(self):
        for mime in ['text/html', 'video/mp4', 'image/png', 'audio/mpeg; charset=utf-8', '', None, [], 3]:
            with self.subTest(mime=mime), self.assertRaises(music.ValidationError):
                self.upload(mime=mime)
        for mime in ['audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/wav', 'audio/ogg', 'audio/flac']:
            for data in [b'<!DOCTYPE html><html>fixture</html>', b'fixture', b' ID3' + MP3, b'\0' + MP3]:
                with self.subTest(mime=mime, data=data), self.assertRaises(music.ValidationError):
                    self.upload(data=data, mime=mime)
        for mime, data in [('audio/wav', b'RIFF\0\0\0\0AVI '), ('audio/mp4', b'\0\0\0\xffftypM4A \0\0\0\0'),
                           ('audio/mpeg', b'ID3'), ('audio/mpeg', b'\xff\xf0\xff\xff'),
                           ('audio/aac', b'\xff\xfb\x90\0\0\0\0'), ('audio/ogg', b'OggS\0')]:
            with self.subTest(mime=mime, data=data), self.assertRaises(music.ValidationError):
                self.upload(data=data, mime=mime)
        self.assert_clean()

    def test_idempotence_metadata_digest_size_and_truncation(self):
        uid = str(uuid.uuid4())
        first = self.upload(uid=uid)
        self.assertEqual(self.upload(uid=uid, mime='audio/mp3'), first)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)
        for data, name, mime in [(MP3, 'different.mp3', 'audio/mpeg'),
                                 (MP3[:-1] + b'X', 'Fixture.mp3', 'audio/mpeg'),
                                 (MP3 + b'X', 'Fixture.mp3', 'audio/mpeg'),
                                 (MP3, 'Fixture.mp3', 'audio/wav')]:
            stream = ShortReads(data)
            with self.subTest(name=name, mime=mime, size=len(data)), self.assertRaises(music.Conflict):
                self.store.upload(stream, len(data), uid, name, mime)
            self.assertEqual(stream.tell(), len(data))
        with self.assertRaises(music.ValidationError):
            self.store.upload(io.BytesIO(MP3[:-1]), len(MP3), uid, 'Fixture.mp3', 'audio/mpeg')
        self.assertEqual(self.store.list(), first['library'])
        self.assertEqual(music.Store(Journal(self.root)).upload(io.BytesIO(MP3), len(MP3), uid, 'Fixture.mp3', 'audio/mpeg'), first)

    def test_quotas_file_total_track_and_orphan(self):
        with patch.object(music, 'MAX_FILE', len(MP3) - 1), self.assertRaises(music.ValidationError):
            self.upload()
        with patch.object(music, 'MAX_TOTAL', len(MP3)):
            first = self.upload()
            with self.assertRaises(music.ValidationError):
                self.upload()
            self.assertEqual(self.upload(uid=first['track']['id']), first)
        self.store.update(self.preferences(playlist=[], selected=None))
        with patch.object(music, 'MAX_TRACKS', 1), self.assertRaises(music.ValidationError):
            self.upload()
        orphan = self.store.root / 'orphan.tmp'
        orphan.write_bytes(b'xx')
        orphan.chmod(0o600)
        with patch.object(music, 'MAX_TOTAL', len(MP3) * 2 + 1), self.assertRaises(music.ValidationError):
            self.upload()
        with patch.object(music, 'MAX_TRACKS', 2), self.assertRaises(music.ValidationError):
            self.upload()
        self.assertEqual(orphan.read_bytes(), b'xx')
        self.assertEqual(len(self.store.list()['tracks']), 1)
        self.assertEqual(len(music.Store(Journal(self.root)).list()['tracks']), 1)

    def test_existing_orphan_identity_never_overwritten(self):
        uid = str(uuid.uuid4())
        orphan = self.store.root / (uid + '.audio')
        orphan.write_bytes(b'original orphan')
        orphan.chmod(0o600)
        with self.assertRaises(music.Conflict):
            self.upload(uid=uid)
        self.assertEqual(orphan.read_bytes(), b'original orphan')
        self.assertEqual(self.store.list()['tracks'], [])
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_root_symlink_modes_owner_and_replacement(self):
        self.store.root.rmdir()
        target = self.root / 'target'
        target.mkdir(mode=0o700)
        self.store.root.symlink_to(target, target_is_directory=True)
        for call in [lambda: music.Store(self.journal), self.store.list, lambda: self.upload()]:
            with self.assertRaises(OSError):
                call()
        self.assertEqual(list(target.iterdir()), [])
        self.store.root.unlink()
        self.store.root.mkdir(mode=0o755)
        for call in [lambda: music.Store(self.journal), self.store.list]:
            with self.assertRaises(OSError):
                call()
        self.store.root.chmod(0o700)
        with patch.object(music.os, 'getuid', return_value=os.getuid() + 1), self.assertRaises(OSError):
            music.Store(self.journal)
        self.store.root.rmdir()
        self.store.root.write_bytes(b'not a directory')
        with self.assertRaises(OSError):
            music.Store(self.journal)

    def test_track_symlink_fifo_directory_modes_owner_and_size(self):
        uid = self.upload()['track']['id']
        path = self.store.root / (uid + '.audio')
        for mode in [0o644, 0o640, 0o400, 0o700]:
            path.chmod(mode)
            with self.subTest(mode=mode):
                for call in [lambda: self.store.open_track(uid), self.store.list, lambda: music.Store(self.journal)]:
                    with self.assertRaises(OSError):
                        call()
        path.chmod(0o600)
        actual_uid = os.getuid()
        real_fstat = os.fstat

        def different_owner(fd):
            info = real_fstat(fd)
            if stat.S_ISREG(info.st_mode):
                values = list(info)
                values[4] = actual_uid + 1
                return os.stat_result(values)
            return info

        with patch.object(music.os, 'fstat', side_effect=different_owner), self.assertRaises(OSError):
            self.store.open_track(uid)
        path.write_bytes(MP3 + b'changed size')
        with self.assertRaises(OSError):
            self.store.open_track(uid)
        path.unlink()
        outside = self.root / 'outside'
        outside.write_bytes(MP3)
        outside.chmod(0o600)
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            self.store.open_track(uid)
        with self.assertRaises(OSError):
            music.Store(self.journal)
        path.unlink()
        os.mkfifo(path, 0o600)
        with self.assertRaises(OSError):
            self.store.open_track(uid)
        path.unlink()
        path.mkdir(mode=0o700)
        with self.assertRaises(OSError):
            self.store.open_track(uid)
        path.rmdir()
        with self.assertRaises(OSError):
            self.store.open_track(uid)

    def test_hardlink_and_unsafe_orphan_rejected(self):
        uid = self.upload()['track']['id']
        path = self.store.root / (uid + '.audio')
        alias = self.root / 'hardlink'
        os.link(path, alias)
        with self.assertRaises(OSError):
            self.store.open_track(uid)
        alias.unlink()
        orphan = self.store.root / 'unsafe'
        orphan.symlink_to(self.root / 'missing')
        with self.assertRaises(OSError):
            self.upload()
        with self.assertRaises(OSError):
            music.Store(self.journal)

    def test_stored_path_tampering_fails_closed(self):
        uid = self.upload()['track']['id']
        with self.journal.connect() as db:
            db.execute('UPDATE music_tracks SET id=? WHERE id=?', ('../outside', uid))
        for call in [self.store.list, lambda: music.Store(self.journal)]:
            with self.assertRaises(OSError):
                call()

    def test_failures_are_path_free_and_rollback(self):
        error = OSError('sensitive/private/path/song.mp3')
        before = self.store.list()
        with patch.object(music.os, 'fsync', side_effect=error):
            with self.assertRaises(OSError) as caught:
                self.upload()
        self.assertNotIn('sensitive', str(caught.exception))
        self.assertNotIn(str(self.root), str(caught.exception))
        self.assertEqual(self.store.list(), before)
        self.assertEqual(list(self.store.root.iterdir()), [])
        with patch.object(self.store, '_save', side_effect=sqlite3.OperationalError('sensitive/private/path')):
            with self.assertRaises(OSError):
                self.store.update(self.preferences(enabled=True, volume=0.25))
        self.assertEqual(self.store.list(), before)

    def test_preference_write_rollback_and_upload_stream_failure(self):
        before = self.store.list()
        save = self.store._save

        def write_then_fail(db, payload):
            save(db, payload)
            raise sqlite3.OperationalError('synthetic failure after write')

        with patch.object(self.store, '_save', side_effect=write_then_fail), self.assertRaises(OSError):
            self.store.update(self.preferences(enabled=True, volume=0.25))
        self.assertEqual(self.store.list(), before)
        self.assertEqual(music.Store(Journal(self.root)).list(), before)

        class Broken(io.BytesIO):
            def read(self, size):
                if self.tell():
                    raise OSError('private/path/song.mp3')
                return super().read(3)

        with self.assertRaises(OSError) as caught:
            self.store.upload(Broken(MP3), len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        self.assertNotIn('private', str(caught.exception))
        closed = io.BytesIO(MP3)
        closed.close()
        with self.assertRaises(music.ValidationError):
            self.store.upload(closed, len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')
        self.assert_clean()

    def test_database_failure_after_publish_retains_quota_orphan_not_settings(self):
        before = self.store.list()
        with patch.object(self.store, '_save', side_effect=sqlite3.OperationalError('synthetic failure')):
            with self.assertRaises(OSError):
                self.upload()
        self.assertEqual(self.store.list(), before)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)
        self.assertEqual(music.Store(Journal(self.root)).list(), before)
        with patch.object(music, 'MAX_TOTAL', len(MP3)), self.assertRaises(music.ValidationError):
            self.upload()

    def test_slow_upload_and_retry_do_not_lock_session_journal(self):
        uid = str(uuid.uuid4())
        for retry in (False, True):
            entered, release = threading.Event(), threading.Event()
            class Held(io.BytesIO):
                def read(inner, size):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError('Fixture upload was not released')
                    return super().read(size)
            with self.subTest(retry=retry), concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                future = pool.submit(self.store.upload, Held(MP3), len(MP3), uid, 'Fixture.mp3', 'audio/mpeg')
                self.assertTrue(entered.wait(2))
                def session_write():
                    with self.journal.lock, self.journal.connect() as db:
                        db.execute('CREATE TABLE IF NOT EXISTS unrelated_session_state (value INTEGER)')
                        db.execute('INSERT INTO unrelated_session_state VALUES (1)')
                    return self.store.list()
                try:
                    listing = pool.submit(session_write).result(timeout=2)
                    self.assertEqual(len(listing['tracks']), int(retry))
                    preferences = {key:value for key,value in listing.items() if key != 'tracks'}
                    preferences.update(volume=0.25, enabled=True)
                    self.store.update(preferences)
                finally:
                    release.set()
                result = future.result(timeout=3)
                self.assertEqual(result['library']['volume'], 0.25)
                self.assertTrue(result['library']['enabled'])
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_inflight_body_reserves_quota_before_receiving(self):
        other = music.Store(Journal(self.root))
        entered, release = threading.Event(), threading.Event()
        class Held(io.BytesIO):
            def read(inner, size):
                entered.set()
                if not release.wait(5):
                    raise AssertionError('Fixture upload was not released')
                return super().read(size)
        with patch.object(music, 'MAX_TOTAL', len(MP3)), concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.store.upload, Held(MP3), len(MP3), str(uuid.uuid4()), 'first', 'audio/mpeg')
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(music.ValidationError):
                    other.upload(io.BytesIO(MP3), len(MP3), str(uuid.uuid4()), 'second', 'audio/mpeg')
            finally:
                release.set()
            first.result(timeout=3)
        self.assertEqual(len(self.store.list()['tracks']), 1)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_simultaneous_identical_uploads_publish_once(self):
        other = music.Store(Journal(self.root))
        gate = threading.Barrier(2)
        uid = str(uuid.uuid4())
        class Together(io.BytesIO):
            def read(inner, size):
                gate.wait(3)
                return super().read(size)
        def upload(store):
            return store.upload(Together(MP3), len(MP3), uid, 'Fixture.mp3', 'audio/mpeg')
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(upload, (self.store, other)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]['library']['revision'], 1)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_concurrent_uploads_do_not_exceed_quota(self):
        other = music.Store(Journal(self.root))

        def save(store):
            try:
                return store.upload(io.BytesIO(MP3), len(MP3), str(uuid.uuid4()), 't', 'audio/mpeg')['track']['id']
            except music.ValidationError:
                return 'full'

        with patch.object(music, 'MAX_TOTAL', len(MP3)):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(save, [self.store, other]))
        self.assertEqual(results.count('full'), 1)
        self.assertEqual(len(self.store.list()['tracks']), 1)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_exception_hierarchy(self):
        self.assertTrue(issubclass(music.ValidationError, ValueError))
        self.assertTrue(issubclass(music.Conflict, Exception))
        self.assertTrue(issubclass(music.StorageUnavailable, OSError))


if __name__ == '__main__':
    unittest.main()
