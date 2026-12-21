"""Public synthetic PR metadata and isolated SQLite only; no server or network."""
import concurrent.futures
import contextlib
import copy
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location(
    'test_connector_view_store', Path(__file__).resolve().parents[1] / 'connector_views.py')
views = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(views)

REPO = 'forge.example/example/project'
GENERATION = '0123456789abcdef' * 2
SNAPSHOT_ID = '0123456789abcdef' * 4
FIELDS = ('number', 'title', 'author', 'base', 'state', 'review', 'my_review',
          'ci', 'created', 'updated', 'p0')


class Journal:
    """The existing SubmissionJournal SQLite/lock interface, without live state."""
    def __init__(self, root):
        self.path = root / 'journal.sqlite3'
        self.lock = threading.RLock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        return db


def snapshot(version=3, generation=GENERATION, repository=REPO, snapshot_id=SNAPSHOT_ID):
    return {'repository': repository, 'status': 'ok', 'stale': False, 'truncated': False,
            'updated_at': '2026-01-01T00:00:00Z', 'snapshot_id': snapshot_id,
            'change_tracking': {'generation': generation, 'version': version},
            'items': [{'number': 42, 'title': 'Synthetic PR title', 'author': 'example-user',
                       'base': 'main', 'state': 'OPEN', 'review': 'pending', 'my_review': '-',
                       'ci': 'running', 'created': '01-01', 'updated': '01-01', 'p0': False,
                       'field_versions': {'number': 1, 'title': 2, 'ci': version}}]}


class ConnectorViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='connector-views-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root)
        self.store = views.Store(self.journal)

    def other_store(self):
        return views.Store(Journal(self.root))

    def acknowledge(self, value=None, store=None, **changes):
        value = snapshot() if value is None else value
        marker = value['change_tracking']
        arguments = dict(generation=marker['generation'], version=marker['version'],
                         snapshot_id=value['snapshot_id'])
        arguments.update(changes)
        return (store or self.store).acknowledge(value, **arguments)

    def rows(self):
        with contextlib.closing(self.journal.connect()) as db:
            return [dict(row) for row in db.execute(
                'SELECT * FROM connector_views ORDER BY repository,generation')]

    def assert_unmarked(self, value):
        self.assertIs(value['update_unseen'], False)
        self.assertIs(type(value['seen_version']), int)
        self.assertEqual(value['seen_version'], 0)
        for item in value['items']:
            self.assertEqual(item['updated_fields'], [])

    def test_first_snapshot_is_unseen_without_a_read_baseline(self):
        value = snapshot()
        result = self.store.decorate(value)
        self.assertIs(result['update_unseen'], True)
        self.assertIs(type(result['seen_version']), int)
        self.assertEqual(result['seen_version'], 0)
        self.assertEqual(result['items'][0]['updated_fields'], ['number', 'title', 'ci'])
        self.assertEqual(set(result), set(value) | {'update_unseen', 'seen_version'})
        self.assertEqual(set(result['items'][0]), set(value['items'][0]) | {'updated_fields'})
        for unused in range(3):
            self.assertEqual(self.store.decorate(value), result)
        self.assertEqual(self.rows(), [])

    def test_exact_acknowledgment_and_item_copies_never_mutate_producer(self):
        value = snapshot()
        original = copy.deepcopy(value)
        result = self.store.decorate(value)
        self.assertIsNot(result, value)
        self.assertIsNot(result['items'], value['items'])
        self.assertIsNot(result['items'][0], value['items'][0])
        self.assertIsNot(result['change_tracking'], value['change_tracking'])
        self.assertIsNot(result['items'][0]['field_versions'], value['items'][0]['field_versions'])
        result['items'][0]['title'] = 'Only a display copy'
        result['items'][0]['field_versions']['title'] = 3
        result['change_tracking']['version'] = 1
        self.assertEqual(value, original)
        acknowledged = self.acknowledge(value)
        self.assertFalse(acknowledged['update_unseen'])
        self.assertEqual(acknowledged['seen_version'], 3)
        self.assertEqual(acknowledged['items'][0]['updated_fields'], [])
        self.assertIsNot(acknowledged['items'][0], value['items'][0])
        self.assertEqual(self.store.decorate(value), acknowledged)
        self.assertEqual(value, original)

    def test_reexport_id_and_values_never_reset_or_infer_change_versions(self):
        self.acknowledge()
        value = snapshot(snapshot_id='b' * 64)
        value['updated_at'] = '2026-01-02T00:00:00Z'
        value['items'][0].update(title='Another producer value', ci='passed')
        result = self.store.decorate(value)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(result['seen_version'], 3)
        self.assertEqual(result['items'][0]['updated_fields'], [])
        # Same versions, new file identity: only the new exact receipt is valid.
        with self.assertRaises(ValueError):
            self.acknowledge(value, snapshot_id=SNAPSHOT_ID)
        self.assertFalse(self.acknowledge(value)['update_unseen'])

    def test_changed_back_values_still_follow_producer_versions(self):
        original = snapshot()
        self.acknowledge(original)
        changed = snapshot(4, snapshot_id='b' * 64)
        changed['items'][0]['title'] = 'Temporary producer value'
        changed['items'][0]['field_versions']['title'] = 4
        restored = snapshot(5, snapshot_id='c' * 64)
        restored['items'][0]['field_versions']['title'] = 5
        self.assertEqual(restored['items'][0]['title'], original['items'][0]['title'])
        for value in [changed, restored]:
            result = self.store.decorate(value)
            self.assertTrue(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], ['title', 'ci'])
        self.acknowledge(restored)
        self.assertFalse(self.store.decorate(changed)['update_unseen'])
        self.assertEqual(self.store.decorate(restored)['items'][0]['updated_fields'], [])

    def test_only_per_field_versions_newer_than_seen_are_marked(self):
        self.acknowledge()
        value = snapshot(8)
        value['items'][0]['field_versions'] = dict(zip(FIELDS, [1, 2, 3, 4, 5, 3, 7, 8, 1, 4, 8]))
        value['items'].append({'number': 43, 'field_versions': {'ci': 3, 'p0': 8}})
        value['items'].append({'number': 44, 'field_versions': {}})
        value['items'].append({'number': 45})
        result = self.store.decorate(value)
        self.assertEqual(result['items'][0]['updated_fields'],
                         ['base', 'state', 'my_review', 'ci', 'updated', 'p0'])
        self.assertEqual(result['items'][1]['updated_fields'], ['p0'])
        self.assertEqual(result['items'][2]['updated_fields'], [])
        self.assertEqual(result['items'][3]['updated_fields'], [])
        self.assertTrue(result['update_unseen'])
        self.assertEqual(self.rows()[0]['seen_version'], 3)

    def test_empty_snapshot_can_mark_removals_without_pr_value_diffing(self):
        self.acknowledge()
        value = snapshot(4)
        value['items'] = []
        result = self.store.decorate(value)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['items'], [])
        self.assertFalse(self.acknowledge(value)['update_unseen'])

    def test_missing_tracking_keeps_legacy_snapshots_unmarked(self):
        self.acknowledge()
        value = snapshot()
        del value['change_tracking']
        del value['items'][0]['field_versions']
        value.update(update_unseen=True, seen_version=999)
        value['items'][0]['updated_fields'] = ['title']
        before = self.rows()
        self.assert_unmarked(self.store.decorate(value))
        with self.assertRaises(ValueError):
            self.store.acknowledge(value, GENERATION, 3, SNAPSHOT_ID)
        self.assertEqual(self.rows(), before)
        for status in ['unmapped', 'disabled', 'unavailable']:
            self.assert_unmarked(self.store.decorate(
                {'repository': None, 'items': [], 'status': status, 'stale': True, 'truncated': False}))

    def test_missing_tracking_does_not_require_database_access(self):
        with patch.object(self.journal, 'connect', side_effect=AssertionError('No database read')):
            self.assert_unmarked(self.store.decorate({'items': [{}]}))

    def test_unknown_generation_has_no_baseline_and_does_not_reset_old_generation(self):
        self.acknowledge()
        second = snapshot(2, generation='b' * 32)
        before = self.rows()
        result = self.store.decorate(second)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['seen_version'], 0)
        self.assertEqual(self.rows(), before)
        self.acknowledge(second)
        self.assertEqual(self.store.decorate(second)['seen_version'], 2)
        self.assertEqual(self.store.decorate(snapshot())['seen_version'], 3)
        self.assertEqual(len(self.rows()), 2)
        with self.assertRaises(ValueError):
            self.acknowledge(second, generation=GENERATION)

    def test_multiple_projects_owners_and_hosts_are_isolated(self):
        self.acknowledge()
        repositories = ['forge.example/example/other', 'forge.example/other/project',
                        'other.example/example/project']
        for repository in repositories:
            value = snapshot(5, repository=repository)
            self.assertEqual(self.store.decorate(value)['seen_version'], 0)
            self.acknowledge(value)
        self.assertEqual(self.store.decorate(snapshot())['seen_version'], 3)
        self.assertEqual(len(self.rows()), 4)

    def test_independent_journal_instances_share_state_across_restarts(self):
        other = self.other_store()
        self.assertIsNot(other.journal.lock, self.journal.lock)
        self.assertTrue(other.decorate(snapshot())['update_unseen'])
        self.acknowledge(store=other)
        self.assertFalse(self.store.decorate(snapshot())['update_unseen'])
        restarted = self.other_store()
        self.assertEqual(restarted.decorate(snapshot())['seen_version'], 3)
        self.assertEqual([path.name for path in self.root.iterdir()], ['journal.sqlite3'])

    def test_older_acknowledgment_cannot_regress_seen_version(self):
        self.acknowledge(snapshot(7))
        for version in [3, 6, 7, 3]:
            result = self.acknowledge(snapshot(version))
            self.assertEqual(result['seen_version'], 7)
            self.assertFalse(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], [])
        self.assertTrue(self.store.decorate(snapshot(8))['update_unseen'])

    def test_receipt_never_acknowledges_newer_update_via_older_data(self):
        older = snapshot(3)
        newer = snapshot(4, snapshot_id='b' * 64)
        for current, args in [(newer, (GENERATION, 3, SNAPSHOT_ID)),
                              (newer, (GENERATION, 3, newer['snapshot_id'])),
                              (newer, (GENERATION, 4, SNAPSHOT_ID)),
                              (older, (GENERATION, 4, SNAPSHOT_ID)),
                              (older, ('b' * 32, 3, SNAPSHOT_ID))]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.store.acknowledge(current, *args)
        self.assertEqual(self.rows(), [])
        self.acknowledge(older)
        self.assertTrue(self.store.decorate(newer)['update_unseen'])
        self.assertEqual(self.store.decorate(newer)['items'][0]['updated_fields'], ['ci'])

    def test_cross_instance_concurrent_old_and_new_receipts_keep_maximum(self):
        stores = [self.store, self.other_store(), self.other_store()]
        for top in range(4, 13):
            barrier = threading.Barrier(3)

            def acknowledge_at(index):
                barrier.wait(timeout=5)
                return self.acknowledge(snapshot(top - index), store=stores[index])

            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(acknowledge_at, range(3)))
            self.assertTrue(all(result['seen_version'] >= top - index
                                for index, result in enumerate(results)))
            self.assertEqual(self.store.decorate(snapshot(top))['seen_version'], top)
            self.assertFalse(stores[1].decorate(snapshot(top))['update_unseen'])
            self.assertTrue(stores[2].decorate(snapshot(top + 1))['update_unseen'])

    def test_concurrent_read_and_older_receipt_never_acknowledge_newer_version(self):
        other = self.other_store()
        for version in range(3, 12):
            older, newer = snapshot(version), snapshot(version + 1)
            barrier = threading.Barrier(2)

            def acknowledge_old():
                barrier.wait(timeout=5)
                return self.acknowledge(older, store=other)

            def decorate_new():
                barrier.wait(timeout=5)
                return self.store.decorate(newer)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                ack = pool.submit(acknowledge_old)
                decorated = pool.submit(decorate_new)
                ack.result(timeout=10)
                self.assertTrue(decorated.result(timeout=10)['update_unseen'])
            self.assertTrue(self.store.decorate(newer)['update_unseen'])
            self.assertEqual(self.rows()[0]['seen_version'], version)

    def test_stale_unavailable_and_truncated_can_show_markers_but_never_ack(self):
        self.acknowledge()
        cases = [dict(status='stale', stale=True), dict(status='unavailable', stale=True),
                 dict(status='unavailable'), dict(stale=True), dict(truncated=True),
                 dict(status='disabled'), dict(status='unmapped'), dict(status=None)]
        for changes in cases:
            value = snapshot(4)
            value.update(changes)
            before = self.rows()
            result = self.store.decorate(value)
            self.assertTrue(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], ['ci'])
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.acknowledge(value)
            self.assertEqual(self.rows(), before)
        for flag in ['status', 'stale', 'truncated', 'snapshot_id']:
            value = snapshot(4)
            del value[flag]
            with self.subTest(missing=flag), self.assertRaises(ValueError):
                self.store.acknowledge(value, GENERATION, 4, SNAPSHOT_ID)

    def test_first_version_and_marker_only_snapshot_are_supported(self):
        value = snapshot(1)
        value['items'][0]['field_versions'] = {'number': 1}
        result = self.store.decorate(value)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['items'][0]['updated_fields'], ['number'])
        self.assertEqual(self.acknowledge(value)['seen_version'], 1)
        marker_only = snapshot(2)
        del marker_only['items'][0]['field_versions']
        del marker_only['snapshot_id']
        result = self.store.decorate(marker_only)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['items'][0]['updated_fields'], [])
        with self.assertRaises(ValueError):
            self.store.acknowledge(marker_only, GENERATION, 2, SNAPSHOT_ID)
        self.assertEqual(self.rows()[0]['seen_version'], 1)

    def test_maximum_safe_integer_is_exact_and_supported(self):
        value = snapshot(9007199254740991)
        value['items'][0]['field_versions'] = {'p0': 9007199254740991}
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        result = self.acknowledge(value)
        self.assertEqual(result['seen_version'], 9007199254740991)
        self.assertIs(type(result['seen_version']), int)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(self.rows()[0]['seen_version'], 9007199254740991)

    def test_invalid_tracking_generations_versions_and_fields_fail_closed(self):
        invalid = []
        for marker in [None, True, 1, '', [], {}, {'generation': GENERATION}, {'version': 3},
                       {'generation': GENERATION, 'version': 3, 'extra': 'rejected'}]:
            invalid.append(dict(snapshot(), change_tracking=marker))
        bad_hex = [None, True, 1, [], {}, '', 'A' * 32, 'g' * 32, 'a' * 31,
                   'a' * 33, 'a' * 32 + '\n', '../generation']
        for generation in bad_hex:
            value = snapshot()
            value['change_tracking']['generation'] = generation
            invalid.append(value)
        bad_versions = [None, True, False, '3', 3.0, [], {}, 0, -1, 9007199254740992,
                        10 ** 100, float('nan'), float('inf')]
        for version in bad_versions:
            value = snapshot()
            value['change_tracking']['version'] = version
            invalid.append(value)
        for versions in [None, True, 3, '', [], {'head_sha': 1}, {'url': 1},
                         {'review_tooltip': 2}, {1: 1}, {'title': 4},
                         *[{'title': version} for version in bad_versions]]:
            value = snapshot()
            value['items'][0]['field_versions'] = versions
            invalid.append(value)
        value = snapshot()
        del value['change_tracking']
        invalid.append(value)  # Orphaned field versions are not legacy metadata.
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.store.decorate(value)
                with self.assertRaises(ValueError):
                    self.store.acknowledge(value, GENERATION, 3, SNAPSHOT_ID)
        self.assertEqual(self.rows(), [])

    def test_invalid_snapshot_shapes_repository_ids_and_boolean_flags(self):
        invalid = [None, True, 1, '', [], {}, {'items': None}, {'items': {}}, {'items': [None]},
                   {'items': [[]]}, {'items': ['not a row']}]
        for repository in [None, True, 1, [], {}, '', '/absolute/path', 'owner/repo',
                           'https://forge.example/example/project', 'Forge.example/example/project',
                           'forge.example/Example/project', 'forge.example/../project',
                           'forge.example/example/.', '-host/example/project',
                           'forge..example/example/project', 'host-/example/project',
                           'forge.example/example/project\n', 'a' * 64 + '/example/project']:
            invalid.append(dict(snapshot(), repository=repository))
        for snapshot_id in [None, True, 1, [], {}, '', 'a' * 63, 'a' * 65, 'A' * 64,
                            'g' * 64, 'a' * 64 + '\n']:
            invalid.append(dict(snapshot(), snapshot_id=snapshot_id))
        for flag in ['stale', 'truncated']:
            for value in [None, 0, 1, 'false', [], {}]:
                invalid.append(dict(snapshot(), **{flag: value}))
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.store.decorate(value)
                with self.assertRaises(ValueError):
                    self.store.acknowledge(value, GENERATION, 3, SNAPSHOT_ID)
        self.assertEqual(self.rows(), [])

    def test_invalid_receipt_parameters_never_write(self):
        arguments = []
        for generation in [None, True, 1, [], {}, '', 'A' * 32, 'g' * 32, 'a' * 31,
                           'a' * 33, 'a' * 32 + '\n']:
            arguments.append(dict(generation=generation))
        for version in [None, True, False, 3.0, '3', [], {}, 0, -1, 9007199254740992]:
            arguments.append(dict(version=version))
        for snapshot_id in [None, True, 1, [], {}, '', 'a' * 63, 'a' * 65,
                            'A' * 64, 'g' * 64, 'a' * 64 + '\n']:
            arguments.append(dict(snapshot_id=snapshot_id))
        for changes in arguments:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.acknowledge(**changes)
        self.assertEqual(self.rows(), [])

    def test_invalid_later_item_prevents_any_acknowledgment(self):
        value = snapshot()
        value['items'].append({'number': 43, 'field_versions': {'title': True}})
        with self.assertRaises(ValueError):
            self.acknowledge(value)
        self.assertEqual(self.rows(), [])

    def test_old_generations_pruned_only_after_ack_and_only_for_this_repo(self):
        unrelated = snapshot(repository='other.example/example/project')
        self.acknowledge(unrelated)
        for index in range(16):
            self.acknowledge(snapshot(generation=format(index, '032x')))
        before = self.rows()
        unknown = snapshot(generation='f' * 32)
        for unused in range(3):
            self.assertEqual(self.store.decorate(unknown)['seen_version'], 0)
        with self.assertRaises(ValueError):
            self.acknowledge(unknown, version=4)
        self.assertEqual(self.rows(), before)
        self.acknowledge(unknown)
        rows = [row for row in self.rows() if row['repository'] == REPO]
        self.assertEqual(len(rows), 16)
        self.assertNotIn('0' * 32, [row['generation'] for row in rows])
        self.assertIn('f' * 32, [row['generation'] for row in rows])
        self.assertEqual(self.store.decorate(unrelated)['seen_version'], 3)
        # Pruned/reset generations return conservatively unseen, never inherited.
        self.assertEqual(self.store.decorate(snapshot(generation='0' * 32))['seen_version'], 0)
        self.assertTrue(self.store.decorate(snapshot(generation='0' * 32))['update_unseen'])

    def test_ordinary_decoration_does_not_write_receipts(self):
        self.acknowledge()
        with contextlib.closing(self.journal.connect()) as db, db:
            for operation in ['INSERT', 'UPDATE', 'DELETE']:
                db.execute('CREATE TRIGGER forbid_' + operation + ' BEFORE ' + operation +
                           " ON connector_views BEGIN SELECT RAISE(ABORT, 'unexpected row write'); END")
        before = self.rows()
        for value in [snapshot(), snapshot(4), snapshot(generation='b' * 32)]:
            self.store.decorate(value)
        self.other_store().decorate(snapshot(5))
        self.assertEqual(self.rows(), before)

    def test_persisted_rows_contain_no_raw_pr_values_or_snapshot_tokens(self):
        value = snapshot()
        value['items'][0]['title'] = 'Do not persist this synthetic PR title'
        value['items'][0]['review_tooltip'] = 'Do not persist this synthetic tooltip'
        self.acknowledge(value)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {'repository', 'generation', 'seen_version', 'ack_order'})
        self.assertEqual(rows[0]['repository'], REPO)
        self.assertEqual(rows[0]['generation'], GENERATION)
        self.assertEqual(rows[0]['seen_version'], 3)
        for forbidden in [value['items'][0]['title'], value['items'][0]['review_tooltip'],
                          SNAPSHOT_ID, 'example-user']:
            self.assertNotIn(forbidden, repr(rows))

    def test_connection_errors_are_path_free_storage_failures(self):
        for error in [sqlite3.OperationalError('/private/synthetic/database.sqlite3'),
                      OSError('/private/synthetic/database.sqlite3')]:
            with patch.object(self.journal, 'connect', side_effect=error):
                for operation in [lambda: views.Store(self.journal),
                                  lambda: self.store.decorate(snapshot()), self.acknowledge]:
                    with self.assertRaises(views.StorageUnavailable) as caught:
                        operation()
                    self.assertEqual(str(caught.exception), 'PR view storage is unavailable')
                    self.assertIsNone(caught.exception.__cause__)
                    self.assertTrue(caught.exception.__suppress_context__)
        self.assertEqual(self.rows(), [])

    def test_sql_read_and_write_errors_are_path_free_and_transaction_rolls_back(self):
        for index in range(16):
            self.acknowledge(snapshot(generation=format(index, '032x')))
        before = self.rows()
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON connector_views "
                       "BEGIN SELECT RAISE(ABORT, '/private/synthetic/database.sqlite3'); END")
        # A failed prune after an INSERT must roll back the new receipt too.
        with self.assertRaises(views.StorageUnavailable) as caught:
            self.acknowledge(snapshot(4))
        self.assertEqual(str(caught.exception), 'PR view storage is unavailable')
        self.assertEqual(self.rows(), before)
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TRIGGER fail_delete')
        self.assertEqual(self.acknowledge(snapshot(4))['seen_version'], 4)
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TABLE connector_views')
        with self.assertRaises(views.StorageUnavailable) as caught:
            self.store.decorate(snapshot())
        self.assertEqual(str(caught.exception), 'PR view storage is unavailable')


if __name__ == '__main__':
    unittest.main()
