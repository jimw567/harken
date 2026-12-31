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
          'ci', 'merge', 'created', 'updated', 'p0')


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
        self.tmp = tempfile.TemporaryDirectory(prefix='connector-actions-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root)
        self.store = views.Store(self.journal)

    def test_drafts_neither_alert_nor_acknowledge(self):
        for metadata in [{}, {'field_versions': {'ci': 3}, 'attention_fields': ['ci']}]:
            value = snapshot()
            value['items'] = [dict(number=42, state='DRAFT', **metadata)]
            shown = self.store.decorate(value)
            self.assertFalse(shown['update_unseen'])
            self.assertEqual(shown['items'][0]['updated_fields'], [])
            with self.assertRaises(ValueError):
                self.acknowledge(value)
            value['items'].append(snapshot()['items'][0] | {'number': 43})
            self.assertTrue(self.store.decorate(value)['update_unseen'])

    def other_store(self):
        return views.Store(Journal(self.root))

    def acknowledge(self, value=None, store=None, **changes):
        value = snapshot() if value is None else value
        marker = value['change_tracking']
        arguments = dict(generation=marker['generation'], version=marker['version'],
                         snapshot_id=value['snapshot_id'], number=42)
        arguments.update(changes)
        return (store or self.store).acknowledge_action(value, **arguments)

    def rows(self, table='connector_actions'):
        self.assertIn(table, ('connector_views', 'connector_actions'))
        with contextlib.closing(self.journal.connect()) as db:
            return [dict(row) for row in db.execute(
                'SELECT * FROM ' + table + ' ORDER BY repository,generation' +
                (',number' if table == 'connector_actions' else ''))]

    def baseline(self, version=3, generation=GENERATION, repository=REPO):
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('INSERT INTO connector_views VALUES (?,?,?,?)',
                       (repository, generation, version, 1))

    def assert_unmarked(self, value):
        self.assertEqual(value['ack_policy'], 'action')
        self.assertIs(value['update_unseen'], False)
        self.assertIs(type(value['seen_version']), int)
        self.assertEqual(value['seen_version'], 0)
        for item in value['items']:
            self.assertEqual(item['handled_version'], 0)
            self.assertEqual(item['updated_fields'], [])

    def test_first_snapshot_is_unhandled_and_display_never_writes(self):
        value = snapshot()
        result = self.store.decorate(value)
        self.assertEqual(result['ack_policy'], 'action')
        self.assertIs(result['update_unseen'], True)
        self.assertIs(type(result['seen_version']), int)
        self.assertEqual(result['seen_version'], 0)
        self.assertEqual(result['items'][0]['handled_version'], 0)
        self.assertEqual(result['items'][0]['updated_fields'], ['number', 'title', 'ci'])
        self.assertEqual(set(result), set(value) | {'ack_policy', 'update_unseen', 'seen_version'})
        self.assertEqual(set(result['items'][0]),
                         set(value['items'][0]) | {'handled_version', 'updated_fields'})
        for unused in range(3):
            self.assertEqual(self.store.decorate(value), result)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.rows('connector_views'), [])

    def test_waiting_attention_filters_alerts_without_acknowledging_history(self):
        value = snapshot()
        item = value['items'][0]
        item['attention_fields'] = []
        original = copy.deepcopy(value)
        for store in (self.store, self.other_store()):
            result = store.decorate(value)
            self.assertFalse(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], ['number', 'title', 'ci'])
            self.assertEqual(result['items'][0]['handled_version'], 0)
            result['items'][0]['attention_fields'].append('review')
        self.assertEqual(value, original)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.rows('connector_views'), [])
        item['attention_fields'] = ['review']
        item['field_versions']['review'] = 3
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        self.assertFalse(self.acknowledge(value)['update_unseen'])
        value['change_tracking']['version'] = 4
        item['attention_fields'] = []
        item['field_versions']['review'] = 4
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        self.assertEqual(self.rows()[0]['handled_version'], 3)
        value['change_tracking']['version'] = 5
        item['attention_fields'] = ['review']
        item['field_versions']['review'] = 5
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        self.assertEqual(self.rows()[0]['handled_version'], 3)

    def test_attention_applies_only_to_unhandled_selected_fields_and_shared_summary(self):
        value = snapshot()
        value['items'][0]['attention_fields'] = ['my_review']
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        value['items'][0]['attention_fields'] = ['ci']
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        other = copy.deepcopy(value['items'][0])
        other.update(number=43, attention_fields=[])
        value['items'].append(other)
        self.assertFalse(self.acknowledge(value)['update_unseen'])
        del other['attention_fields']
        self.assertTrue(self.store.decorate(value)['update_unseen'], 'Unknown producer keeps legacy behavior')
        self.assertEqual(self.store.decorate(value)['items'][1]['handled_version'], 0)

    def test_attention_without_field_versions_is_conservative_and_invalid_data_rejects(self):
        value = snapshot()
        item = value['items'][0]
        del item['field_versions']
        item['attention_fields'] = ['review']
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        item['attention_fields'] = []
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        for fields in (None, True, {}, 'ci', ['title'], ['ci', 'ci'], [False], [[]], ['ci'] * 4):
            item['attention_fields'] = fields
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.store.decorate(value)

    def test_merge_attention_and_versions_use_shared_per_pr_action_watermarks(self):
        value = snapshot()
        item = value['items'][0]
        item.update(field_versions={'merge':3}, attention_fields=['merge'])
        original = copy.deepcopy(value)
        for store in (self.store, self.other_store()):
            result = store.decorate(value)
            self.assertTrue(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], ['merge'])
            self.assertEqual(result['items'][0]['handled_version'], 0)
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.acknowledge(value)['update_unseen'])
        self.assertFalse(self.other_store().decorate(value)['update_unseen'])
        self.assertEqual(value, original)
        # A metadata/value change without a producer version is not a new update.
        item['merge_status'] = {'state':'CONFLICTING'}
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        value['change_tracking']['version'] = 4
        item['field_versions']['merge'] = 4
        self.assertTrue(self.other_store().decorate(value)['update_unseen'])
        self.assertEqual(self.rows()[0]['handled_version'], 3)
        item['attention_fields'] = []
        result = self.store.decorate(value)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(result['items'][0]['updated_fields'], ['merge'])
        item['attention_fields'] = ['review', 'my_review', 'ci', 'merge']
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        result = self.acknowledge(value)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(result['items'][0]['updated_fields'], [])
        self.assertEqual(self.rows()[0]['handled_version'], 4)

    def test_merge_versions_without_attention_keep_legacy_policy(self):
        value = snapshot()
        item = value['items'][0]
        item['field_versions'] = {'merge':3}
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        self.assertFalse(self.acknowledge(value)['update_unseen'])
        value['change_tracking']['version'] = 4
        item['field_versions']['merge'] = 4
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        for version in (True, None, 0, -1, 5, 4.0, '4', [], {}):
            item['field_versions']['merge'] = version
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.store.decorate(value)

    def test_exact_action_and_item_copies_never_mutate_producer(self):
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
        self.assertEqual(acknowledged['ack_policy'], 'action')
        self.assertEqual(acknowledged['seen_version'], 0)
        self.assertEqual(acknowledged['items'][0]['handled_version'], 3)
        self.assertEqual(acknowledged['items'][0]['updated_fields'], [])
        self.assertIsNot(acknowledged['items'][0], value['items'][0])
        self.assertEqual(self.store.decorate(value), acknowledged)
        self.assertEqual(value, original)

    def test_migration_uses_old_baseline_without_modifying_it(self):
        self.baseline()
        old_rows = self.rows('connector_views')
        self.assertFalse(self.other_store().decorate(snapshot())['update_unseen'])
        value = snapshot(5)
        value['items'].append({'number': 43, 'field_versions': {'title': 4}})
        initial = self.store.decorate(value)
        self.assertEqual(initial['seen_version'], 3)
        self.assertEqual([item['handled_version'] for item in initial['items']], [3, 3])
        self.assertEqual([item['updated_fields'] for item in initial['items']], [['ci'], ['title']])
        result = self.acknowledge(value)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['seen_version'], 3)
        self.assertEqual([item['handled_version'] for item in result['items']], [5, 3])
        self.assertEqual(self.rows('connector_views'), old_rows)
        # An older action cannot lower an existing migration baseline.
        self.assertEqual(self.acknowledge(snapshot(2))['items'][0]['handled_version'], 5)
        self.assertEqual(self.rows('connector_views'), old_rows)

    def test_old_schema_migration_preserves_baseline_above_action_version(self):
        self.baseline(version=7)
        old_rows = self.rows('connector_views')
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TABLE connector_actions')
        migrated = self.other_store()
        result = self.acknowledge(snapshot(3), store=migrated)
        self.assertEqual(result['seen_version'], 7)
        self.assertEqual(result['items'][0]['handled_version'], 7)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(self.rows()[0]['handled_version'], 3)
        self.assertEqual(self.rows('connector_views'), old_rows)
        self.assertFalse(migrated.decorate(snapshot(7))['update_unseen'])
        self.assertTrue(migrated.decorate(snapshot(8))['update_unseen'])

    def test_view_acknowledgment_is_retired_and_never_touches_database(self):
        self.baseline()
        self.acknowledge()
        before = (self.rows(), self.rows('connector_views'))
        with patch.object(self.journal, 'connect', side_effect=AssertionError('No storage access')):
            for value in [snapshot(), None, {}, {'items': []}]:
                with self.assertRaisesRegex(ValueError, 'retired'):
                    self.store.acknowledge(value, GENERATION, 3, SNAPSHOT_ID)
        self.assertEqual((self.rows(), self.rows('connector_views')), before)

    def test_multiple_pr_actions_are_isolated_including_on_new_rows(self):
        value = snapshot(8)
        value['items'].extend([{'number': 43, 'field_versions': {'ci': 3, 'p0': 8}},
                               {'number': 44, 'field_versions': {'title': 1}}])
        first = self.acknowledge(value)
        self.assertTrue(first['update_unseen'])
        self.assertEqual([item['handled_version'] for item in first['items']], [8, 0, 0])
        self.assertEqual([item['updated_fields'] for item in first['items']],
                         [[], ['ci', 'p0'], ['title']])
        second = self.acknowledge(value, number=43)
        self.assertTrue(second['update_unseen'])
        self.assertEqual([item['handled_version'] for item in second['items']], [8, 8, 0])
        third = self.acknowledge(value, number=44)
        self.assertFalse(third['update_unseen'])
        self.assertEqual([item['handled_version'] for item in third['items']], [8, 8, 8])
        value['items'].append({'number': 45, 'field_versions': {'title': 1}})
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        self.assertEqual(self.store.decorate(value)['items'][3]['handled_version'], 0)

    def test_reexport_id_and_values_never_reset_or_infer_change_versions(self):
        self.acknowledge()
        value = snapshot(snapshot_id='b' * 64)
        value['updated_at'] = '2026-01-02T00:00:00Z'
        value['items'][0].update(title='Another producer value', ci='passed')
        result = self.store.decorate(value)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(result['items'][0]['handled_version'], 3)
        self.assertEqual(result['items'][0]['updated_fields'], [])
        with self.assertRaises(ValueError):
            self.acknowledge(value, snapshot_id=SNAPSHOT_ID)
        self.assertFalse(self.acknowledge(value)['update_unseen'])

    def test_changed_back_and_removed_then_readded_prs_keep_receipts(self):
        original = snapshot()
        self.acknowledge(original)
        changed = snapshot(4, snapshot_id='b' * 64)
        changed['items'][0]['title'] = 'Temporary producer value'
        changed['items'][0]['field_versions']['title'] = 4
        restored = snapshot(5, snapshot_id='c' * 64)
        restored['items'][0]['field_versions']['title'] = 5
        self.assertEqual(restored['items'][0]['title'], original['items'][0]['title'])
        for value in [changed, restored]:
            self.assertEqual(self.store.decorate(value)['items'][0]['updated_fields'], ['title', 'ci'])
        self.acknowledge(restored)
        without_target = snapshot(6)
        without_target['items'] = [{'number': 43, 'field_versions': {'title': 6}}]
        self.acknowledge(without_target, number=43)
        self.assertEqual(len(self.rows()), 2)
        readded = snapshot(7)
        readded['items'][0]['field_versions'] = restored['items'][0]['field_versions']
        self.assertFalse(self.store.decorate(readded)['update_unseen'])
        self.assertEqual(self.store.decorate(readded)['items'][0]['handled_version'], 5)
        readded['items'][0]['field_versions']['ci'] = 7
        self.assertEqual(self.store.decorate(readded)['items'][0]['updated_fields'], ['ci'])

    def test_only_fields_newer_than_each_pr_handled_watermark_are_marked(self):
        self.acknowledge()
        value = snapshot(8)
        value['items'][0]['field_versions'] = dict(zip(FIELDS, [1, 2, 3, 4, 5, 3, 7, 8, 6, 1, 4, 8]))
        value['items'].append({'number': 43, 'field_versions': {'ci': 3, 'p0': 8}})
        value['items'].append({'number': 44, 'field_versions': {}})
        value['items'].append({'number': 45})
        result = self.store.decorate(value)
        self.assertEqual(result['items'][0]['updated_fields'],
                         ['base', 'state', 'my_review', 'ci', 'merge', 'updated', 'p0'])
        self.assertEqual(result['items'][1]['updated_fields'], ['ci', 'p0'])
        self.assertEqual(result['items'][2]['updated_fields'], [])
        self.assertEqual(result['items'][3]['updated_fields'], [])
        self.assertTrue(result['update_unseen'])
        self.assertEqual(self.rows()[0]['handled_version'], 3)

    def test_header_uses_current_item_field_versions_not_global_top(self):
        self.acknowledge()
        value = snapshot(20)
        value['items'][0]['field_versions'] = {'title': 2, 'ci': 3}
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        value['items'][0]['field_versions'] = {}
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        del value['items'][0]['field_versions']
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        self.assertFalse(self.acknowledge(value)['update_unseen'])

    def test_empty_snapshot_has_no_sticky_header_or_action_target(self):
        self.acknowledge()
        before = self.rows()
        for generation in [GENERATION, 'b' * 32]:
            value = snapshot(4, generation=generation)
            value['items'] = []
            result = self.store.decorate(value)
            self.assertFalse(result['update_unseen'])
            self.assertEqual(result['items'], [])
            with self.assertRaises(ValueError):
                self.acknowledge(value)
        self.assertEqual(self.rows(), before)

    def test_missing_tracking_keeps_legacy_snapshots_unmarked(self):
        self.acknowledge()
        value = snapshot()
        del value['change_tracking']
        del value['items'][0]['field_versions']
        value.update(update_unseen=True, seen_version=999, ack_policy='view')
        value['items'][0].update(updated_fields=['title'], handled_version=999)
        before = self.rows()
        self.assert_unmarked(self.store.decorate(value))
        with self.assertRaises(ValueError):
            self.store.acknowledge_action(value, GENERATION, 3, SNAPSHOT_ID, 42)
        self.assertEqual(self.rows(), before)
        for status in ['unmapped', 'disabled', 'unavailable']:
            self.assert_unmarked(self.store.decorate(
                {'repository': None, 'items': [], 'status': status, 'stale': True, 'truncated': False}))

    def test_missing_tracking_does_not_require_database_or_pr_numbers(self):
        with patch.object(self.journal, 'connect', side_effect=AssertionError('No database read')):
            self.assert_unmarked(self.store.decorate({'items': [{}, {'number': []}]}))

    def test_generations_projects_owners_and_hosts_have_independent_baselines(self):
        self.baseline()
        self.acknowledge()
        before = self.rows()
        second = snapshot(2, generation='b' * 32)
        self.assertEqual(self.store.decorate(second)['items'][0]['handled_version'], 0)
        self.assertEqual(self.rows(), before)
        self.acknowledge(second)
        repositories = ['forge.example/example/other', 'forge.example/other/project',
                        'other.example/example/project']
        for repository in repositories:
            value = snapshot(5, repository=repository)
            self.assertEqual(self.store.decorate(value)['items'][0]['handled_version'], 0)
            self.acknowledge(value)
        self.assertEqual(self.store.decorate(snapshot())['items'][0]['handled_version'], 3)
        self.assertEqual(self.store.decorate(second)['items'][0]['handled_version'], 2)
        self.assertEqual(len(self.rows()), 5)
        with self.assertRaises(ValueError):
            self.acknowledge(second, generation=GENERATION)

    def test_independent_instances_share_state_across_restarts(self):
        other = self.other_store()
        self.assertIsNot(other.journal.lock, self.journal.lock)
        self.assertTrue(other.decorate(snapshot())['update_unseen'])
        self.acknowledge(store=other)
        self.assertFalse(self.store.decorate(snapshot())['update_unseen'])
        self.assertEqual(self.other_store().decorate(snapshot())['items'][0]['handled_version'], 3)
        self.assertEqual([path.name for path in self.root.iterdir()], ['journal.sqlite3'])

    def test_older_action_cannot_regress_per_pr_handled_version(self):
        self.acknowledge(snapshot(7))
        for version in [3, 6, 7, 3]:
            result = self.acknowledge(snapshot(version))
            self.assertEqual(result['items'][0]['handled_version'], 7)
            self.assertFalse(result['update_unseen'])
            self.assertEqual(result['items'][0]['updated_fields'], [])
        self.assertTrue(self.store.decorate(snapshot(8))['update_unseen'])

    def test_snapshot_or_head_race_requires_exact_current_version_and_id(self):
        older = snapshot(3)
        newer = snapshot(4, snapshot_id='b' * 64)
        for current, args in [(newer, (GENERATION, 3, SNAPSHOT_ID)),
                              (newer, (GENERATION, 3, newer['snapshot_id'])),
                              (newer, (GENERATION, 4, SNAPSHOT_ID)),
                              (older, (GENERATION, 4, SNAPSHOT_ID)),
                              (older, ('b' * 32, 3, SNAPSHOT_ID))]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.store.acknowledge_action(current, *args, 42)
        self.assertEqual(self.rows(), [])
        self.acknowledge(older)
        self.assertEqual(self.store.decorate(newer)['items'][0]['updated_fields'], ['ci'])
        same_version_new_head = snapshot(snapshot_id='c' * 64)
        with self.assertRaises(ValueError):
            self.acknowledge(same_version_new_head, snapshot_id=SNAPSHOT_ID)

    def test_cross_instance_concurrent_same_pr_actions_keep_maximum(self):
        stores = [self.store, self.other_store(), self.other_store()]
        for top in range(4, 13):
            barrier = threading.Barrier(3)

            def acknowledge_at(index):
                barrier.wait(timeout=5)
                return self.acknowledge(snapshot(top - index), store=stores[index])

            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(acknowledge_at, range(3)))
            self.assertTrue(all(result['items'][0]['handled_version'] >= top - index
                                for index, result in enumerate(results)))
            self.assertEqual(self.store.decorate(snapshot(top))['items'][0]['handled_version'], top)
            self.assertFalse(stores[1].decorate(snapshot(top))['update_unseen'])
            self.assertTrue(stores[2].decorate(snapshot(top + 1))['update_unseen'])

    def test_cross_instance_concurrent_distinct_pr_actions_are_not_lost(self):
        stores = [self.store, self.other_store(), self.other_store()]
        value = snapshot(7)
        value['items'].extend([{'number': 43, 'field_versions': {'title': 6}},
                               {'number': 44, 'field_versions': {'ci': 7}}])
        barrier = threading.Barrier(3)

        def acknowledge_at(index):
            barrier.wait(timeout=5)
            return self.acknowledge(value, store=stores[index], number=42 + index)

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(acknowledge_at, range(3)))
        self.assertFalse(self.store.decorate(value)['update_unseen'])
        self.assertEqual([row['handled_version'] for row in self.rows()], [7, 7, 7])

    def test_concurrent_display_and_older_action_never_clear_newer_version(self):
        other = self.other_store()
        for version in range(3, 10):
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
            self.assertEqual(self.rows()[0]['handled_version'], version)

    def test_stale_unavailable_truncated_or_incomplete_never_acknowledge(self):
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
                self.store.acknowledge_action(value, GENERATION, 4, SNAPSHOT_ID, 42)

    def test_first_version_and_marker_only_snapshot_are_supported(self):
        value = snapshot(1)
        value['items'][0]['field_versions'] = {'number': 1}
        self.assertEqual(self.store.decorate(value)['items'][0]['updated_fields'], ['number'])
        self.assertEqual(self.acknowledge(value)['items'][0]['handled_version'], 1)
        marker_only = snapshot(2)
        del marker_only['items'][0]['field_versions']
        del marker_only['snapshot_id']
        result = self.store.decorate(marker_only)
        self.assertTrue(result['update_unseen'])
        self.assertEqual(result['items'][0]['updated_fields'], [])
        with self.assertRaises(ValueError):
            self.store.acknowledge_action(marker_only, GENERATION, 2, SNAPSHOT_ID, 42)
        self.assertEqual(self.rows()[0]['handled_version'], 1)

    def test_maximum_safe_version_and_large_pr_number_are_exact(self):
        value = snapshot(9007199254740991)
        value['items'][0].update(number=9999999999, field_versions={'p0': 9007199254740991})
        self.assertTrue(self.store.decorate(value)['update_unseen'])
        result = self.acknowledge(value, number=9999999999)
        self.assertEqual(result['items'][0]['handled_version'], 9007199254740991)
        self.assertIs(type(result['items'][0]['handled_version']), int)
        self.assertFalse(result['update_unseen'])
        self.assertEqual(self.rows()[0]['number'], 9999999999)

    def test_invalid_tracking_generations_versions_and_fields_fail_closed(self):
        invalid = []
        for marker in [None, True, 1, '', [], {}, {'generation': GENERATION}, {'version': 3},
                       {'generation': GENERATION, 'version': 3, 'extra': 'rejected'},
                       {'__proto__': {'generation': GENERATION, 'version': 3}}]:
            invalid.append(dict(snapshot(), change_tracking=marker))
        bad_hex = [None, True, 1, [], {}, '', 'A' * 32, 'g' * 32, 'a' * 31,
                   'a' * 33, 'a' * 32 + '\n', '../generation', '__proto__']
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
                         {'review_tooltip': 2}, {'__proto__': 1}, {'constructor': 1},
                         {'prototype': 1}, {1: 1}, {'title': 4},
                         *[{'title': version} for version in bad_versions]]:
            value = snapshot()
            value['items'][0]['field_versions'] = versions
            invalid.append(value)
        value = snapshot()
        del value['change_tracking']
        invalid.append(value)
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.store.decorate(value)
                with self.assertRaises(ValueError):
                    self.store.acknowledge_action(value, GENERATION, 3, SNAPSHOT_ID, 42)
        self.assertEqual(self.rows(), [])

    def test_tracking_requires_strict_unique_current_pr_numbers(self):
        invalid = [None, True, False, '42', 42.0, [], {}, 0, -1, 10000000000,
                   9007199254740991, '__proto__', 'constructor', 'prototype']
        for number in invalid:
            value = snapshot()
            value['items'][0]['number'] = number
            with self.subTest(number=number):
                with self.assertRaises(ValueError):
                    self.store.decorate(value)
                with self.assertRaises(ValueError):
                    self.acknowledge(value)
                with self.assertRaises(ValueError):
                    self.acknowledge(number=number)
        value = snapshot()
        del value['items'][0]['number']
        duplicate = snapshot()
        duplicate['items'].append({'number': 42})
        for value in [value, duplicate]:
            with self.assertRaises(ValueError):
                self.store.decorate(value)
            with self.assertRaises(ValueError):
                self.acknowledge(value)
        with self.assertRaises(ValueError):
            self.acknowledge(number=43)
        self.assertEqual(self.rows(), [])

    def test_invalid_snapshot_shapes_repository_ids_and_boolean_flags(self):
        invalid = [None, True, 1, '', [], {}, {'items': None}, {'items': {}}, {'items': [None]},
                   {'items': [[]]}, {'items': ['not a row']},
                   {'items': [{'__proto__': {'number': 42}}],
                    'repository': REPO, 'change_tracking': {'generation': GENERATION, 'version': 3}}]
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
                    self.store.acknowledge_action(value, GENERATION, 3, SNAPSHOT_ID, 42)
        self.assertEqual(self.rows(), [])

    def test_invalid_action_parameters_never_write(self):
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

    def test_invalid_later_item_prevents_any_action_acknowledgment(self):
        value = snapshot()
        value['items'].append({'number': 43, 'field_versions': {'title': True}})
        with self.assertRaises(ValueError):
            self.acknowledge(value)
        self.assertEqual(self.rows(), [])

    def test_prune_counts_generations_not_prs_and_never_changes_old_baselines(self):
        self.baseline(generation='0' * 32)
        old_rows = self.rows('connector_views')
        unrelated = snapshot(repository='other.example/example/project')
        self.acknowledge(unrelated)
        for index in range(16):
            value = snapshot(generation=format(index, '032x'))
            value['items'].append({'number': 43, 'field_versions': {'title': 3}})
            self.acknowledge(value)
            self.acknowledge(value, number=43)
        before = self.rows()
        unknown = snapshot(generation='f' * 32)
        for unused in range(3):
            self.assertEqual(self.store.decorate(unknown)['items'][0]['handled_version'], 0)
        with self.assertRaises(ValueError):
            self.acknowledge(unknown, version=4)
        self.assertEqual(self.rows(), before)
        self.acknowledge(unknown)
        rows = [row for row in self.rows() if row['repository'] == REPO]
        self.assertEqual(len(rows), 31)
        self.assertEqual(len({row['generation'] for row in rows}), 16)
        self.assertNotIn('0' * 32, [row['generation'] for row in rows])
        self.assertIn('f' * 32, [row['generation'] for row in rows])
        self.assertFalse(self.store.decorate(unrelated)['update_unseen'])
        self.assertEqual(self.rows('connector_views'), old_rows)
        # A legacy baseline remains usable even after its action generation is pruned.
        self.assertFalse(self.store.decorate(snapshot(generation='0' * 32))['update_unseen'])

    def test_decoration_and_actions_never_modify_legacy_rows(self):
        self.baseline()
        self.acknowledge()
        before = (self.rows(), self.rows('connector_views'))
        with contextlib.closing(self.journal.connect()) as db, db:
            for table in ['connector_views', 'connector_actions']:
                for operation in ['INSERT', 'UPDATE', 'DELETE']:
                    db.execute('CREATE TRIGGER forbid_' + table + operation + ' BEFORE ' + operation +
                               ' ON ' + table + " BEGIN SELECT RAISE(ABORT, 'unexpected row write'); END")
        for value in [snapshot(), snapshot(4), snapshot(generation='b' * 32)]:
            self.store.decorate(value)
        self.other_store().decorate(snapshot(5))
        self.assertEqual((self.rows(), self.rows('connector_views')), before)
        with contextlib.closing(self.journal.connect()) as db, db:
            for operation in ['INSERT', 'UPDATE', 'DELETE']:
                db.execute('DROP TRIGGER forbid_connector_actions' + operation)
        self.acknowledge(snapshot(5))
        self.assertEqual(self.rows('connector_views'), before[1])

    def test_persisted_rows_contain_no_raw_pr_values_or_snapshot_tokens(self):
        value = snapshot()
        value['items'][0]['title'] = 'Do not persist this synthetic PR title'
        value['items'][0]['review_tooltip'] = 'Do not persist this synthetic tooltip'
        self.acknowledge(value)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]),
                         {'repository', 'generation', 'number', 'handled_version', 'ack_order'})
        self.assertEqual(rows[0]['repository'], REPO)
        self.assertEqual(rows[0]['generation'], GENERATION)
        self.assertEqual(rows[0]['handled_version'], 3)
        for forbidden in [value['items'][0]['title'], value['items'][0]['review_tooltip'],
                          SNAPSHOT_ID, 'example-user']:
            self.assertNotIn(forbidden, repr(rows))
        self.assertEqual(self.rows('connector_views'), [])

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

    def test_sql_read_write_errors_are_path_free_and_failed_prune_rolls_back(self):
        for index in range(16):
            self.acknowledge(snapshot(generation=format(index, '032x')))
        before = self.rows()
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON connector_actions "
                       "BEGIN SELECT RAISE(ABORT, '/private/synthetic/database.sqlite3'); END")
        with self.assertRaises(views.StorageUnavailable) as caught:
            self.acknowledge(snapshot(4))
        self.assertEqual(str(caught.exception), 'PR view storage is unavailable')
        self.assertEqual(self.rows(), before)
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TRIGGER fail_delete')
        self.assertEqual(self.acknowledge(snapshot(4))['items'][0]['handled_version'], 4)
        with contextlib.closing(self.journal.connect()) as db, db:
            db.execute('DROP TABLE connector_actions')
        with self.assertRaises(views.StorageUnavailable) as caught:
            self.store.decorate(snapshot())
        self.assertEqual(str(caught.exception), 'PR view storage is unavailable')


if __name__ == '__main__':
    unittest.main()
