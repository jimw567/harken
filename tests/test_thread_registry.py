"""Private thread-map tests; only fixture discovery and loopback HTTP are used."""
import contextlib
from datetime import datetime, timezone
import hashlib
import private_http
import importlib.util
import io
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('registry_server', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
registry_module = server.thread_registry
Registry = registry_module.ThreadRegistry
RegistryError = registry_module.RegistryError


def agent(index=1, **changes):
    session = f'00000000-0000-4000-8000-{index:012d}'
    row = dict(server='fixture', pane=f'p{index}', terminal=f't{index}',
               session=session, project='/fixture/project', title=f'Thread {index}',
               status='idle', cli='claude')
    row['id'] = hashlib.sha256('\0'.join(row[k] for k in ('server', 'pane', 'terminal', 'session')).encode()).hexdigest()
    row.update(changes)
    return row


def process_lookup(directory, index, revision, gate, output):
    """Independent CAS instances share neither Python locks nor connections."""
    try:
        registry = Registry(directory)
        gate.wait(10)
        rows = [agent(i) for i in range(1, 8)]
        desired = rows[index:] + rows[:index]
        result = registry.lookup(lambda: rows, reorder={
            'thread_ids': [row['id'] for row in desired], 'revision': revision})
        output.put(('ok', result['order_revision']))
    except registry_module.OrderConflict:
        output.put(('conflict', None))
    except Exception as exc:
        output.put(('error', type(exc).__name__))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.registry = Registry(self.root)
        self.export = self.root / Registry.export_name

    def lookup(self, rows):
        return self.registry.lookup(lambda: rows)['threads']

    def snapshot(self):
        return json.loads(self.export.read_text())

    def test_restart_discovery_reorder_filter_removal_and_append(self):
        first = self.lookup([agent(1), agent(2)])
        self.assertEqual([r['number'] for r in first], [1, 2])
        revision = self.snapshot()['order_revision']
        self.registry = Registry(self.root)
        reordered_discovery = self.lookup([agent(2), agent(1)])
        self.assertEqual([r['id'] for r in reordered_discovery], [agent(1)['id'], agent(2)['id']])
        self.assertEqual(self.snapshot()['order_revision'], revision)
        # A client-side filter hides a row without reassigning server numbers.
        self.assertEqual([r['number'] for r in reordered_discovery if r['id'] == agent(2)['id']], [2])
        # Disappearance from authorized live discovery really changes the order.
        self.assertEqual([r['number'] for r in self.lookup([agent(2)])], [1])
        self.assertNotEqual(self.snapshot()['order_revision'], revision)
        self.assertEqual([r['id'] for r in self.lookup([agent(3), agent(2)])], [agent(2)['id'], agent(3)['id']])
        self.assertEqual(self.lookup([]), [])
        self.assertEqual(self.snapshot()['threads'], [])
        self.assertEqual(self.lookup([agent(1)])[0]['number'], 1)

    def test_partial_discovery_preserves_missing_slots_and_rejects_reorder(self):
        original = self.registry.lookup(lambda: [agent(1), agent(2), agent(3)])
        revision = original['order_revision']
        partial = registry_module.Discovery([agent(1), agent(3)], complete=False)
        visible = self.registry.lookup(lambda: partial)
        self.assertEqual([(r['id'], r['number']) for r in visible['threads']], [(agent(1)['id'], 1), (agent(3)['id'], 3)])
        self.assertEqual(visible['order_revision'], revision)
        unavailable = self.registry.lookup(lambda: registry_module.Discovery([], complete=False))
        self.assertEqual(unavailable['threads'], [])
        self.assertEqual(unavailable['order_revision'], revision)
        with sqlite3.connect(self.root / Registry.database_name) as db:
            self.assertEqual(json.loads(db.execute('SELECT ids FROM thread_order').fetchone()[0]), [agent(i)['id'] for i in (1, 2, 3)])
        with self.assertRaises(registry_module.DiscoveryIncomplete):
            self.registry.lookup(lambda: partial, reorder={'thread_ids': [agent(i)['id'] for i in (3, 1)], 'revision': revision})
        self.registry = Registry(self.root)
        returned = self.registry.lookup(lambda: [agent(3), agent(2), agent(1)])
        self.assertEqual([r['id'] for r in returned['threads']], [agent(i)['id'] for i in (1, 2, 3)])
        self.assertEqual(returned['order_revision'], revision)
        self.assertEqual([r['number'] for r in self.lookup([agent(1), agent(3)])], [1, 2])

    def test_unchanged_polls_do_not_update_database_or_rewrite_export_across_restart(self):
        rows = [agent(1), agent(2)]
        self.lookup(rows)
        before = self.export.read_bytes(), self.export.stat().st_ino, self.export.stat().st_mtime_ns
        queries = []
        connect = self.registry._connect
        @contextlib.contextmanager
        def traced(fd):
            with connect(fd) as db:
                db.set_trace_callback(queries.append)
                yield db
        with patch.object(self.registry, '_connect', side_effect=traced), patch.object(registry_module.os, 'fsync', wraps=os.fsync) as fsync:
            self.lookup(list(reversed(rows)))
            self.assertFalse(any(sql.startswith(('UPDATE ', 'BEGIN ', 'COMMIT')) for sql in queries))
            fsync.assert_not_called()
        self.assertEqual((self.export.read_bytes(), self.export.stat().st_ino, self.export.stat().st_mtime_ns), before)
        self.registry = Registry(self.root)
        with patch.object(registry_module.os, 'replace', wraps=os.replace) as replace:
            self.lookup(rows)
            replace.assert_not_called()
        revision = self.snapshot()['order_revision']
        self.lookup([agent(1, title='Changed'), agent(2)])
        self.assertEqual(self.snapshot()['threads'][0]['title'], 'Changed')
        self.assertNotEqual(self.export.read_bytes(), before[0])
        self.assertEqual(self.snapshot()['order_revision'], revision)
        with patch.object(registry_module.os, 'fsync', wraps=os.fsync) as fsync:
            self.registry.lookup(lambda: [agent(1, title='Changed'), agent(2)], reorder={
                'thread_ids': [agent(1)['id'], agent(2)['id']], 'revision': revision})
            fsync.assert_not_called()
        self.export.unlink()
        self.lookup([agent(1, title='Changed'), agent(2)])
        self.assertEqual(self.snapshot()['threads'][0]['title'], 'Changed')
        self.export.write_text('invalid JSON')
        self.lookup([agent(1, title='Changed'), agent(2)])
        self.assertEqual(self.snapshot()['order_revision'], revision)

    def test_shared_order_cas_persists_and_revisions_reject_stale_or_noncurrent_ids(self):
        current = self.registry.lookup(lambda: [agent(1), agent(2), agent(3)])
        revision = current['order_revision']
        desired = [agent(i)['id'] for i in (3, 1, 2)]
        result = self.registry.lookup(lambda: [agent(2), agent(1), agent(3)],
                                      reorder={'thread_ids': desired, 'revision': revision})
        self.assertEqual([r['id'] for r in result['threads']], desired)
        self.assertEqual([r['number'] for r in result['threads']], [1, 2, 3])
        self.assertNotEqual(result['order_revision'], revision)
        self.registry = Registry(self.root)
        self.assertEqual([r['id'] for r in self.lookup([agent(1), agent(2), agent(3)])], desired)
        self.assertEqual(self.snapshot()['order_revision'], result['order_revision'])
        for ids, rev in ((desired, revision), (desired[:-1], result['order_revision']),
                         ([agent(4)['id']] + desired[1:], result['order_revision'])):
            with self.assertRaises(registry_module.OrderConflict):
                self.registry.lookup(lambda: [agent(1), agent(2), agent(3)],
                                     reorder={'thread_ids': ids, 'revision': rev})
            self.assertEqual([r['id'] for r in self.snapshot()['threads']], desired)
        no_op = self.registry.lookup(lambda: [agent(1), agent(2), agent(3)],
                                     reorder={'thread_ids': desired, 'revision': result['order_revision']})
        self.assertEqual(no_op['order_revision'], result['order_revision'])

    def test_project_alias_title_and_input_number_are_not_identity(self):
        original = agent(number=9999)
        self.assertEqual(self.lookup([original])[0]['number'], 1)
        changed = dict(original, project='/fixture/alias', title='Renamed', number=-1)
        self.assertEqual(self.lookup([changed])[0]['number'], 1)
        self.assertEqual(self.snapshot()['threads'][0]['project'], '/fixture/alias')
        self.assertEqual(original['number'], 9999)  # Input not mutated.

    def test_export_exact_allowlist_private_modes_timestamp_and_no_startup_export(self):
        self.assertFalse(self.export.exists())
        row = agent(token='PRIVATE_TOKEN', prompt='PRIVATE_PROMPT', config={'private': 'PRIVATE_CONFIG'},
                    capabilities={'secret': 'PRIVATE_CAPABILITY'})
        before = datetime.now(timezone.utc)
        self.lookup([row])
        snapshot = self.snapshot()
        after = datetime.now(timezone.utc)
        self.assertEqual(set(snapshot), {'schema_version', 'updated_at', 'order_revision', 'threads'})
        self.assertRegex(snapshot['order_revision'], r'^[a-f0-9]{32}$')
        self.assertEqual(snapshot['schema_version'], 1)
        stamp = datetime.fromisoformat(snapshot['updated_at'])
        self.assertIsNotNone(stamp.tzinfo)
        self.assertLessEqual(before, stamp)
        self.assertLessEqual(stamp, after)
        self.assertEqual(set(snapshot['threads'][0]), set(registry_module.FIELDS) | {'number'})
        raw = self.export.read_text()
        for private in ('PRIVATE_', row['session'], row['terminal'], 'capabilities'):
            self.assertNotIn(private, raw)
        for path in self.root.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        with patch.object(registry_module, 'datetime') as clock:
            clock.now.return_value.isoformat.return_value = '2030-01-02T03:04:05+00:00'
            self.lookup([])
        self.assertEqual(self.snapshot()['updated_at'], '2030-01-02T03:04:05+00:00')

    def test_atomic_same_directory_replace_fsync_and_cleanup(self):
        self.lookup([agent(1)])
        old_bytes = self.export.read_bytes()
        old_inode = self.export.stat().st_ino
        replace = os.replace
        fsync = os.fsync
        events = []
        def synced(fd):
            events.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            return fsync(fd)
        def replacing(source, target, **kwargs):
            self.assertEqual(self.export.read_bytes(), old_bytes)
            self.assertEqual(kwargs['src_dir_fd'], kwargs['dst_dir_fd'])
            self.assertNotIn('/', source)
            self.assertEqual(target, 'thread-map.json')
            self.assertEqual(stat.S_IMODE(os.stat(source, dir_fd=kwargs['src_dir_fd']).st_mode), 0o600)
            self.assertIn('file', events)
            events.append('replace')
            return replace(source, target, **kwargs)
        with patch.object(registry_module.os, 'replace', side_effect=replacing), \
             patch.object(registry_module.os, 'fsync', side_effect=synced):
            self.lookup([agent(2)])
        self.assertNotEqual(old_inode, self.export.stat().st_ino)
        self.assertLess(events.index('file'), events.index('replace'))
        self.assertEqual(events[-1], 'directory')
        self.assertEqual([r['id'] for r in self.snapshot()['threads']], [agent(2)['id']])
        self.assertFalse(list(self.root.glob('.thread-map-*.tmp')))

    def test_export_failure_is_safe_exception_and_get_reconciles_committed_order(self):
        self.lookup([agent(1)])
        previous = self.export.read_bytes()
        with patch.object(registry_module.os, 'replace', side_effect=OSError('private path and secret')):
            with self.assertRaises(RegistryError) as error:
                self.lookup([agent(2)])
        self.assertNotIn('secret', str(error.exception))
        self.assertEqual(previous, self.export.read_bytes())
        self.assertFalse(list(self.root.glob('.thread-map-*.tmp')))
        self.assertEqual(self.lookup([agent(3), agent(2)])[0]['id'], agent(2)['id'])
        self.assertEqual([r['number'] for r in self.snapshot()['threads']], [1, 2])

    def test_malformed_duplicate_ids_and_metadata_fail_before_assignment_or_export(self):
        self.lookup([agent(1)])
        previous = self.export.read_bytes()
        bad_lists = [[agent(2), agent(2)], [agent(2), agent(3, id='A' * 64)],
                     [agent(2, id=None)], [agent(2, id=' a' + '0' * 62)],
                     [agent(2, id='a' * 63)], [agent(2, title={'secret': 'no'})],
                     [agent(2, pane='x' * 257)], [agent(2, title='x' * 4097)],
                     [agent(2, project='\ud800')], [None], None,
                     [agent(2)] * (registry_module.MAX_THREADS + 1)]
        for rows in bad_lists:
            with self.subTest(rows=str(rows)[:100]), self.assertRaises(RegistryError):
                self.lookup(rows)
            self.assertEqual(self.export.read_bytes(), previous)
        self.assertEqual(self.lookup([agent(3), agent(1)])[1]['number'], 2)
        self.assertEqual([r['id'] for r in self.snapshot()['threads']], [agent(1)['id'], agent(3)['id']])

    def test_missing_optional_metadata_is_empty_string_not_stringified(self):
        self.lookup([{'id': agent()['id']}])
        self.assertEqual(self.snapshot()['threads'][0], dict.fromkeys(registry_module.FIELDS, '') | {'id': agent()['id'], 'number': 1})

    def test_unsafe_files_are_rejected_without_following_or_repair(self):
        self.lookup([agent(1)])
        sentinel = self.root / 'sentinel'
        sentinel.write_text('do not overwrite'); sentinel.chmod(0o600)
        for name in (Registry.export_name, Registry.database_name, Registry.lock_name,
                     Registry.database_name + '-journal', Registry.database_name + '-wal', Registry.database_name + '-shm'):
            path = self.root / name
            saved = path.read_bytes() if path.exists() else None
            if path.exists():
                path.unlink()
            for kind in ('symlink', 'directory', 'fifo', 'mode', 'hardlink'):
                with self.subTest(name=name, kind=kind):
                    if kind == 'symlink':
                        path.symlink_to(sentinel)
                    elif kind == 'directory':
                        path.mkdir()
                    elif kind == 'fifo':
                        os.mkfifo(path, 0o600)
                    elif kind == 'mode':
                        path.write_text('unsafe'); path.chmod(0o644)
                    else:
                        os.link(sentinel, path)
                    with self.assertRaises(RegistryError):
                        Registry(self.root)
                    self.assertEqual(sentinel.read_text(), 'do not overwrite')
                    if kind == 'directory':
                        path.rmdir()
                    else:
                        path.unlink()
            if saved is not None:
                path.write_bytes(saved); path.chmod(0o600)

    def test_parent_and_owner_validation(self):
        for root in ('relative', self.root / 'absent', Path.home() / 'not-created'):
            with self.subTest(root=root), self.assertRaises(RegistryError):
                Registry(root)
        link = self.root / 'directory-link'; link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(RegistryError):
            Registry(link)
        self.root.chmod(0o750)
        with self.assertRaises(RegistryError):
            Registry(self.root)
        self.root.chmod(0o700)
        with self.assertRaises(RegistryError):
            Registry._private(SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=os.getuid() + 1, st_nlink=1))
        self.lookup([agent()])
        self.export.chmod(0o644)
        with self.assertRaises(RegistryError):
            self.lookup([agent(2)])

    def test_same_server_overlapping_reads_share_discovery_without_repeating_it(self):
        entered, release = threading.Event(), threading.Event()
        calls, results, errors = [], [], []
        def discover():
            calls.append(1)
            entered.set()
            if not release.wait(5):
                raise AssertionError('test release timed out')
            return [agent(1)]
        def lookup():
            try:
                results.append(self.registry.lookup(discover))
            except Exception as exc:
                errors.append(exc)
        workers = [threading.Thread(target=lookup) for _ in range(5)]
        workers[0].start()
        try:
            self.assertTrue(entered.wait(5))
            for worker in workers[1:]:
                worker.start()
            time.sleep(0.05)
        finally:
            release.set()
            for worker in workers:
                worker.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(len(calls), 1, 'Waiting clients must not repeat slow discovery')
        self.assertEqual(len(results), 5)
        self.assertTrue(all(result == results[0] for result in results))
        results[0]['threads'][0]['title'] = 'private caller mutation'
        self.assertNotEqual(results[1]['threads'][0]['title'], results[0]['threads'][0]['title'])
        self.registry.lookup(discover)
        self.assertEqual(len(calls), 2, 'A later nonoverlapping request discovers afresh')

    def test_get_after_save_never_joins_an_older_read_flight(self):
        from concurrent.futures import Future
        old = self.registry.lookup(lambda: [agent(1), agent(2)])
        obsolete = Future()
        obsolete.set_result(old)
        self.registry._read_flight = obsolete
        self.registry._read_flight_generation = self.registry._write_generation
        desired = [agent(2)['id'], agent(1)['id']]
        saved = self.registry.lookup(lambda: [agent(1), agent(2)], reorder={
            'thread_ids': desired, 'revision': old['order_revision']})
        current = self.registry.lookup(lambda: [agent(1), agent(2)])
        self.assertEqual(current, saved)
        self.assertEqual([row['id'] for row in current['threads']], desired)

    def test_metadata_save_is_fresh_and_invalidates_old_read_flight_without_reordering(self):
        from concurrent.futures import Future
        old = self.registry.lookup(lambda: [agent(1), agent(2)])
        obsolete = Future()
        obsolete.set_result(old)
        self.registry._read_flight = obsolete
        self.registry._read_flight_generation = self.registry._write_generation
        calls = []
        def discover():
            calls.append(True)
            return [agent(1, title='Pinned display name'), agent(2)]
        saved = self.registry.lookup(discover, fresh=True)
        self.assertEqual(len(calls), 1, 'Metadata saves must perform their own discovery')
        self.assertEqual(saved['order_revision'], old['order_revision'])
        current = self.registry.lookup(discover)
        self.assertEqual(current, saved)
        self.assertEqual(len(calls), 2, 'Post-save GET cannot join a pre-save flight')
        self.assertEqual(current['threads'][0]['title'], 'Pinned display name')

    def test_coalesced_discovery_failure_does_not_poison_next_listing(self):
        with self.assertRaises(RegistryError):
            self.registry.lookup(lambda: None)
        self.assertEqual(self.lookup([agent(1)])[0]['id'], agent(1)['id'])

    def test_thread_instances_serialize_discovery_and_latest_export(self):
        second = Registry(self.root)
        entered, release, attempted, second_entered = [threading.Event() for _ in range(4)]
        errors = []
        def first_lookup():
            def discover():
                entered.set()
                if not release.wait(5):
                    raise AssertionError('test release timed out')
                return [agent(1)]
            try:
                self.registry.lookup(discover)
            except Exception as exc:
                errors.append(exc)
        def second_lookup():
            attempted.set()
            def discover():
                second_entered.set()
                return [agent(2)]
            try:
                second.lookup(discover)
            except Exception as exc:
                errors.append(exc)
        first = threading.Thread(target=first_lookup)
        last = threading.Thread(target=second_lookup)
        first.start()
        try:
            self.assertTrue(entered.wait(5))
            last.start()
            self.assertTrue(attempted.wait(5))
            self.assertFalse(second_entered.wait(0.05))
        finally:
            release.set()
            first.join(5)
            if last.ident is not None:
                last.join(5)
        self.assertFalse(first.is_alive())
        self.assertFalse(last.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(second_entered.is_set())
        self.assertEqual(self.snapshot()['threads'][0]['id'], agent(2)['id'])

    def test_process_instances_cas_exactly_one_winner(self):
        revision = self.registry.lookup(lambda: [agent(i) for i in range(1, 8)])['order_revision']
        context = multiprocessing.get_context('fork')
        gate, output = context.Event(), context.Queue()
        processes = [context.Process(target=process_lookup, args=(str(self.root), index, revision, gate, output))
                     for index in range(1, 7)]
        for process in processes:
            process.start()
        gate.set()
        try:
            results = [output.get(timeout=15) for _ in processes]
        finally:
            for process in processes:
                process.join(15)
                if process.is_alive():
                    process.terminate(); process.join(5)
        self.assertTrue(all(p.exitcode == 0 for p in processes))
        self.assertEqual(sorted(state for state, _ in results), ['conflict'] * 5 + ['ok'])
        winner = next(rev for state, rev in results if state == 'ok')
        snapshot = self.snapshot()
        self.assertEqual(snapshot['order_revision'], winner)
        self.assertEqual([r['number'] for r in snapshot['threads']], list(range(1, 8)))
        self.assertEqual(set(r['id'] for r in snapshot['threads']), {agent(i)['id'] for i in range(1, 8)})
        with sqlite3.connect(self.root / Registry.database_name) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')


@contextlib.contextmanager
def running_server(directory, rows, allowed=(), discover_all=False):
    original = server.PrivateHTTPServer
    original_serve = original.serve_forever
    ready, captured, errors = threading.Event(), [], []
    def factory(*args):
        instance = private_http.listener(server, original, directory, *args); captured.append(instance); return instance
    def serving(instance):
        ready.set(); original_serve(instance, poll_interval=0.01)
    def start():
        try:
            server.serve(4317, set(allowed), discover_all, state_dir=directory)
        except Exception as exc:
            errors.append(exc); ready.set()
    with patch.object(server, 'PrivateHTTPServer', side_effect=factory), \
         patch.object(original, 'serve_forever', serving), \
         patch.object(server, 'discover', side_effect=lambda: registry_module.Discovery(rows, complete=getattr(rows, 'complete', True))), \
         patch.object(server, 'claude_integration_installed', return_value=True), \
         patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43), \
         patch.object(server.subprocess, 'run', side_effect=AssertionError('No real subprocess')), \
         contextlib.redirect_stdout(io.StringIO()):
        worker = threading.Thread(target=start)
        worker.start()
        try:
            if not ready.wait(5) or errors:
                raise AssertionError('Fixture HTTP server failed to start: ' + str(errors))
            def request(path='/api/threads', authorized=True, *, method='GET', payload=None, raw=None, headers=None):
                connection = private_http.Connection(captured[0], timeout=10)
                extra = {'Authorization': 'Bearer ' + 'f' * 43} if authorized else {}
                if method == 'POST':
                    extra['Content-Type'] = 'application/json'
                extra.update(headers or {})
                body = raw if raw is not None else json.dumps(payload) if payload is not None else None
                connection.request(method, path, body=body, headers=extra)
                response = connection.getresponse()
                status, body = response.status, json.loads(response.read())
                connection.close()
                return status, body
            yield request
        finally:
            if captured and not errors:
                captured[0].shutdown()
            worker.join(5)
            if worker.is_alive():
                raise AssertionError('Fixture HTTP server failed to stop')


class RegistryHTTPTests(unittest.TestCase):
    def test_partial_discovery_completeness_survives_binding_authorization_and_filtering(self):
        rows = registry_module.Discovery([agent(1), agent(2), agent(3)])
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, discover_all=True) as request:
                original = request()[1]
                rows[:] = [agent(1), agent(3)]
                rows.complete = False
                status, partial = request()
                self.assertEqual(status, 200)
                self.assertEqual([r['number'] for r in partial['threads']], [1, 3])
                self.assertEqual(partial['order_revision'], original['order_revision'])
                self.assertIs(original['discovery_complete'], True)
                self.assertIs(partial['discovery_complete'], False)
                rows[:] = [agent(3), agent(2), agent(1)]
                self.assertIs(request()[1]['discovery_complete'], False, 'All known IDs alone do not prove recovery')
                rows.complete = True
                recovered = request()[1]
                self.assertIs(recovered['discovery_complete'], True)
                self.assertEqual(recovered['order_revision'], original['order_revision'])
                self.assertEqual([r['id'] for r in recovered['threads']], [agent(i)['id'] for i in (1, 2, 3)])

    def test_partial_reorder_reports_unavailability_not_revision_conflict(self):
        rows = registry_module.Discovery([agent(1), agent(2), agent(3)])
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, discover_all=True) as request:
                original = request()[1]
                rows[:] = [agent(1), agent(3)]
                rows.complete = False
                partial = request()[1]
                payload = {'thread_ids': [agent(i)['id'] for i in (3, 1)], 'revision': partial['order_revision']}
                with sqlite3.connect(Path(directory) / Registry.database_name) as db:
                    before = db.execute('SELECT ids,revision FROM thread_order').fetchone()
                for revision in (payload['revision'], 'f' * 32):
                    code, body = request('/api/thread-order', method='POST', payload=dict(payload, revision=revision))
                    self.assertEqual(code, 503)
                    self.assertEqual(body['code'], 'discovery_incomplete')
                    self.assertIn('until discovery recovers', body['error'])
                with sqlite3.connect(Path(directory) / Registry.database_name) as db:
                    self.assertEqual(db.execute('SELECT ids,revision FROM thread_order').fetchone(), before)
                self.assertEqual([r['number'] for r in request()[1]['threads']], [1, 3])
                rows[:] = [agent(1), agent(2), agent(3)]
                rows.complete = True
                recovered = request()[1]
                self.assertEqual(recovered['order_revision'], original['order_revision'])
                full = {'thread_ids': [agent(i)['id'] for i in (3, 1, 2)], 'revision': recovered['order_revision']}
                self.assertEqual(request('/api/thread-order', method='POST', payload=full)[0], 200)

    def test_authenticated_lookup_authorization_ended_filter_and_restart(self):
        one, two, ended = agent(1), agent(2), agent(3, status='ended')
        rows = [two, ended, one]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export = root / Registry.export_name
            with running_server(directory, rows, [one['session'], ended['session']]) as request:
                self.assertEqual(request(authorized=False)[0], 401)
                self.assertFalse(export.exists())
                self.assertEqual(request('/api/health')[0], 200)
                self.assertFalse(export.exists())
                status, body = request()
                self.assertEqual(status, 200)
                self.assertEqual([(r['id'], r['number']) for r in body['threads']], [(one['id'], 1)])
                self.assertNotIn('session', body['threads'][0])
                self.assertNotIn('terminal', body['threads'][0])
                stamp = json.loads(export.read_text())['updated_at']
                self.assertEqual(request('/api/models?thread=1')[0], 404)  # Numbers never route requests.
                self.assertEqual(request('/api/thread-map')[0], 404)
                self.assertEqual(request('/api/health')[1]['server_version'], '0.4.0')
                self.assertEqual(json.loads(export.read_text())['updated_at'], stamp)
                rows[:] = [dict(one, project='/fixture/alias')]
                self.assertEqual(request()[1]['threads'][0]['number'], 1)
                rows.clear()
                self.assertEqual(request()[1]['threads'], [])
                self.assertEqual(json.loads(export.read_text())['threads'], [])
            rows[:] = [two, one]
            with running_server(directory, rows, discover_all=True) as request:
                self.assertEqual([(r['id'], r['number']) for r in request()[1]['threads']], [(two['id'], 1), (one['id'], 2)])
            with sqlite3.connect(root / Registry.database_name) as db:
                self.assertEqual(json.loads(db.execute('SELECT ids FROM thread_order').fetchone()[0]), [two['id'], one['id']])

    def test_shared_order_post_auth_origin_schema_cas_and_cross_client_restart(self):
        rows = [agent(1), agent(2), agent(3)]
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, discover_all=True) as request:
                _, current = request()
                revision = current['order_revision']
                desired = [agent(i)['id'] for i in (3, 1, 2)]
                payload = {'thread_ids': desired, 'revision': revision}
                self.assertEqual(request('/api/thread-order', False, method='POST', payload=payload)[0], 401)
                for headers in ({'Origin': 'https://foreign.example'}, {'Host': 'foreign.example'},
                                {'Sec-Fetch-Site': 'cross-site'}, {'Sec-Fetch-Mode': 'cors'}):
                    self.assertEqual(request('/api/thread-order', method='POST', payload=payload, headers=headers)[0], 403)
                bad_payloads = [{}, dict(payload, extra=True), {'thread_ids': desired},
                                dict(payload, revision='invalid'), dict(payload, thread_ids=[desired[0]] * 3),
                                dict(payload, thread_ids=['not-an-id']), dict(payload, thread_ids=desired * 342)]
                for bad in bad_payloads:
                    with self.subTest(payload=str(bad)[:80]):
                        self.assertEqual(request('/api/thread-order', method='POST', payload=bad)[0], 400)
                for raw in ('{"revision":"' + revision + '","revision":"' + revision + '","thread_ids":[]}',
                            '[]', '{'):
                    self.assertEqual(request('/api/thread-order', method='POST', raw=raw)[0], 400)
                # Oversized requests must be rejected from the headers alone. Sending
                # a separate body races the server closing the rejected connection.
                limit = registry_module.MAX_ORDER_BODY
                status, error = request('/api/thread-order', method='POST',
                                        headers={'Content-Length': str(limit + 1)})
                self.assertEqual(status, 400)
                self.assertIn('80 KiB maximum', error['error'])
                bounded = json.dumps(payload).encode().ljust(limit)
                self.assertEqual(registry_module.parse_order_payload(bounded), payload)
                with self.assertRaises(ValueError):
                    registry_module.parse_order_payload(bounded + b' ')
                for ids in (desired[:-1], [agent(4)['id']] + desired[1:]):
                    self.assertEqual(request('/api/thread-order', method='POST', payload=dict(payload, thread_ids=ids))[0], 409)
                status, result = request('/api/thread-order', method='POST', payload=payload)
                self.assertEqual(status, 200)
                self.assertEqual([r['id'] for r in result['threads']], desired)
                self.assertEqual([r['number'] for r in result['threads']], [1, 2, 3])
                self.assertNotEqual(result['order_revision'], revision)
                self.assertEqual(request('/api/thread-order', method='POST', payload=payload)[0], 409)
                snapshot = json.loads((Path(directory) / Registry.export_name).read_text())
                self.assertEqual(snapshot['order_revision'], result['order_revision'])
                self.assertEqual([r['id'] for r in snapshot['threads']], desired)
                rows.reverse()
                self.assertEqual([r['id'] for r in request()[1]['threads']], desired)
            with running_server(directory, rows, discover_all=True) as request:
                self.assertEqual([r['id'] for r in request()[1]['threads']], desired)
                _, current = request()
                rows.pop()
                self.assertEqual(request('/api/thread-order', method='POST', payload={
                    'thread_ids': desired, 'revision': current['order_revision']})[0], 409)
                self.assertEqual([r['number'] for r in request()[1]['threads']], [1, 2])

    def test_post_export_failure_does_not_report_success_or_blindly_retry(self):
        rows = [agent(1), agent(2)]
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, discover_all=True) as request:
                _, current = request()
                path = Path(directory) / Registry.export_name
                previous = path.read_bytes()
                desired = [agent(2)['id'], agent(1)['id']]
                payload = {'thread_ids': desired, 'revision': current['order_revision']}
                with patch.object(registry_module.os, 'replace', side_effect=OSError('private path')):
                    status, body = request('/api/thread-order', method='POST', payload=payload)
                self.assertEqual(status, 503)
                self.assertEqual(body, {'error': 'Thread order unavailable; reload current threads before reordering'})
                self.assertEqual(path.read_bytes(), previous)
                # Order may have committed; clients GET, never replay stale CAS.
                _, reconciled = request()
                self.assertEqual([row['id'] for row in reconciled['threads']], desired)
                self.assertNotEqual(reconciled['order_revision'], current['order_revision'])
                self.assertEqual(json.loads(path.read_text())['order_revision'], reconciled['order_revision'])
                self.assertEqual(request('/api/thread-order', method='POST', payload=payload)[0], 409)

    def test_reorder_cannot_introduce_disallowed_or_ended_thread(self):
        allowed, disallowed, ended = agent(1), agent(2), agent(3, status='ended')
        rows = [allowed, disallowed, ended]
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, [allowed['session'], ended['session']]) as request:
                _, current = request()
                for forbidden in (disallowed, ended):
                    status, _ = request('/api/thread-order', method='POST', payload={
                        'thread_ids': [forbidden['id']], 'revision': current['order_revision']})
                    self.assertEqual(status, 409)
                self.assertEqual([r['id'] for r in request()[1]['threads']], [allowed['id']])
                snapshot = json.loads((Path(directory) / Registry.export_name).read_text())
                self.assertEqual([r['id'] for r in snapshot['threads']], [allowed['id']])

    def test_acknowledged_clear_binding_precedes_authorization_and_numbering(self):
        original = agent(1)
        continuation = dict(original, id='b' * 64, session=agent(2)['session'])
        rows = [original]
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, [original['session']]) as request:
                self.assertEqual(request()[1]['threads'][0]['number'], 1)
                journal = server.SubmissionJournal(directory)
                with journal.connect() as db:
                    db.execute('INSERT INTO clear_bindings VALUES (?,?,?,?,?,?,?)',
                               (original['id'], original['server'], original['pane'], original['terminal'],
                                original['session'], 'fixture-generation', time.time() + 60))
                rows[:] = [continuation]
                with patch.object(server.SubmissionJournal, 'process_generation', return_value='fixture-generation'):
                    status, body = request()
                self.assertEqual(status, 200)
                self.assertEqual([(r['id'], r['number']) for r in body['threads']], [(original['id'], 1)])
                exported = json.loads((Path(directory) / Registry.export_name).read_text())['threads']
                self.assertEqual(exported[0]['id'], original['id'])
                # New unacknowledged SIDs cannot inherit either access or number.
                rows[:] = [dict(continuation, id='c' * 64, session=agent(3)['session'])]
                self.assertEqual(request()[1]['threads'], [])

    def test_invalid_identity_duplicate_and_export_failure_http_fail_closed(self):
        rows = [agent()]
        with tempfile.TemporaryDirectory() as directory:
            with running_server(directory, rows, discover_all=True) as request:
                self.assertEqual(request()[0], 200)
                export = Path(directory) / Registry.export_name
                previous = export.read_bytes()
                for bad in ([agent(), agent()], [agent(id='invalid-private-id')]):
                    rows[:] = bad
                    status, body = request()
                    self.assertEqual(status, 503)
                    self.assertEqual(body, {'error': 'Session data temporarily unavailable'})
                    self.assertEqual(export.read_bytes(), previous)
                rows[:] = [agent(2)]
                with patch.object(registry_module.os, 'replace', side_effect=OSError('private path')):
                    self.assertEqual(request(), (503, {'error': 'Session data temporarily unavailable'}))
                self.assertEqual(export.read_bytes(), previous)
                export.unlink(); export.symlink_to(Path(directory) / 'do-not-create')
                self.assertEqual(request()[0], 503)
                self.assertFalse((Path(directory) / 'do-not-create').exists())


if __name__ == '__main__':
    unittest.main()
