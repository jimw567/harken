"""Display-only background shell hints: synthetic provider responses, no live CLI."""
import concurrent.futures
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('harken_background_tests', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


def agent(**extra):
    return dict(id='a' * 64, server='fixture', pane='w1:p1', terminal='term_abc123', session='00000000-0000-4000-8000-000000000001',
                cli='claude', status='idle', **extra)


def pane(**extra):
    value = dict(agent='claude', pane_id='w1:p1', terminal_id='term_abc123',
                 agent_session={'kind': 'id', 'value': '00000000-0000-4000-8000-000000000001'},
                 scroll={'offset_from_bottom': 0})
    value.update(extra)
    return {'pane': value}


def footer(count=1):
    return '\u23f5\u23f5 bypass permissions on \u00b7 ' + str(count) + (' shell' if count == 1 else ' shells') + ' \u00b7 \u2193 to manage'


class FooterTests(unittest.TestCase):
    def test_live_footer_counts_and_ansi(self):
        for count in (1, 2, 10, 999):
            self.assertEqual(server.background_shell_count('\u2500\u2500\n\u276f\n\n  ' + footer(count) + '\n'), count)
        self.assertEqual(server.background_shell_count('\x1b[31m' + footer(2) + '\x1b[0m'), 2)
        self.assertEqual(server.background_shell_count(footer().replace('bypass permissions on', 'accept edits on')), 1)
        self.assertEqual(server.background_shell_count('? for shortcuts \u00b7 2 shells'), 2)
        self.assertEqual(server.background_shell_count('\u23f8 plan mode on \u00b7 2 shells'), 2)

    def test_prose_history_missing_or_malformed_is_unknown(self):
        for text in ('1 shell still running', 'Worked for 2m \u00b7 1 shell still running',
                     'The build has 2 shells', footer() + '\nordinary prompt',
                     footer(0), footer(-1), footer(1000), footer('01'),
                     footer('true'), footer('1.5'), footer() + ' \u00b7 2 shells',
                     '\u23f5\u23f5 bypass permissions on', None, 'x' * 32769):
            with self.subTest(text=text):
                self.assertIsNone(server.background_shell_count(text))

    def test_bound_visible_read_and_revalidated_identity(self):
        with patch.object(server, 'run', side_effect=[pane(), pane()]) as query, patch.object(server.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=footer(2))) as read:
            self.assertEqual(server.live_background_shell_count(agent()), 2)
        self.assertEqual(query.call_count, 2)
        self.assertEqual(read.call_args.args[0], ['herdr', '--session', 'fixture', 'agent', 'read', 'w1:p1', '--source', 'visible', '--lines', '8', '--format', 'text'])
        self.assertEqual(read.call_args.kwargs['timeout'], 1)

    def test_replaced_identity_scrollback_and_read_failure_omit_hint(self):
        replacements = [pane(terminal_id='replacement'), pane(pane_id='p2'), pane(agent='codex'),
                        pane(agent_session={'kind': 'id', 'value': 'session-two'}),
                        pane(agent_session={'kind': 'unknown'}), pane(scroll={'offset_from_bottom': 1}),
                        pane(scroll={}), pane(scroll={'offset_from_bottom': False})]
        for other in replacements:
            for snapshots in ([other], [pane(), other]):
                with self.subTest(other=other, snapshots=len(snapshots)), patch.object(server, 'run', side_effect=snapshots), patch.object(server.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=footer())):
                    self.assertIsNone(server.live_background_shell_count(agent()))
        with patch.object(server, 'run', return_value=pane()), patch.object(server.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stdout=footer())):
            self.assertIsNone(server.live_background_shell_count(agent()))


class FakePool:
    def __init__(self):
        self.jobs = []

    def submit(self, function, value):
        future = concurrent.futures.Future()
        self.jobs.append((future, function, value))
        return future


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.pool = FakePool()
        self.now = 100
        self.clock = patch.object(server.time, 'monotonic', side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        with patch.object(server, 'ThreadPoolExecutor', return_value=self.pool):
            self.index = server.BackgroundShellIndex()

    def rows(self, *agents):
        return self.index.decorate(server.thread_registry.Discovery(agents, complete=False))

    def test_nonblocking_poll_and_raw_status_unchanged(self):
        original = agent()
        rows = self.rows(original)
        self.assertNotIn('background_shells', rows[0])
        self.assertFalse(rows.complete)
        self.assertEqual(len(self.pool.jobs), 1)
        self.pool.jobs[0][0].set_result((2, self.now))
        decorated = self.rows(original)[0]
        self.assertEqual(decorated['background_shells'], 2)
        self.assertEqual(decorated['status'], 'idle')
        self.assertNotIn('background_shells', original)
        self.assertEqual(len(self.pool.jobs), 1, 'No duplicate in-flight or too-frequent reads')

    def test_stale_failed_missing_and_finished_counts_never_stick(self):
        a = agent()
        self.rows(a)
        self.pool.jobs[0][0].set_result((1, self.now))
        self.assertEqual(self.rows(a)[0]['background_shells'], 1)
        self.now += 3
        self.rows(a)
        self.assertEqual(len(self.pool.jobs), 2)
        self.now += 3
        self.assertNotIn('background_shells', self.rows(a)[0], 'Outstanding sample cannot keep stale count')
        self.pool.jobs[1][0].set_result((None, self.now))
        self.assertNotIn('background_shells', self.rows(a)[0])
        self.now += 3
        self.rows(a)
        self.pool.jobs[-1][0].set_exception(ValueError('Synthetic missing pane'))
        self.assertNotIn('background_shells', self.rows(a)[0])

    def test_late_result_cannot_rebind_session_or_outlive_sample(self):
        a = agent()
        self.rows(a)
        replacement = dict(a, session='replacement')
        self.pool.jobs[0][0].set_result((1, self.now))
        self.assertNotIn('background_shells', self.rows(replacement)[0])
        self.assertEqual(len(self.pool.jobs), 2)
        self.now += 7
        self.pool.jobs[1][0].set_result((3, self.now - 7))
        self.assertNotIn('background_shells', self.rows(replacement)[0])

    def test_unsupported_provider_and_injected_values_omitted(self):
        for cli in ('codex', 'unknown'):
            row = dict(agent(), cli=cli, background_shells=4)
            self.assertNotIn('background_shells', self.rows(row)[0])
        self.assertEqual(self.pool.jobs, [])
        self.rows(agent(background_shells=99))
        self.pool.jobs[0][0].set_result((True, self.now))
        self.assertNotIn('background_shells', self.rows(agent())[0])

    def test_admission_is_fair_when_poll_exceeds_refresh_interval(self):
        agents = [dict(agent(), id=str(i), pane=str(i)) for i in range(50)]
        self.rows(*agents)
        for future, _, _ in self.pool.jobs:
            future.set_result((1, self.now))
        self.now += 4
        self.rows(*agents)
        next_ids = [value['id'] for _, _, value in self.pool.jobs[32:]]
        self.assertEqual(next_ids[:18], [str(i) for i in range(32, 50)], 'Never-sampled rows precede eligible early rows')
        self.assertEqual(len(next_ids), 32)

    def test_queue_is_bounded_and_absent_threads_purge_cache(self):
        agents = [dict(agent(), id=str(i), pane=str(i)) for i in range(50)]
        self.rows(*agents)
        self.assertEqual(len(self.pool.jobs), 32)
        for future, _, _ in self.pool.jobs:
            future.set_result((1, self.now))
        self.rows()
        self.assertEqual(self.index.cache, {})
        self.assertEqual(self.index.pending, {})


if __name__ == '__main__':
    unittest.main()
