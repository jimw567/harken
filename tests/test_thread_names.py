"""Synthetic agents and isolated journal storage; never import or call a CLI."""
import concurrent.futures
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location('test_title_store', Path(__file__).resolve().parents[1] / 'thread_names.py')
names = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(names)

FIELDS = {'title', 'title_mode', 'pinned_title', 'title_revision'}


def agent(label='one', **changes):
    value = dict(id=hashlib.sha256(label.encode('ascii')).hexdigest(), session='session-' + label,
                 server='example-server', pane='pane-' + label, terminal='terminal-' + label,
                 cli='example-agent', number=1, title='Automatic native title')
    value.update(changes)
    return value


class Journal:
    """The existing SubmissionJournal lock/connect interface, without a server."""
    def __init__(self, root):
        self.path = root / 'journal.sqlite3'
        self.lock = threading.RLock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        return db


class PayloadTests(unittest.TestCase):
    def payload(self, **changes):
        value = dict(thread=agent()['id'], mode='pinned', title='Pinned name', revision='a' * 32)
        value.update(changes)
        return value

    def test_valid_exact_payloads_and_utf8(self):
        for mode, title in [('auto', None), ('pinned', 'A name'), ('pinned', '\u540d\u79f0')]:
            payload = self.payload(mode=mode, title=title)
            for raw in [json.dumps(payload), json.dumps(payload, ensure_ascii=False).encode('utf-8')]:
                with self.subTest(raw=repr(raw)):
                    self.assertEqual(names.parse_payload(raw), payload)

    def test_fields_are_exact_and_duplicate_keys_rejected(self):
        payload = self.payload()
        for field in payload:
            missing = dict(payload)
            missing.pop(field)
            with self.assertRaises(ValueError):
                names.parse_payload(json.dumps(missing))
            for raw_field in [json.dumps(field), '"\\u%04x%s"' % (ord(field[0]), field[1:])]:
                duplicate = json.dumps(payload)[:-1] + ',' + raw_field + ':' + json.dumps(payload[field]) + '}'
                with self.assertRaises(ValueError):
                    names.parse_payload(duplicate)
        with self.assertRaises(ValueError):
            names.parse_payload(json.dumps(dict(payload, unexpected=True)))

    def test_malformed_nonobjects_encodings_constants_and_body_types(self):
        invalid = [None, True, 1, {}, [], bytearray(b'{}'), '', '{', '{} trailing',
                   '[]', 'null', 'true', '12', '"text"', b'\xff',
                   b'\xff\xfe' + '{}'.encode('utf-16-le'), '\ud800',
                   '\ufeff' + json.dumps(self.payload()), '[' * 510 + ']' * 510]
        for constant in ['NaN', 'Infinity', '-Infinity']:
            invalid.append(json.dumps(self.payload()).replace('"Pinned name"', constant))
        for value in invalid:
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError):
                    names.parse_payload(value)

    def test_payload_size_is_bounded_in_utf8_bytes(self):
        raw = json.dumps(self.payload())
        exact = raw + ' ' * (1024 - len(raw))
        self.assertEqual(names.parse_payload(exact), self.payload())
        for raw in [exact + ' ', (exact + ' ').encode('ascii'), '\u00e9' * 600]:
            with self.assertRaises(ValueError):
                names.parse_payload(raw)
        unicode_raw = json.dumps(self.payload(title='\u00e9' * 60), ensure_ascii=False)
        padded = unicode_raw + ' ' * (1024 - len(unicode_raw))
        self.assertEqual(len(padded), 1024)
        self.assertGreater(len(padded.encode('utf-8')), 1024)
        with self.assertRaises(ValueError):
            names.parse_payload(padded)

    def test_identity_revision_and_mode_types_are_strict(self):
        invalids = {
            'thread': [None, True, False, 0, 1, [], {}, '', 'a' * 63, 'a' * 65, 'A' * 64,
                       'g' * 64, 'a' * 64 + '\n', '../not-a-thread'],
            'revision': [None, True, False, 0, 1, [], {}, '', 'a' * 31, 'a' * 33, 'A' * 32,
                         'g' * 32, 'a' * 32 + '\n'],
            'mode': [None, True, False, 0, 1, [], {}, '', 'AUTO', 'pin', 'pinned ', ' auto'],
            'title': [None, True, False, 0, 1, [], {}, '', ' ', ' leading', 'trailing '],
        }
        for field, values in invalids.items():
            for value in values:
                with self.subTest(field=field, value=repr(value)):
                    with self.assertRaises(ValueError):
                        names.parse_payload(json.dumps(self.payload(**{field: value})))
        for title in ['', 'name', True, 1, [], {}]:
            with self.assertRaises(ValueError):
                names.parse_payload(json.dumps(self.payload(mode='auto', title=title)))

    def test_titles_reject_controls_format_characters_and_surrogates(self):
        controls = [chr(number) for number in list(range(32)) + list(range(127, 160))]
        controls += ['\u00ad', '\u061c', '\u200b', '\u200c', '\u200d', '\u200e', '\u200f',
                     '\u2028', '\u2029', '\u202a', '\u202b', '\u202c', '\u202d', '\u202e',
                     '\u2060', '\u2066', '\u2067', '\u2068', '\u2069', '\ufeff', '\ud800', '\udfff']
        for control in controls:
            with self.subTest(codepoint=hex(ord(control))):
                with self.assertRaises(ValueError):
                    names.parse_payload(json.dumps(self.payload(title='A' + control + 'B')))

    def test_title_byte_limits_and_printable_unicode_are_not_normalized(self):
        for title in ['x', 'x' * 120, '\u00e9' * 60, '\u540d' * 40, '\U0001f642' * 30,
                      'A  B', 'A\u0301', '<script>alert(1)</script>', "A 'title' / C:\\work"]:
            with self.subTest(title=repr(title)):
                self.assertEqual(names.parse_payload(json.dumps(self.payload(title=title)))['title'], title)
        for title in ['x' * 121, '\u00e9' * 61, '\u540d' * 41, '\U0001f642' * 31]:
            with self.assertRaises(ValueError):
                names.parse_payload(json.dumps(self.payload(title=title)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='thread-names-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root)
        self.store = names.Store(self.journal)
        self.agent = agent()

    def fields(self, value):
        return {name: value[name] for name in FIELDS}

    def decorate(self, target=None, store=None):
        return (store or self.store).decorate([self.agent if target is None else target])[0]

    def save(self, mode='pinned', title='Pinned name', *, target=None, revision=None, store=None):
        target = self.agent if target is None else target
        store = self.store if store is None else store
        if revision is None:
            revision = self.decorate(target, store)['title_revision']
        return store.save(target, mode, title, revision)

    def other_store(self):
        return names.Store(Journal(self.root))

    def rows(self):
        with contextlib.closing(self.journal.connect()) as db:
            return [dict(row) for row in db.execute('SELECT * FROM title_preferences ORDER BY thread')]

    def forbid_writes(self):
        with contextlib.closing(self.journal.connect()) as db, db:
            for operation in ['UPDATE', 'INSERT', 'DELETE']:
                db.execute('CREATE TRIGGER forbid_' + operation + ' BEFORE ' + operation +
                           " ON title_preferences BEGIN SELECT RAISE(ABORT, 'unexpected row write'); END")

    def test_default_shallow_copies_and_no_rows_on_listing(self):
        original = dict(self.agent, extra={'nested': 'kept'}, title_mode='pinned', pinned_title='spoof',
                        title_revision='f' * 32)
        result = self.decorate(original)
        self.assertIsNot(result, original)
        self.assertIs(result['extra'], original['extra'])
        self.assertEqual(result['title'], original['title'])
        self.assertEqual(result['title_mode'], 'auto')
        self.assertIsNone(result['pinned_title'])
        self.assertRegex(result['title_revision'], r'^[0-9a-f]{32}$')
        self.assertEqual(set(result), set(original) | FIELDS)
        self.assertEqual(original['pinned_title'], 'spoof')
        self.assertEqual(self.store.decorate([]), [])
        self.assertEqual(self.rows(), [])

    def test_pin_unpin_and_public_save_fields(self):
        initial = self.decorate()['title_revision']
        pinned = self.save(revision=initial)
        self.assertEqual(set(pinned), FIELDS)
        self.assertEqual(pinned['title_mode'], 'pinned')
        self.assertEqual(pinned['title'], 'Pinned name')
        self.assertEqual(pinned['pinned_title'], 'Pinned name')
        self.assertNotEqual(pinned['title_revision'], initial)
        self.assertEqual(self.fields(self.decorate()), pinned)
        self.assertEqual(self.agent['title'], 'Automatic native title')
        automatic = self.save('auto', None, revision=pinned['title_revision'])
        self.assertEqual(automatic['title_mode'], 'auto')
        self.assertIsNone(automatic['pinned_title'])
        self.assertEqual(automatic['title'], self.agent['title'])
        self.assertNotIn(automatic['title_revision'], [initial, pinned['title_revision']])
        self.assertEqual(self.fields(self.decorate()), automatic)
        self.assertEqual(len(self.rows()), 1)

    def test_shared_clients_restart_and_only_existing_journal_file(self):
        other = self.other_store()
        initial = self.decorate()['title_revision']
        self.assertEqual(other.decorate([self.agent])[0]['title_revision'], initial)
        pinned = self.save(revision=initial)
        self.assertEqual(self.fields(self.decorate(store=other)), pinned)
        renamed = self.save(title='Another shared name', revision=pinned['title_revision'], store=other)
        self.assertEqual(self.fields(self.decorate()), renamed)
        self.assertEqual(self.fields(self.decorate(store=self.other_store())), renamed)
        self.assertEqual([path.name for path in self.root.iterdir()], ['journal.sqlite3'])

    def test_native_title_status_number_directory_do_not_change_revision(self):
        initial = self.decorate()['title_revision']
        changed = dict(self.agent, title='Native rename', status='working', number=900, cwd='/synthetic/path')
        automatic = self.decorate(changed)
        self.assertEqual(automatic['title'], 'Native rename')
        self.assertEqual(automatic['title_revision'], initial)
        pinned = self.save(target=changed, revision=initial)
        for value in [self.agent, changed, dict(changed, title='Another native rename')]:
            self.assertEqual(self.fields(self.decorate(value)), pinned)
        unpinned = self.save('auto', None, target=changed, revision=pinned['title_revision'])
        self.assertEqual(unpinned['title'], 'Native rename')
        self.assertEqual(self.decorate()['title'], self.agent['title'])
        self.assertEqual(self.decorate()['title_revision'], unpinned['title_revision'])

    def test_noop_default_pins_unpins_and_unchanged_polls_do_not_write(self):
        initial = self.decorate()['title_revision']
        self.forbid_writes()
        before = self.journal.path.read_bytes()
        for _index in range(3):
            self.assertEqual(self.decorate()['title_revision'], initial)
            self.assertEqual(self.save('auto', None, revision=initial)['title_revision'], initial)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.journal.path.read_bytes(), before)
        with contextlib.closing(self.journal.connect()) as db, db:
            for operation in ['UPDATE', 'INSERT', 'DELETE']:
                db.execute('DROP TRIGGER forbid_' + operation)
        pinned = self.save(revision=initial)
        self.forbid_writes()
        before = self.journal.path.read_bytes()
        for store in [self.store, self.other_store()]:
            self.assertEqual(self.fields(self.decorate(store=store)), pinned)
            self.assertEqual(self.save(revision=pinned['title_revision'], store=store), pinned)
        self.assertEqual(self.journal.path.read_bytes(), before)

    def test_auto_saved_noop_keeps_revision(self):
        pinned = self.save()
        automatic = self.save('auto', None, revision=pinned['title_revision'])
        self.forbid_writes()
        self.assertEqual(self.save('auto', None, revision=automatic['title_revision']), automatic)
        self.assertEqual(self.fields(self.decorate(store=self.other_store())), automatic)

    def test_stale_revision_rejected_even_if_same_desired_value_and_aba(self):
        initial = self.decorate()['title_revision']
        pinned = self.save(revision=initial)
        before = self.rows()
        for mode, title in [('pinned', 'Pinned name'), ('pinned', 'Other'), ('auto', None)]:
            with self.assertRaises(names.TitleConflict):
                self.save(mode, title, revision=initial)
        self.assertEqual(self.rows(), before)
        automatic = self.save('auto', None, revision=pinned['title_revision'])
        repinned = self.save(revision=automatic['title_revision'])
        with self.assertRaises(names.TitleConflict):
            self.save('auto', None, revision=pinned['title_revision'])
        self.assertNotEqual(repinned['title_revision'], pinned['title_revision'])
        self.assertEqual(self.fields(self.decorate()), repinned)

    def test_same_number_and_directory_never_share_pins(self):
        pinned = self.save()
        replacement = agent('replacement', number=self.agent['number'], cwd='/synthetic/path')
        old, new = self.store.decorate([dict(self.agent, cwd='/synthetic/path'), replacement])
        self.assertEqual(self.fields(old), pinned)
        self.assertEqual(new['title_mode'], 'auto')
        self.assertNotEqual(new['title_revision'], old['title_revision'])
        with self.assertRaises(names.TitleConflict):
            self.save(target=replacement, revision=pinned['title_revision'])
        self.assertEqual(len(self.rows()), 1)

    def test_clear_and_every_full_binding_component_invalidate_pins(self):
        for field in ['session', 'server', 'pane', 'terminal', 'cli']:
            with self.subTest(field=field):
                original = agent('binding-' + field)
                pinned = self.save(target=original)
                replacement = dict(original, **{field: 'replacement-' + field})
                before = self.rows()
                with self.assertRaises(names.TitleConflict):
                    self.save(target=replacement, revision=pinned['title_revision'])
                self.assertEqual(self.rows(), before)
                reset = self.decorate(replacement)
                self.assertEqual(reset['title_mode'], 'auto')
                self.assertIsNone(reset['pinned_title'])
                self.assertEqual(reset['title'], original['title'])
                self.assertNotEqual(reset['title_revision'], pinned['title_revision'])
                with self.assertRaises(names.TitleConflict):
                    self.save(target=replacement, revision=pinned['title_revision'])
                with self.assertRaises(names.TitleConflict):
                    self.save(target=original, revision=pinned['title_revision'])
                # Reusing the old identity cannot resurrect its former pin.
                self.assertEqual(self.decorate(original)['title_mode'], 'auto')
                repinned = self.save(target=replacement)
                self.assertEqual(repinned['title_mode'], 'pinned')

    def test_binding_aba_never_reuses_an_old_unsaved_default_revision(self):
        original_default = self.decorate()['title_revision']
        pinned = self.save(revision=original_default)
        replacement = dict(self.agent, session='replacement-session')
        replaced = self.decorate(replacement)
        returned = self.decorate()
        self.assertNotIn(returned['title_revision'], [original_default, pinned['title_revision'], replaced['title_revision']])
        self.assertEqual(returned['title_mode'], 'auto')
        with self.assertRaises(names.TitleConflict):
            self.save(title='Delayed old default pin', revision=original_default)
        self.assertEqual(self.fields(self.decorate()), self.fields(returned))

    def test_default_revision_binds_all_identity_parts_without_storage(self):
        initial = self.decorate()['title_revision']
        for field in ['id', 'session', 'server', 'pane', 'terminal', 'cli']:
            value = hashlib.sha256(b'replacement').hexdigest() if field == 'id' else 'new-' + field
            replacement = dict(self.agent, **{field: value})
            revision = self.decorate(replacement)['title_revision']
            self.assertNotEqual(revision, initial)
            with self.assertRaises(names.TitleConflict):
                self.save(target=replacement, revision=initial)
        self.assertEqual(self.rows(), [])

    def test_noop_after_binding_reset_never_writes_again(self):
        self.save()
        replacement = dict(self.agent, session='after-clear')
        reset = self.fields(self.decorate(replacement))
        self.forbid_writes()
        self.assertEqual(self.fields(self.decorate(replacement)), reset)
        self.assertEqual(self.save('auto', None, target=replacement, revision=reset['title_revision']), reset)
        self.assertEqual(self.fields(self.decorate(replacement, self.other_store())), reset)

    def test_disappearance_and_empty_listing_do_not_silently_delete_saved_names(self):
        pinned = self.save()
        before = self.rows()
        self.store.decorate([])
        self.store.decorate([agent('another')])
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.fields(self.decorate()), pinned)

    def test_independent_journals_concurrent_cas_has_exactly_one_winner(self):
        other = self.other_store()
        self.assertIsNot(self.journal.lock, other.journal.lock)
        for index in range(8):
            target = agent('race-' + str(index))
            initial = self.decorate(target)['title_revision']
            barrier = threading.Barrier(2)

            def save(store, title):
                barrier.wait(timeout=5)
                try:
                    return store.save(target, 'pinned', title, initial)
                except names.TitleConflict:
                    return None

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(save, self.store, 'First name')
                second = pool.submit(save, other, 'Second name')
                results = [first.result(timeout=10), second.result(timeout=10)]
            successes = [value for value in results if value is not None]
            self.assertEqual(len(successes), 1)
            self.assertEqual(self.fields(self.decorate(target)), successes[0])

    def test_concurrent_identical_noops_are_stable(self):
        other = self.other_store()
        pinned = self.save()
        self.forbid_writes()
        barrier = threading.Barrier(2)

        def save(store):
            barrier.wait(timeout=5)
            return store.save(self.agent, 'pinned', 'Pinned name', pinned['title_revision'])

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(save, [self.store, other])), [pinned, pinned])

    def test_invalid_agent_identity_and_missing_parts_fail_closed(self):
        invalid = [None, [], '', {}, {'id': self.agent['id']}]
        for value in [None, True, False, 0, [], {}, '', 'a' * 63, 'a' * 65, 'A' * 64,
                      'g' * 64, 'a' * 64 + '\n']:
            invalid.append(dict(self.agent, id=value))
        for field in ['session', 'server', 'pane', 'terminal', 'cli']:
            missing = dict(self.agent)
            missing.pop(field)
            invalid.append(missing)
            for value in [None, True, False, 1, [], {}, '', '   ', '\n', 'line\nvalue', '\x7f',
                          '\x85', '\u200b', '\ud800', 'x' * 4097, '\u540d' * 1366]:
                invalid.append(dict(self.agent, **{field: value}))
        for target in invalid:
            with self.subTest(target=repr(target)):
                with self.assertRaises(ValueError):
                    self.store.decorate([target])
                with self.assertRaises(ValueError):
                    self.store.save(target, 'auto', None, 'a' * 32)
        self.assertEqual(self.rows(), [])

    def test_invalid_lists_duplicates_and_batch_validation_are_atomic(self):
        self.save()
        before = self.rows()
        for values in [None, {}, self.agent, 'invalid', iter([self.agent]),
                       [self.agent] * 1025, [self.agent, dict(self.agent, session='other')],
                       [dict(self.agent, session='new'), agent('bad', cli=None)]]:
            with self.subTest(values=repr(values)[:150]):
                with self.assertRaises(ValueError):
                    self.store.decorate(values)
                self.assertEqual(self.rows(), before)
        many = [agent('bounded-' + str(number)) for number in range(1024)]
        self.assertEqual(len(self.store.decorate(many)), 1024)
        self.assertEqual(self.rows(), before)
        self.assertEqual(len(self.store.decorate(tuple(many[:2]))), 2)

    def test_save_validates_modes_titles_revision_without_writes(self):
        revision = self.decorate()['title_revision']
        invalid = [(None, None, revision), (True, None, revision), (1, None, revision),
                   ([], None, revision), ({}, None, revision), ('AUTO', None, revision),
                   ('auto', '', revision), ('auto', True, revision), ('auto', [], revision),
                   ('pinned', None, revision), ('pinned', True, revision), ('pinned', 1, revision),
                   ('pinned', [], revision), ('pinned', {}, revision), ('pinned', '', revision),
                   ('pinned', ' leading', revision), ('pinned', 'trailing ', revision),
                   ('pinned', '\u00e9' * 61, revision), ('pinned', 'A\u200bB', revision),
                   ('pinned', 'A\x85B', revision), ('pinned', '\ud800', revision)]
        invalid += [('auto', None, value) for value in [None, True, 1, [], {}, '', 'a' * 31,
                                                       'A' * 32, 'g' * 32, 'a' * 32 + '\n']]
        for mode, title, expected in invalid:
            with self.subTest(mode=repr(mode), title=repr(title), revision=repr(expected)):
                with self.assertRaises(ValueError):
                    self.store.save(self.agent, mode, title, expected)
        self.assertEqual(self.rows(), [])

    def test_printable_unicode_and_sql_text_round_trip_exactly(self):
        for title in ['\u00e9' * 60, '\u540d' * 40, '\U0001f642' * 30, 'A  B', 'A\u0301',
                      "Robert'); DROP TABLE title_preferences;--"]:
            with self.subTest(title=repr(title)):
                result = self.save(title=title)
                self.assertEqual(result['pinned_title'], title)
                self.assertEqual(self.decorate()['title'], title)
                self.assertEqual(self.rows()[0]['title'], title)

    def test_persisted_rows_hash_full_identity_and_never_store_raw_session(self):
        pinned = self.save()
        row = self.rows()[0]
        self.assertEqual(set(row), {'thread', 'binding', 'mode', 'title', 'revision'})
        self.assertEqual(row['thread'], self.agent['id'])
        self.assertRegex(row['binding'], r'^[0-9a-f]{64}$')
        self.assertEqual(row['revision'], pinned['title_revision'])
        content = self.journal.path.read_bytes()
        for field in ['session', 'server', 'pane', 'terminal', 'cli']:
            self.assertNotIn(self.agent[field], repr(row))
            self.assertNotIn(self.agent[field].encode('utf-8'), content)
            self.assertNotIn(field, pinned)

    def test_storage_initialization_connect_read_and_write_errors_are_safe(self):
        with patch.object(self.journal, 'connect', side_effect=PermissionError('/private/path')):
            for operation in [lambda: names.Store(self.journal), lambda: self.decorate(),
                              lambda: self.store.save(self.agent, 'auto', None, 'a' * 32)]:
                with self.assertRaises(names.StorageUnavailable) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'Thread title storage is unavailable')
                self.assertTrue(caught.exception.__suppress_context__)
        self.forbid_writes()
        revision = self.decorate()['title_revision']
        with self.assertRaises(names.StorageUnavailable) as caught:
            self.save(revision=revision)
        self.assertEqual(str(caught.exception), 'Thread title storage is unavailable')
        self.assertEqual(self.rows(), [])
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TABLE title_preferences')
        with self.assertRaises(names.StorageUnavailable):
            self.decorate()

    def test_post_write_error_rolls_back_save_and_binding_invalidation(self):
        pinned = self.save()
        before = self.rows()
        persist = self.store._save

        def fail_after_save(db, row):
            persist(db, row)
            raise sqlite3.OperationalError('private/session/path')

        with patch.object(self.store, '_save', side_effect=fail_after_save):
            for operation in [lambda: self.save(title='Another name', revision=pinned['title_revision']),
                              lambda: self.decorate(dict(self.agent, session='replacement'))]:
                with self.assertRaises(names.StorageUnavailable):
                    operation()
                self.assertEqual(self.rows(), before)
        self.assertEqual(self.fields(self.decorate()), pinned)

    def test_batch_storage_failure_rolls_back_all_invalidations(self):
        second = agent('second')
        self.save()
        self.save(target=second)
        before = self.rows()
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute("CREATE TRIGGER fail_second BEFORE UPDATE ON title_preferences WHEN NEW.thread='" +
                       second['id'] + "' BEGIN SELECT RAISE(ABORT, 'private/path'); END")
        with self.assertRaises(names.StorageUnavailable):
            self.store.decorate([dict(self.agent, session='new'), dict(second, session='new')])
        self.assertEqual(self.rows(), before)

    def test_malformed_stored_revision_title_and_binding_fail_closed_without_repair(self):
        self.save()
        for column, value in [('revision', 'bad'), ('binding', 'bad'), ('title', 'A\u200bB')]:
            with self.subTest(column=column):
                with contextlib.closing(self.journal.connect()) as db, db:
                    old = db.execute('SELECT ' + column + ' FROM title_preferences').fetchone()[0]
                    db.execute('UPDATE title_preferences SET ' + column + '=?', (value,))
                before = self.rows()
                with self.assertRaises(names.StorageUnavailable):
                    self.decorate()
                with self.assertRaises(names.StorageUnavailable):
                    self.store.save(self.agent, 'auto', None, 'a' * 32)
                self.assertEqual(self.rows(), before)
                with contextlib.closing(self.journal.connect()) as db, db:
                    db.execute('UPDATE title_preferences SET ' + column + '=?', (old,))


if __name__ == '__main__':
    unittest.main()
