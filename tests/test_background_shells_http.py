"""Compact shell-count metadata over authenticated HTTP, with fake provider reads."""
import importlib.util
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('background_http_fixture', Path(__file__).with_name('test_thread_registry.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


class BackgroundShellHTTPTests(unittest.TestCase):
    def test_count_delivered_only_for_current_authorized_binding(self):
        allowed = fixture.agent(1)
        excluded = fixture.agent(2)
        rows = [allowed, excluded]
        sampled = threading.Event()
        calls = []

        def sample(agent):
            calls.append(dict(agent))
            sampled.set()
            return 2, server.time.monotonic()

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(server.BackgroundShellIndex, '_sample', side_effect=sample), fixture.running_server(directory, rows, allowed=[allowed['session']]) as request:
                self.assertEqual(request(authorized=False)[0], 401)
                self.assertEqual(calls, [], 'Unauthorized HTTP cannot collect footer hints')
                status, first = request()
                self.assertEqual(status, 200)
                self.assertEqual(len(first['threads']), 1)
                self.assertTrue(sampled.wait(2))
                status, second = request()
                self.assertEqual(status, 200)
                result = second['threads'][0]
                self.assertEqual(result['background_shells'], 2)
                self.assertEqual(result['status'], 'idle')
                self.assertEqual(result['id'], allowed['id'])
                self.assertNotIn('session', result)
                self.assertNotIn('terminal', result)
                self.assertEqual([call['id'] for call in calls], [allowed['id']], 'Only authorized rows are sampled')
                rows[0] = dict(allowed, session='replacement-session')
                replacement = request()[1]['threads'][0]
                self.assertNotIn('background_shells', replacement, 'Replacement session cannot inherit display evidence')
                self.assertEqual(replacement['status'], 'idle')

    def test_collection_failure_is_display_only(self):
        row = fixture.agent()
        sampled = threading.Event()

        def sample(agent):
            sampled.set()
            raise ValueError('Synthetic unsupported footer')

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(server.BackgroundShellIndex, '_sample', side_effect=sample), fixture.running_server(directory, [row], discover_all=True) as request:
                self.assertEqual(request()[0], 200)
                self.assertTrue(sampled.wait(2))
                code, body = request()
                self.assertEqual(code, 200)
                self.assertNotIn('background_shells', body['threads'][0])
                self.assertEqual(body['threads'][0]['status'], 'idle')


if __name__ == '__main__':
    unittest.main()
