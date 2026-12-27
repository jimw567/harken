"""Synthetic hook payloads and /proc fixtures; no native scheduler operations."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location(
    'tested_loop_status', Path(__file__).resolve().parents[1] / 'loop_status.py')
status = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(status)
SESSION = '10000000-0000-4000-8000-000000000001'
OTHER = '20000000-0000-4000-8000-000000000002'
NOW = 1800000000.0


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='loop-status-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state'
        self.state.mkdir(mode=0o700)
        self.proc = self.root / 'proc'
        self.proc.mkdir()
        self.config = self.root / 'config'
        self.project = self.config / 'projects' / 'synthetic-project'
        self.project.mkdir(parents=True)
        self.path = self.project / (SESSION + '.jsonl')
        self.path.write_text('not parsed: private transcript contents\n')
        self.env = dict(HERDR_SESSION='example', HERDR_PANE_ID='w1:p2',
                        HERDR_SOCKET_PATH='/tmp/synthetic/herdr.sock')
        self.agent = dict(session=SESSION, server='example', pane='w1:p2',
                          terminal='term_abcdef', cli='claude')
        self.payload = dict(hook_event_name='Stop', session_id=SESSION,
                            transcript_path=str(self.path), cwd=str(self.root),
                            session_crons=[dict(id='cron-1', schedule='*/5 * * * *',
                                                recurring=True, prompt='private scheduled prompt'),
                                           dict(id='cron-2', schedule='0 9 * * *',
                                                recurring=False, prompt='private one shot')],
                            last_assistant_message='private assistant message',
                            background_tasks=[dict(type='shell', command='private command')])
        self.order = 200
        clock = patch.object(status.time, 'clock_gettime', side_effect=lambda _: float(self.order))
        ticks = patch.object(status.os, 'sysconf', return_value=1)
        clock.start()
        ticks.start()
        self.addCleanup(clock.stop)
        self.addCleanup(ticks.stop)
        self.process(10, 1, 100, comm='claude', argv=['/opt/bin/claude'], env=self.env)
        self.event_processes(self.order)

    def process(self, pid, parent, start, comm='sh', argv=None, env=None):
        directory = self.proc / str(pid)
        directory.mkdir(exist_ok=True)
        fields = ['S', str(parent)] + ['0'] * 17 + [str(start)]
        (directory / 'stat').write_text(str(pid) + ' (' + comm + ') ' + ' '.join(fields))
        (directory / 'comm').write_text(comm + '\n')
        (directory / 'cmdline').write_bytes(b'\0'.join(os.fsencode(a) for a in (argv or ['sh'])) + b'\0')
        (directory / 'environ').write_bytes(b'\0'.join(
            (key + '=' + value).encode() for key, value in (env or {}).items()) + b'\0')

    def event_processes(self, order):
        self.order = order
        self.process(20, 10, order, comm='hook shell (wrapper)')
        self.process(30, 20, order + 5, comm='python')

    def capture(self, payload=None, **kwargs):
        options = dict(proc_root=self.proc, hook_pid=30, env=self.env,
                       now=NOW, config_dir=self.config)
        options.update(kwargs)
        return status.capture(self.payload if payload is None else payload, self.state, **options)

    def read(self, **kwargs):
        values = dict(state_dir=self.state, transcript_path=self.path,
                      socket_path=self.env['HERDR_SOCKET_PATH'], now=NOW)
        values.update(kwargs)
        return status.read_loop_status(self.agent, 10, lambda pid: 100, **values)

    def directory(self):
        return self.state / 'loop-status' / hashlib.sha256(SESSION.encode()).hexdigest()

    def record(self):
        return json.loads((self.directory() / 'snapshot.json').read_bytes())

    def change_record(self, **kwargs):
        raw = self.record()
        raw.update(kwargs)
        (self.directory() / 'snapshot.json').write_text(json.dumps(raw))

    def invalidate(self, event='UserPromptSubmit', order=None):
        self.event_processes(self.order + 10 if order is None else order)
        payload = dict(hook_event_name=event, session_id=SESSION)
        return self.capture(payload)

    def test_constructor_missing_state_and_reader_are_inert(self):
        self.state.rmdir()
        self.assertEqual(self.read(), {})
        self.assertFalse(self.state.exists())

    def assertUnverified(self, count=2, **kwargs):
        result = self.read(**kwargs)
        self.assertEqual(set(result), {'pending', 'count', 'observed_at', 'verified'})
        self.assertEqual((result['pending'], result['count'], result['verified']),
                         (count > 0, count, False))
        return result

    def observation(self, **kwargs):
        options = dict(state_dir=self.state, transcript_path=self.path,
                       socket_path=self.env['HERDR_SOCKET_PATH'], now=NOW)
        options.update(kwargs)
        return status.read_loop_observation(self.agent, 10, lambda pid: 100, **options)

    def test_preflight_is_inert_bounded_and_never_proves_identity(self):
        self.assertFalse(status.has_snapshot(SESSION, self.state, now=NOW))
        self.assertFalse((self.state / 'loop-status').exists())
        self.assertTrue(self.capture())
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW))
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW + 1000000))
        self.assertTrue(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW + 31))
        self.assertFalse(status.has_snapshot(OTHER, self.state, now=NOW))
        self.assertFalse(status.has_snapshot('../unsafe', self.state, now=NOW))
        self.invalidate()
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW))
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.change_record(binding={})
        self.assertFalse(status.has_snapshot(SESSION, self.state, now=NOW))
        self.assertEqual(self.read(), {})

    def test_authoritative_counts_zero_and_private_allowlist(self):
        self.assertTrue(self.capture())
        result = self.read()
        self.assertEqual(result, dict(pending=True, count=2, verified=True,
                                     observed_at='2027-01-15T08:00:00+00:00'))
        raw = self.record()
        self.assertEqual(raw['version'], 2)
        self.assertEqual(raw['last_known']['count'], 2)
        self.assertEqual(set(raw['last_known']), {'count', 'source', 'observed_at', 'order'})
        self.assertEqual(raw['binding'], dict(server='example', pane='w1:p2',
                                             socket='/tmp/synthetic/herdr.sock',
                                             pid=10, start=100, uid=os.getuid(), boot=status._boot_id()))
        saved = (self.directory() / 'snapshot.json').read_text()
        for secret in ['private', 'cron-1', '*/5', 'cron-2', SESSION, str(self.path),
                       'last_assistant_message', 'background_tasks', 'prompt']:
            self.assertNotIn(secret, saved)
        for path in (self.state / 'loop-status', self.directory()):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        for path in (self.directory() / 'lock', self.directory() / 'snapshot.json'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.event_processes(220)
        self.payload['session_crons'] = []
        self.assertTrue(self.capture())
        self.assertEqual(self.read(), dict(pending=False, count=0, verified=True,
                                         observed_at=result['observed_at']))
        self.assertUnverified(count=0, now=NOW + 1000000)
        self.invalidate()
        self.assertUnverified(count=0)
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW + 1000000))

    def test_missing_array_is_unknown_not_empty(self):
        self.assertTrue(self.capture())
        self.event_processes(220)
        del self.payload['session_crons']
        self.assertTrue(self.capture())
        self.assertEqual(self.record()['state'], 'unknown')
        self.assertNotIn('count', self.record())
        self.assertEqual(self.record()['last_known']['count'], 2)
        self.assertUnverified()

    def test_invalid_cron_shapes_are_unknown_not_partial(self):
        invalid = [None, {}, True, '[]', [None], [dict(id='x', schedule='x')],
                   [dict(id='x', schedule='x', recurring=1)],
                   [dict(id='x', schedule='x', recurring=False)] * 2,
                   [dict(id='x', schedule='x\n', recurring=True)],
                   [dict(id=str(n), schedule='* * * * *', recurring=True)
                    for n in range(status.MAX_CRONS + 1)]]
        for index, crons in enumerate(invalid):
            with self.subTest(crons=index):
                self.event_processes(200 + index * 10)
                self.payload['session_crons'] = crons
                self.assertTrue(self.capture())
                self.assertEqual(self.read(), {})

    def test_invalid_arrays_retain_minimized_last_known_without_manufacturing_freshness(self):
        self.assertTrue(self.capture())
        before = self.record()['last_known']
        for index, crons in enumerate((None, {}, '[]', [None],
                                      [dict(id='x', schedule='*', recurring=1)])):
            self.event_processes(220 + index * 10)
            self.payload['session_crons'] = crons
            self.assertTrue(self.capture())
            self.assertEqual(self.record()['last_known'], before)
            self.assertUnverified()
        self.event_processes(300)
        self.payload['session_crons'] = []
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        self.assertFalse(self.read()['pending'])

    def test_unknown_only_capture_has_no_historical_preflight_or_invented_zero(self):
        self.payload.pop('session_crons')
        self.assertTrue(self.capture())
        self.assertEqual(self.observation(), dict(state='unknown', fields={}))
        self.assertFalse(status.has_snapshot(SESSION, self.state, now=NOW + 1000000))
        self.invalidate('Interrupt')
        self.assertEqual(self.read(), {})
        self.assertNotIn('last_known', self.record())

    def test_lifecycle_clear_prevents_delayed_stop_and_end_requires_new_start(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate('SessionEnd', order=300))
        self.assertEqual(self.observation(), dict(state='reset', fields={}))
        self.assertEqual(self.record()['state'], 'cleared')
        self.assertNotIn('last_known', self.record())
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW + 1000000))
        self.event_processes(250)
        self.assertFalse(self.capture())
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('Interrupt', order=320))
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('SessionStart', order=330))
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(330)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(340)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        self.assertTrue(self.invalidate('SessionStart', order=350))
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(345)
        self.assertFalse(self.capture())
        self.assertEqual(self.read(), {})

    def test_validated_lifecycle_and_owner_resets_do_not_need_available_transcript(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate('SessionEnd', order=300))
        self.path.unlink()
        self.assertEqual(self.observation(), dict(state='reset', fields={}))
        self.assertEqual(self.observation(transcript_path=None), dict(state='reset', fields={}))
        self.path.write_text('replacement source')
        self.invalidate('SessionStart', order=310)
        self.event_processes(320)
        self.capture()
        self.path.unlink()
        self.assertEqual(self.observation()['state'], 'unknown')
        self.assertEqual(self.observation(socket_path='/tmp/another.sock')['state'], 'reset')
        self.assertEqual(status.read_loop_observation(self.agent, 10, lambda _: 101,
                         state_dir=self.state, transcript_path=None, now=NOW)['state'], 'reset')

    def test_equal_order_lifecycle_end_wins_start_and_cannot_revive(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate('SessionEnd', order=300))
        self.assertTrue(self.invalidate('SessionStart', order=300))
        self.assertEqual(self.record()['boundary'], dict(kind='end', order=300))
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')

    def test_contended_lifecycle_fence_resets_and_survives_newer_generic_events(self):
        self.assertTrue(self.capture())
        with (self.directory() / 'lock').open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertFalse(self.invalidate('SessionEnd', order=300))
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('PreToolUse', order=310))
        self.assertEqual(self.record()['boundary'], dict(kind='end', order=300))
        self.assertFalse(list(self.directory().glob('invalid.*')))
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(320)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('SessionStart', order=330))
        self.event_processes(340)
        self.payload['session_crons'] = []
        self.assertTrue(self.capture())
        self.assertEqual((self.read()['count'], self.read()['verified']), (0, True))

    def test_contended_lifecycle_fence_does_not_stat_concurrently_retired_entries(self):
        self.assertTrue(self.capture())
        # A publishing lock holder can retire a fence during another hook's
        # lock-free invalidation. The writer must not validate/stat that entry.
        with (self.directory() / 'lock').open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            with patch.object(status, '_fences', side_effect=FileNotFoundError('retired fence')) as scan:
                self.assertFalse(self.invalidate('SessionEnd', order=300))
                scan.assert_not_called()
        self.assertEqual(self.observation(), dict(state='reset', fields={}))
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')

    def test_start_fence_blocks_same_tick_and_newer_stop_can_reestablish(self):
        self.assertTrue(self.capture())
        with (self.directory() / 'lock').open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertFalse(self.invalidate('SessionStart', order=300))
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(300)
        self.assertTrue(self.capture())
        self.assertEqual(self.read(), {})
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])

    def test_legacy_snapshot_and_fence_cannot_block_a_new_boot(self):
        self.assertTrue(self.capture())
        binding = self.record()['binding']
        del binding['boot']
        self.change_record(binding=binding)
        self.assertUnverified()
        fence = self.directory() / ('invalid.900.100.' + status._owner(binding) + '.end')
        fence.touch(mode=0o600)
        self.assertEqual(self.observation()['state'], 'reset')
        for path in (fence, self.directory() / 'snapshot.json'):
            os.utime(path, (1, 1))
        self.assertEqual(self.observation()['state'], 'reset')
        self.process(10, 1, 20, comm='claude', env=self.env)
        self.event_processes(50)
        self.assertTrue(self.capture())
        self.assertFalse(fence.exists())
        self.assertEqual(self.record()['state'], 'known')

    def test_missed_stop_invalidates_until_a_strictly_newer_observation(self):
        self.assertTrue(self.capture())
        self.payload['session_crons'] = []
        self.event_processes(220)
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.capture()
        self.assertUnverified()
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.event_processes(210)
        self.order = 225  # Deliver the older hook without moving host uptime backward.
        self.assertFalse(self.capture())
        self.assertTrue(self.invalidate(order=230))
        self.assertUnverified()
        self.event_processes(240)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        self.assertEqual(self.read()['count'], 0)

    def test_recovery_uses_one_boot_sample_for_capture_and_pending_fence(self):
        self.assertTrue(self.capture())
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate(order=220)
        self.event_processes(230)
        boot = self.record()['binding']['boot']
        with patch.object(status, '_boot_id', side_effect=[boot, OSError('second read failed')]):
            self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        self.assertFalse(list(self.directory().glob('invalid.*')))

    def test_missed_end_during_boot_id_failure_still_requires_a_restart(self):
        self.assertTrue(self.capture())
        with patch.object(status, '_boot_id', side_effect=ValueError('malformed')):
            with self.assertRaises(ValueError):
                self.invalidate('SessionEnd', order=220)
        self.assertEqual(self.observation()['state'], 'reset')
        self.event_processes(230)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('SessionStart', order=240))
        self.event_processes(250)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])

    def test_missed_end_survives_clock_rollback_and_delayed_stop(self):
        self.assertTrue(self.capture())
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate('SessionEnd', order=220)
        (fence,) = self.directory().glob('invalid.*')
        future = status.time.time() + 3600
        os.utime(fence, (future, future))
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.event_processes(210)
        self.order = 225  # Deliver the older hook without moving host uptime backward.
        self.assertFalse(self.capture())
        self.event_processes(230)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('SessionStart', order=240))
        self.event_processes(250)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])

    def test_missed_end_cannot_bind_to_reused_owner_on_new_boot(self):
        with patch.object(status, '_boot_id', return_value='a' * 64):
            self.assertTrue(self.capture())
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate('SessionEnd', order=900)
        with patch.object(status, '_boot_id', return_value='b' * 64):
            self.event_processes(210)
            self.assertTrue(self.capture())
            self.assertTrue(self.read()['verified'])
            self.assertFalse(list(self.directory().glob('invalid.*')))

    def test_missed_end_after_reboot_cannot_use_prior_owners_boot(self):
        with patch.object(status, '_boot_id', return_value='a' * 64):
            self.assertTrue(self.capture())
        # Boot B reuses the entire owner tuple before publishing a snapshot.
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate('SessionEnd', order=220)
        with patch.object(status, '_boot_id', return_value='b' * 64):
            self.event_processes(210)
            self.order = 230  # Delayed Stop: the hook started before SessionEnd.
            self.assertFalse(self.capture())
            self.assertEqual(self.observation()['state'], 'reset')
            self.event_processes(240)
            self.assertTrue(self.capture())
            self.assertEqual(self.observation()['state'], 'reset')
            self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
            self.assertTrue(self.invalidate('SessionStart', order=250))
            self.event_processes(260)
            self.assertTrue(self.capture())
            self.assertTrue(self.read()['verified'])

    def test_first_missed_end_with_no_snapshot_cannot_precede_this_boot(self):
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate('SessionEnd', order=900)
        self.assertFalse((self.directory() / 'snapshot.json').exists())
        self.process(10, 1, 20, comm='claude', env=self.env)
        self.event_processes(50)  # The missed event exceeds the new host uptime.
        self.assertTrue(self.capture())
        self.assertTrue(status.read_loop_status(self.agent, 10, lambda _: 20,
                        state_dir=self.state, transcript_path=self.path, now=NOW)['verified'])
        self.assertFalse(list(self.directory().glob('invalid.*')))

    def test_first_missed_end_with_no_snapshot_survives_clock_correction(self):
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                self.invalidate('SessionEnd', order=220)
        (fence,) = self.directory().glob('invalid.*')
        os.utime(fence, (1, 1))
        self.event_processes(230)
        self.assertTrue(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertTrue(self.invalidate('SessionStart', order=240))
        self.event_processes(250)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])

    def test_future_legacy_fence_cannot_block_current_owner_after_clock_rollback(self):
        self.assertTrue(self.capture())
        fence = self.directory() / ('invalid.900.100.' + status._owner(self.record()['binding']) + '.end')
        fence.touch(mode=0o600)
        future = status.time.time() + 3600
        os.utime(fence, (future, future))
        self.assertUnverified()
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.event_processes(300)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        self.assertFalse(fence.exists())

    def test_future_legacy_snapshot_is_not_migrated_after_clock_rollback(self):
        self.assertTrue(self.capture())
        binding = self.record()['binding']
        del binding['boot']
        self.change_record(binding=binding)
        future = status.time.time() + 3600
        os.utime(self.directory() / 'snapshot.json', (future, future))
        self.assertEqual(self.observation()['state'], 'reset')
        self.process(10, 1, 20, comm='claude', env=self.env)
        self.event_processes(50)
        self.assertTrue(self.capture())
        self.assertEqual(self.record()['order'], 50)

    def test_unavailable_or_malformed_boot_identity_fails_closed(self):
        self.assertTrue(self.capture())
        before = self.record()
        with patch.object(status, '_boot_id', side_effect=OSError('unavailable')):
            self.assertEqual(self.observation()['state'], 'unknown')
            with self.assertRaises(OSError):
                self.capture()
        self.assertEqual(self.record(), before)
        self.change_record(binding=dict(before['binding'], boot='invalid'))
        self.assertEqual(self.observation()['state'], 'unknown')
        with self.assertRaises(ValueError):
            self.capture()

    def test_reboot_resets_coincident_pid_and_ticks_and_retires_prior_boot_fences(self):
        with patch.object(status, '_boot_id', return_value='a' * 64):
            self.assertTrue(self.capture())
            with (self.directory() / 'lock').open('rb') as stream:
                status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
                self.assertFalse(self.invalidate('SessionEnd', order=900))
        with patch.object(status, '_boot_id', return_value='b' * 64):
            self.process(10, 1, 20, comm='claude', env=self.env)
            self.event_processes(50)
            self.assertTrue(self.capture())
            self.assertFalse(list(self.directory().glob('invalid.*')))
            self.assertTrue(status.read_loop_status(self.agent, 10, lambda _: 20,
                            state_dir=self.state, transcript_path=self.path, now=NOW)['verified'])
        with patch.object(status, '_boot_id', return_value='c' * 64):
            self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
            self.assertEqual(status.read_loop_observation(self.agent, 10, lambda _: 20,
                             state_dir=self.state, transcript_path=self.path, now=NOW)['state'], 'reset')
            self.assertTrue(self.invalidate(order=60))
            self.assertNotIn('last_known', self.record())

    def test_changed_process_owner_clears_and_old_owner_cannot_take_session_back(self):
        self.event_processes(1000)
        self.assertTrue(self.capture())
        self.process(10, 1, 150, comm='claude', argv=['/opt/bin/claude'], env=self.env)
        # New owner starts later, but its hook is older than the previous
        # owner's late hook. Cross-owner event order must not reject a handoff.
        self.assertTrue(self.invalidate('PreToolUse', order=300))
        self.assertEqual(self.record()['binding']['start'], 150)
        self.assertEqual(self.record()['state'], 'cleared')
        self.assertEqual(self.observation()['state'], 'reset')
        self.assertNotIn('last_known', self.record())
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertEqual(status.read_loop_status(self.agent, 10, lambda _: 150,
                         state_dir=self.state, transcript_path=self.path, now=NOW)['verified'], True)
        self.process(10, 1, 100, comm='claude', argv=['/opt/bin/claude'], env=self.env)
        self.event_processes(1100)
        self.assertFalse(self.capture())
        self.assertEqual(self.record()['binding']['start'], 150)
        self.assertEqual(self.observation()['state'], 'reset')

    def test_same_process_cannot_move_to_different_binding_or_equal_start_owner(self):
        self.assertTrue(self.capture())
        before = self.record()
        self.env['HERDR_PANE_ID'] = 'w1:p3'
        self.process(10, 1, 100, comm='claude', env=self.env)
        self.event_processes(300)
        self.assertFalse(self.capture())
        self.assertEqual(self.record(), before)
        self.process(11, 1, 100, comm='claude', env=self.env)
        self.process(20, 11, 310)
        self.process(30, 20, 315)
        self.order = 310
        self.assertFalse(self.capture())
        self.assertEqual(self.record(), before)

    def test_new_owner_contention_fence_clears_even_before_new_owner_publishes(self):
        self.assertTrue(self.capture())
        self.process(10, 1, 150, comm='claude', env=self.env)
        with (self.directory() / 'lock').open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertFalse(self.invalidate('PreToolUse', order=300))
        self.assertEqual(self.observation()['state'], 'reset')
        self.process(10, 1, 100, comm='claude', env=self.env)
        self.event_processes(400)
        self.assertFalse(self.capture())
        self.assertEqual(self.observation()['state'], 'reset')
        self.process(10, 1, 150, comm='claude', env=self.env)
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertFalse(list(self.directory().glob('invalid.*')))
        self.assertTrue(status.read_loop_status(self.agent, 10, lambda _: 150,
                        state_dir=self.state, transcript_path=self.path, now=NOW)['verified'])

    def test_legacy_v1_known_is_last_known_never_fresh_and_unknown_has_no_counts(self):
        self.assertTrue(self.capture())
        current = self.record()
        known = current['last_known']
        del current['binding']['boot']  # Original v1 files did not carry a boot identity.
        legacy = dict(version=1, state='known', binding=current['binding'],
                      source=known['source'], observed_at=known['observed_at'], order=current['order'],
                      nonce=current['nonce'], count=2, fixed_recurring_count=1, one_shot_count=1)
        path = self.directory() / 'snapshot.json'
        path.write_text(json.dumps(legacy))
        self.assertUnverified()
        self.assertUnverified(now=NOW + 1000000)
        self.assertTrue(status.has_snapshot(SESSION, self.state, now=NOW))
        self.assertFalse(status.has_recent_snapshot(SESSION, self.state, now=NOW))
        self.assertTrue(self.invalidate())
        self.assertEqual(self.record()['version'], 2)
        self.assertEqual(self.record()['last_known'], known)
        self.assertUnverified()
        self.event_processes(300)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['verified'])
        legacy['state'] = 'unknown'
        path.write_text(json.dumps(legacy))
        self.assertEqual(self.read(), {})
        self.assertFalse(status.has_snapshot(SESSION, self.state, now=NOW))
        legacy['state'] = 'known'
        for changes in (dict(count=True), dict(count=1), dict(one_shot_count=-1),
                        dict(fixed_recurring_count='1'), dict(source='bad')):
            path.write_text(json.dumps(dict(legacy, **changes)))
            self.assertEqual(self.observation()['state'], 'unknown')
            self.assertFalse(status.has_snapshot(SESSION, self.state, now=NOW))

    def test_observation_envelope_distinguishes_temporary_unknown_and_binding_reset(self):
        self.assertEqual(self.observation(), dict(state='unknown', fields={}))
        self.assertTrue(self.capture())
        observed = self.observation()
        self.assertEqual(set(observed), {'state', 'fields'})
        self.assertEqual(observed, dict(state='observed', fields=self.read()))
        with (self.directory() / 'lock').open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertEqual(self.observation(), dict(state='unknown', fields={}))
        self.assertEqual(self.observation(socket_path='/tmp/another.sock'), dict(state='reset', fields={}))
        self.assertEqual(status.read_loop_observation(self.agent, 10, lambda _: 101,
                         state_dir=self.state, transcript_path=self.path, now=NOW)['state'], 'reset')
        self.path.rename(self.path.with_suffix('.old'))
        self.assertEqual(self.observation()['state'], 'unknown')
        self.path.write_text('replacement inode')
        self.assertEqual(self.observation()['state'], 'reset')
        (self.directory() / 'snapshot.json').write_bytes(b'{')
        self.assertEqual(self.observation()['state'], 'unknown')

    def test_subagent_arrays_are_parent_scoped_and_ignored_without_state_creation(self):
        self.payload['hook_event_name'] = 'SubagentStop'
        self.assertFalse(self.capture())
        self.assertFalse((self.state / 'loop-status').exists())
        self.payload['hook_event_name'] = 'Stop'
        self.assertTrue(self.capture())
        before = (self.directory() / 'snapshot.json').read_bytes()
        self.event_processes(220)
        self.payload.update(hook_event_name='SubagentStop', session_crons=[])
        self.assertFalse(self.capture())
        self.assertEqual((self.directory() / 'snapshot.json').read_bytes(), before)
        self.assertTrue(self.read()['pending'])
        self.payload.update(hook_event_name='Stop', agent_id='synthetic-subagent')
        self.assertFalse(self.capture())

    def test_tool_working_interrupt_events_only_invalidate_verified_freshness(self):
        for index, event in enumerate(sorted(status._INVALIDATE - {'SessionStart', 'SessionEnd'})):
            with self.subTest(event=event):
                self.event_processes(200 + index * 30)
                self.assertTrue(self.capture())
                before = self.read()
                self.assertTrue(before['verified'])
                self.assertTrue(self.invalidate(event))
                self.assertEqual(self.read(), dict(before, verified=False))
        for index, name in enumerate(('CronCreate', 'CronDelete', 'ScheduleWakeup')):
            self.event_processes(1000 + index * 30)
            self.assertTrue(self.capture())
            payload = dict(hook_event_name='PostToolUse', session_id=SESSION,
                           tool_name=name, tool_input={'prompt':'private'})
            self.event_processes(self.order + 10)
            self.assertTrue(self.capture(payload))
            self.assertUnverified()

    def test_delayed_old_stop_cannot_replace_newer_invalidation(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate(order=300))
        self.event_processes(250)
        self.assertFalse(self.capture())
        self.assertEqual(self.record()['order'], 300)
        self.assertUnverified()
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['pending'])

    def test_authenticated_invalid_stop_suppresses_previous_snapshot(self):
        self.assertTrue(self.capture())
        self.event_processes(300)
        self.payload['transcript_path'] = 'relative-private-path'
        with self.assertRaises(ValueError):
            self.capture()
        self.assertUnverified()
        self.event_processes(310)
        self.payload['transcript_path'] = str(self.path)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['pending'])

    def test_fence_created_during_atomic_publish_still_suppresses_pending(self):
        self.assertTrue(self.capture())
        self.event_processes(300)
        original = status._save
        def concurrent_invalidation(directory, record):
            status._fence(directory, 310)
            original(directory, record)
        with patch.object(status, '_save', side_effect=concurrent_invalidation):
            self.assertTrue(self.capture())
        self.assertUnverified()

    def test_equal_tick_is_ambiguous_and_never_fresh(self):
        self.assertTrue(self.capture())
        self.payload['session_crons'] = []
        self.assertTrue(self.capture())
        self.assertUnverified()
        self.event_processes(220)
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate(order=220))
        self.assertUnverified(count=0)
        self.assertTrue(self.capture())
        self.assertUnverified(count=0)

    def test_orders_come_from_branch_not_delayed_python_descendant(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.invalidate(order=300))
        self.event_processes(250)
        self.process(30, 20, 900, comm='python')
        self.assertFalse(self.capture())
        self.assertUnverified()

    def test_contended_invalidation_persists_fence_and_reader_lock_never_waits(self):
        self.assertTrue(self.capture())
        lock = self.directory() / 'lock'
        inode = lock.stat().st_ino
        with lock.open('rb') as stream:
            status.fcntl.flock(stream, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertEqual(self.read(), {})
            self.assertFalse(self.invalidate(order=300))
        self.assertEqual(lock.stat().st_ino, inode)
        self.assertEqual(len(list(self.directory().glob('invalid.300.*'))), 1)
        self.assertUnverified()
        self.event_processes(250)
        self.assertFalse(self.capture())
        self.event_processes(310)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['pending'])
        self.assertFalse(list(self.directory().glob('invalid.300*')))

    def test_fence_overflow_is_permanent_unknown_not_unbounded_scanning(self):
        self.assertTrue(self.capture())
        with status._directory(self.state, SESSION) as directory:
            for number in range(status.MAX_ENTRIES):
                status._fence(directory, number + 300)
        self.assertEqual(self.read(), {})
        self.assertTrue((self.directory() / 'overflow').exists())
        self.assertLessEqual(len(list(self.directory().iterdir())), status.MAX_ENTRIES)
        self.event_processes(10000)
        with self.assertRaises(ValueError):
            self.capture()

    def test_exact_session_server_pane_terminal_cli_pid_and_start_binding(self):
        self.assertTrue(self.capture())
        for key, invalid in [('session', OTHER), ('server', 'another'), ('pane', 'w1:p3'),
                             ('terminal', ''), ('cli', 'other')]:
            with self.subTest(key=key):
                agent = dict(self.agent, **{key: invalid})
                self.assertEqual(status.read_loop_status(agent, 10, lambda pid: 100,
                                 state_dir=self.state, transcript_path=self.path, now=NOW), {})
        for pid, start in [(11, 100), (10, 101), (10, None), (True, 100), (10, True)]:
            self.assertEqual(status.read_loop_status(self.agent, pid, lambda pid: start,
                             state_dir=self.state, transcript_path=self.path, now=NOW), {})
        self.assertEqual(self.read(socket_path='/tmp/other.sock'), {})
        calls = iter([100, 101])
        self.assertEqual(status.read_loop_status(self.agent, 10, lambda pid: next(calls),
                         state_dir=self.state, transcript_path=self.path, now=NOW), {})

    def test_route_must_match_native_environment_no_server_name_guessing(self):
        for key in status._ROUTE:
            original = self.env.pop(key)
            with self.assertRaises(ValueError):
                self.capture()
            self.env[key] = original
        self.env['HERDR_SESSION'] = 'other'
        with self.assertRaises(ValueError):
            self.capture()
        self.assertFalse((self.state / 'loop-status').exists())

    def test_process_name_or_actual_argv_binary_not_arbitrary_shell_text(self):
        self.process(10, 1, 100, comm='native-title', argv=['/opt/bin/claude'], env=self.env)
        self.assertTrue(self.capture())
        self.event_processes(220)
        self.process(10, 1, 100, comm='claude', argv=['/opt/native/renamed'], env=self.env)
        self.assertTrue(self.capture())
        self.process(10, 1, 100, comm='bash', argv=['bash', '-c', 'claude'], env=self.env)
        with self.assertRaises(ValueError):
            self.capture()

    def test_process_parsing_zombies_cycles_and_ancestry_are_rejected(self):
        for value in ['garbage', '10 (claude) Z 1 ' + '0 ' * 17 + '100',
                      '11 (claude) S 1 ' + '0 ' * 17 + '100']:
            (self.proc / '10' / 'stat').write_text(value)
            with self.assertRaises((ValueError, OSError)):
                self.capture()
        self.process(10, 1, 100, comm='claude', env=self.env)
        self.process(20, 30, 200)
        with self.assertRaises(ValueError):
            self.capture()

    def test_delayed_hook_cannot_refresh_old_observation_time(self):
        with patch.object(status.time, 'clock_gettime', return_value=float(self.order + 31)):
            self.assertTrue(self.capture())
        self.assertEqual(self.record()['last_known']['observed_at'], NOW - 31)
        self.assertUnverified()
        self.event_processes(300)
        with patch.object(status.time, 'clock_gettime', return_value=float(self.order + 20)):
            self.assertTrue(self.capture())
        self.assertTrue(self.read(now=NOW + 10)['verified'])
        self.assertUnverified(now=NOW + 10.001)

    def test_ttl_future_and_invalid_times_fail_closed(self):
        self.assertTrue(self.capture())
        self.assertTrue(self.read(now=NOW + 30)['verified'])
        self.assertUnverified(now=NOW + 30.001)
        self.assertUnverified(now=NOW + 1000000)
        self.assertUnverified(now=NOW + 31, max_age=600)
        self.assertEqual(self.read(now=NOW - 0.001), {})
        for value in (True, '30', -1, float('inf'), float('nan'), 601):
            self.assertEqual(self.read(max_age=value), {})
        for value in (None, True, 'bad', -1, float('inf'), float('nan')):
            known = dict(self.record()['last_known'], observed_at=value)
            self.change_record(last_known=known)
            self.assertEqual(self.read(), {})
        for value in (True, 'bad', -1, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                self.capture(now=value)

    def test_source_identity_filename_and_inode_are_verified_without_reading_content(self):
        self.assertTrue(self.capture())
        self.path.write_text('different private contents, same inode\n')
        self.assertTrue(self.read()['pending'])
        original = self.path.with_suffix('.old')
        self.path.rename(original)
        self.path.write_text('replacement inode')
        self.assertEqual(self.read(), {})
        self.event_processes(220)
        self.assertTrue(self.capture())
        self.assertTrue(self.read()['pending'])
        self.payload['transcript_path'] = str(self.project / (OTHER + '.jsonl'))
        with self.assertRaises(ValueError):
            self.capture()

    def test_source_alias_is_supported_only_at_configured_root(self):
        alias = self.root / 'config-alias'
        alias.symlink_to(self.config, target_is_directory=True)
        alias_path = alias / 'projects' / self.project.name / self.path.name
        self.payload['transcript_path'] = str(alias_path)
        self.assertTrue(self.capture(config_dir=alias))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(alias)}):
            self.assertTrue(self.read(transcript_path=alias_path)['pending'])
        self.project.rename(self.config / 'projects' / 'moved')
        self.project.symlink_to(self.config / 'projects' / 'moved', target_is_directory=True)
        self.assertEqual(self.read(), {})

    def test_source_fifo_symlink_hardlink_and_symlink_ancestor_are_rejected(self):
        for kind in ('fifo', 'symlink', 'hardlink', 'ancestor'):
            with self.subTest(kind=kind):
                original = self.path.read_bytes()
                self.path.unlink()
                backing = self.root / ('backing-' + kind)
                backing.write_bytes(original)
                if kind == 'fifo':
                    os.mkfifo(self.path, 0o600)
                elif kind == 'symlink':
                    self.path.symlink_to(backing)
                elif kind == 'hardlink':
                    os.link(backing, self.path)
                else:
                    self.path.write_bytes(original)
                    real = self.project.with_name('real-project')
                    self.project.rename(real)
                    self.project.symlink_to(real, target_is_directory=True)
                with self.assertRaises((ValueError, OSError)):
                    self.capture()
                self.assertEqual(self.read(), {})
                if kind == 'ancestor':
                    self.project.unlink()
                    real.rename(self.project)
                self.path.unlink()
                self.path.write_bytes(original)

    def test_private_state_root_modes_home_and_symlink_ancestors(self):
        self.state.chmod(0o755)
        with self.assertRaises(ValueError):
            self.capture()
        self.assertEqual(self.read(), {})
        self.state.chmod(0o700)
        with patch.object(status.Path, 'home', return_value=self.root):
            with self.assertRaises(ValueError):
                self.capture()
        self.state.rmdir()
        real = self.root / 'real-state'
        real.mkdir(mode=0o700)
        self.state.symlink_to(real, target_is_directory=True)
        with self.assertRaises(OSError):
            self.capture()
        self.assertEqual(self.read(), {})
        self.state.unlink()
        self.state.mkdir(mode=0o700)
        with patch.object(status.os, 'getuid', return_value=os.getuid() + 1):
            with self.assertRaises(ValueError):
                self.capture()

    def test_state_and_lock_unsafe_nodes_rejected_without_blocking(self):
        self.assertTrue(self.capture())
        for filename in ('snapshot.json', 'lock'):
            path = self.directory() / filename
            original = path.read_bytes()
            for kind in ('symlink', 'hardlink', 'fifo', 'mode', 'oversized'):
                with self.subTest(filename=filename, kind=kind):
                    path.unlink()
                    backing = self.root / (filename + '-' + kind)
                    backing.write_bytes(original)
                    backing.chmod(0o600)
                    if kind == 'symlink':
                        path.symlink_to(backing)
                    elif kind == 'hardlink':
                        os.link(backing, path)
                    elif kind == 'fifo':
                        os.mkfifo(path, 0o600)
                    else:
                        path.write_bytes(original if kind == 'mode' else b'x' * (status.MAX_STATE + 1))
                        path.chmod(0o644 if kind == 'mode' else 0o600)
                    self.assertEqual(self.read(), {})
                    with self.assertRaises((ValueError, OSError)):
                        self.capture()
                    path.unlink()
                    path.write_bytes(original)
                    path.chmod(0o600)

    def test_malformed_duplicate_nonfinite_and_invalid_count_state_is_unknown(self):
        self.assertTrue(self.capture())
        path = self.directory() / 'snapshot.json'
        original = path.read_bytes()
        for invalid in (b'{', b'[]', b'{}', b'{"version":1,"version":1}', b'{"x":NaN}'):
            path.write_bytes(invalid)
            self.assertEqual(self.read(), {})
            with self.assertRaises(ValueError):
                self.capture()
        path.write_bytes(original)
        for changes in [dict(order=True), dict(nonce='bad'), dict(binding={}),
                        dict(last_known={}), dict(state='cleared'),
                        dict(boundary={'kind': 'end', 'order': 300})]:
            path.write_bytes(original)
            self.change_record(**changes)
            self.assertEqual(self.read(), {})
        for changes in [dict(count=True), dict(count=-1), dict(count=51), dict(source='wrong'),
                        dict(order=True), dict(order=201), dict(extra='private')]:
            path.write_bytes(original)
            self.change_record(last_known=dict(self.record()['last_known'], **changes))
            self.assertEqual(self.read(), {})

    def test_capture_rejects_event_override_session_and_payload_errors(self):
        for payload in (None, [], {}, dict(self.payload, session_id='A0000000-0000-4000-8000-000000000001'),
                        dict(self.payload, session_id='not-uuid')):
            if payload is None:
                payload = []
            with self.assertRaises((ValueError, OSError)):
                self.capture(payload)
        with self.assertRaises(ValueError):
            self.capture(event='UserPromptSubmit')
        self.assertFalse((self.state / 'loop-status').exists())


class MainTests(unittest.TestCase):
    def invoke(self, data, arguments=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(data), encoding='utf-8')
        with patch.object(status.sys, 'stdin', stdin), redirect_stdout(stdout), redirect_stderr(stderr), \
                patch.object(status, 'capture', return_value=True) as capture:
            result = status.main(['--state-dir', '/tmp/synthetic-state'] if arguments is None else arguments)
        self.assertEqual((result, stdout.getvalue(), stderr.getvalue()), (0, '', ''))
        return capture

    def test_valid_json_and_explicit_event_with_silent_zero_exit(self):
        capture = self.invoke(b'{"hook_event_name":"Stop"}',
                              ['--state-dir', '/tmp/synthetic-state', '--event', 'Stop'])
        capture.assert_called_once_with({'hook_event_name':'Stop'}, '/tmp/synthetic-state', event='Stop')

    def test_bounded_strict_input_never_outputs_private_data(self):
        for data in (b'x' * (status.MAX_INPUT + 1), b'{', b'[]', b'{"x":1,"x":2}',
                     b'{"x":NaN}', b'\xff', b'\xff\xfe{\x00}\x00'):
            self.invoke(data).assert_not_called()
        for arguments in ([], ['--help'], ['--unknown', 'private'], ['--event', 'Stop']):
            self.invoke(b'{}', arguments).assert_not_called()

    def test_capture_failures_cannot_block_native_work_or_disclose_data(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(b'{}'), encoding='utf-8')
        with patch.object(status.sys, 'stdin', stdin), redirect_stdout(stdout), redirect_stderr(stderr), \
                patch.object(status, 'capture', side_effect=ValueError('private data')):
            self.assertEqual(status.main(['--state-dir', '/tmp/synthetic-state']), 0)
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ('', ''))


if __name__ == '__main__':
    unittest.main()
