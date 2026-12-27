"""Synthetic badge keys and private SQLite only; no live sessions."""
import concurrent.futures
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

_spec = importlib.util.spec_from_file_location('test_colors', Path(__file__).resolve().parents[1] / 'project_colors.py')
colors = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(colors)


class Journal:
    def __init__(self, path):
        self.path, self.lock = path, threading.RLock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db


class ColorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'journal.sqlite3'
        self.journal = Journal(self.path)
        self.store = colors.Store(self.journal)

    def agents(self, paths):
        return [dict(id=str(i), project=path, server='server-' + str(i)) for i, path in enumerate(paths)]

    def paths(self, count=16):
        return ['/fixture/%s-project' % chr(97 + i) for i in range(count)]

    def test_sixteen_unique_final_keys_and_sorted_initial_allocation(self):
        paths = self.paths()
        result = self.store.decorate(self.agents(reversed(paths)))
        self.assertEqual(len({row['project_color'] for row in result}), 16)
        mapping = {row['project']: row['project_color'] for row in result}
        self.assertEqual([mapping[path] for path in paths], list(colors.PALETTE))
        self.assertEqual(len({row['project_badge'] for row in result}), 16)

    def test_same_final_badge_across_paths_servers_case_and_slashes(self):
        paths = ['/fixture/lumen.cpp', '/other/lumen.cpp', '/third/lumen.cpp///',
                 '/fixture/alpha-project', '/other/another-project', '/third/Alpha-project']
        result = self.store.decorate(self.agents(paths))
        self.assertEqual([row['project_badge'] for row in result], ['LC'] * 3 + ['AP'] * 3)
        self.assertEqual(len({row['project_color'] for row in result[:3]}), 1)
        self.assertEqual(len({row['project_color'] for row in result[3:]}), 1)
        self.assertNotEqual(result[0]['project_color'], result[3]['project_color'])

    def test_resolution_matches_existing_basename_word_rules(self):
        for path, label in [('/fixture/xmap', 'XM'), ('/fixture/vector_fields', 'VF'),
                            ('/fixture/a', 'A'), ('/', '/'), ('/fixture/alpha_beta_gamma', 'AB'),
                            ('/fixture/99-test', '9T'), ('/fixture/--', '--')]:
            self.assertEqual(colors.badge_label(path), label)

    def test_unicode_uppercase_expansion_never_poisons_persistent_keys(self):
        paths = ['/fixture/\ufb03\ufb03', '/fixture/a-project']
        first = self.store.decorate(self.agents(paths))
        self.assertEqual(first[0]['project_badge'], 'FFIFFI')
        self.assertTrue(all(row['project_color_state'] == 'assigned' for row in first))
        self.assertEqual(self.store.decorate(self.agents(paths)), first)
        self.assertEqual(colors.Store(Journal(self.path)).decorate(self.agents(paths)), first)

    def test_filters_order_restart_and_new_client_keep_assignments(self):
        original = self.store.decorate(self.agents(['/fixture/z-project', '/fixture/b-project']))
        expected = {row['project_badge']: row['project_color'] for row in original}
        self.store.decorate(self.agents(['/fixture/a-project']))
        other = colors.Store(Journal(self.path))
        result = other.decorate(self.agents(['/other/z-project', '/other/b-project']))
        self.assertEqual({row['project_badge']: row['project_color'] for row in result}, expected)

    def test_unchanged_listing_does_not_write(self):
        agents = self.agents(self.paths(2))
        self.store.decorate(agents)
        with self.journal.connect() as db:
            before = db.execute('PRAGMA data_version').fetchone()[0]
            self.store.decorate(agents)
            self.assertEqual(db.execute('PRAGMA data_version').fetchone()[0], before)

    def test_capacity_counts_badge_keys_not_projects(self):
        result = self.store.decorate(self.agents(self.paths(17)))
        self.assertEqual(len([row for row in result if row['project_color_state'] == 'assigned']), 16)
        self.assertEqual(result[-1]['project_color_state'], 'capacity')
        self.assertNotIn('project_color', result[-1])
        repeated = self.store.decorate(self.agents(['/other/a-project'] * 30))
        self.assertTrue(all(row['project_color_state'] == 'assigned' for row in repeated))
        self.store.decorate([])
        self.assertEqual(self.store.decorate(self.agents(['/fixture/z-project']))[0]['project_color_state'], 'capacity')

    def test_invalid_paths_untrusted_fields_and_input_are_not_mutated(self):
        for value in [None, '', True, 1, [], {}, 'x\n', '\ud800', 'x' * 4097]:
            agents = [dict(project=value, project_color='red;display:none', project_badge='XX', project_color_state='assigned')]
            result = self.store.decorate(agents)[0]
            self.assertEqual(result['project_color_state'], 'unavailable')
            self.assertIsNone(result['project_badge'])
            self.assertNotIn('project_color', result)
            self.assertEqual(agents[0]['project_badge'], 'XX')
        for value in [None, {}, [dict(project='/fixture')] * 1025]:
            with self.assertRaises(ValueError):
                self.store.decorate(value)

    def test_concurrent_connections_never_duplicate_slots(self):
        stores = [colors.Store(Journal(self.path)) for _ in range(16)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda i: stores[i].decorate(self.agents([self.paths()[i]]))[0], range(16)))
        self.assertEqual(len({row['project_color'] for row in rows}), 16)

    def test_legacy_path_migration_preserves_table_and_merges_equal_keys(self):
        path = Path(self.tmp.name) / 'legacy.sqlite3'
        journal = Journal(path)
        legacy = [('/one/lumen.cpp', 0), ('/two/lumen.cpp', 1), ('/one/alpha-project', 2), ('/two/another-project', 3)]
        with journal.connect() as db:
            db.execute('CREATE TABLE project_colors (project TEXT PRIMARY KEY, slot INTEGER NOT NULL UNIQUE CHECK (slot >= 0 AND slot < 8))')
            db.executemany('INSERT INTO project_colors VALUES (?,?)', legacy)
        upgraded = colors.Store(journal)
        result = upgraded.decorate(self.agents([row[0] for row in legacy] + ['/fixture/z-project']))
        self.assertEqual(result[0]['project_color'], colors.PALETTE[0])
        self.assertEqual(result[1]['project_color'], colors.PALETTE[0])
        self.assertEqual(result[2]['project_color'], colors.PALETTE[2])
        self.assertEqual(result[3]['project_color'], colors.PALETTE[2])
        self.assertEqual(result[4]['project_color'], colors.PALETTE[1], 'Merged path slots become available to another badge')
        with journal.connect() as db:
            self.assertEqual([tuple(row) for row in db.execute('SELECT project,slot FROM project_colors ORDER BY slot')], legacy)
        self.assertEqual(colors.Store(journal).decorate(self.agents([row[0] for row in legacy])), result[:4])

    def test_initialization_storage_failure_does_not_abort_server(self):
        class BrokenJournal(Journal):
            def connect(self):
                raise sqlite3.OperationalError('Synthetic storage failure')
        store = colors.Store(BrokenJournal(self.path))
        self.assertEqual(store.decorate(self.agents(['/fixture/a']))[0]['project_color_state'], 'unavailable')

    def test_corrupt_storage_fails_neutral_without_overwriting(self):
        self.store.decorate(self.agents(['/fixture/a']))
        with self.journal.connect() as db:
            db.execute("UPDATE project_badge_colors SET badge=char(10)")
        self.assertEqual(self.store.decorate(self.agents(['/fixture/b']))[0]['project_color_state'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
