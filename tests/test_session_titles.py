"""Exact-session display-title fallback; synthetic files and Herdr only."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('harken_title_tests', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class SessionTitleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.project = self.home / '.claude/projects/fixture'
        self.project.mkdir(parents=True)
        self.session = str(uuid.uuid4())
        self.source = self.project / (self.session + '.jsonl')
        self.home_patch = patch.object(server.Path, 'home', return_value=self.home)
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        server.saved_session_title.cache_clear()

    def row(self, kind, title, **extra):
        field = 'customTitle' if kind == 'custom-title' else 'aiTitle'
        return dict(type=kind, sessionId=self.session, **{field: title}, **extra)

    def write(self, *rows):
        self.source.write_text(''.join(json.dumps(row) + '\n' for row in rows))

    def title(self, agent=None):
        return server.claude_session_title(agent or {}, self.session)

    def test_live_title_wins_without_saved_history_scan(self):
        with patch.object(server.Path, 'glob', side_effect=AssertionError('No history read')):
            self.assertEqual(self.title({'terminal_title_stripped': 'Live title'}), 'Live title')

    def test_custom_name_wins_over_newer_ai_title_and_latest_rename_wins(self):
        self.write(self.row('custom-title', 'Original'), self.row('ai-title', 'Automatic'),
                   self.row('custom-title', 'Renamed'), self.row('ai-title', 'New automatic'))
        self.assertEqual(self.title(), 'Renamed')
        self.write(self.row('ai-title', 'Automatic only'))
        self.assertEqual(self.title(), 'Automatic only')
        self.write(self.row('custom-title', '\x1b[31mSafe name\x1b[0m'))
        self.assertEqual(self.title(), 'Safe name')

    def test_missing_wrong_session_sidechain_invalid_and_ambiguous_do_not_guess(self):
        self.assertEqual(self.title(), 'Untitled session')
        wrong = self.row('custom-title', 'Wrong session'); wrong['sessionId'] = str(uuid.uuid4())
        self.write(wrong, self.row('custom-title', 'Sidechain', isSidechain=True),
                   {'type': 'custom-title', 'customTitle': 'No session identity'},
                   self.row('ai-title', ''), self.row('custom-title', 'x' * 4097),
                   {'type': 'user', 'sessionId': self.session, 'customTitle': 'Prompt is not metadata'})
        self.assertEqual(self.title(), 'Untitled session')
        self.write(self.row('custom-title', 'Exact'))
        second = self.home / '.claude/projects/other'
        second.mkdir(); (second / self.source.name).write_bytes(self.source.read_bytes())
        self.assertEqual(self.title(), 'Untitled session')
        self.assertEqual(server.claude_session_title({}, '../invalid'), 'Untitled session')

    def test_cache_reuses_unchanged_file_and_refreshes_after_rename_or_replace(self):
        self.write(self.row('custom-title', 'First'))
        self.assertEqual(self.title(), 'First')
        with patch.object(server.Path, 'open', side_effect=AssertionError('Cached file not reread')):
            self.assertEqual(self.title(), 'First')
        self.write(self.row('custom-title', 'Second'))
        self.assertEqual(self.title(), 'Second')
        replacement = self.project / 'replacement'
        replacement.write_text(json.dumps(self.row('custom-title', 'Replaced')) + '\n')
        os.replace(replacement, self.source)
        self.assertEqual(self.title(), 'Replaced')

    def test_bounded_head_tail_partial_records_and_changing_file_fail_closed(self):
        first = json.dumps(self.row('custom-title', 'Head name')).encode() + b'\n'
        last = json.dumps(self.row('ai-title', 'Tail automatic')).encode() + b'\n'
        self.source.write_bytes(first + b'x' * (3 * server.TITLE_WINDOW_BYTES) + b'\n' + last + b'{"type":')
        self.assertEqual(self.title(), 'Head name')
        with self.source.open('ab') as stream:
            stream.write(b'broken}\n' + json.dumps(self.row('custom-title', 'Tail rename')).encode() + b'\n')
        self.assertEqual(self.title(), 'Tail rename')
        stat = self.source.stat()
        self.assertIsNone(server.saved_session_title(str(self.source), self.session, (stat.st_dev, stat.st_ino, 0, stat.st_mtime_ns, stat.st_ctime_ns)))

    def test_discovery_compares_live_sources_only_for_the_same_binding(self):
        self.write(self.row('ai-title', 'Saved'))
        agent = dict(agent='claude', agent_session={'kind':'id', 'value':self.session},
                     pane_id='p1', terminal_id='t1', terminal_title_stripped='Native')
        codex = dict(agent='codex', pane_id='p2', terminal_id='t2', title='Not verified')
        current = dict(terminal_title_stripped='Other')
        titles = server.thread_names.AutoTitles()
        def observe():
            rows = server.discover()
            titles.observe(rows, complete=rows.complete)
            return [row['title'] for row in rows]
        with patch.object(server.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='name status\nfixture running\n')), \
             patch.object(server, 'run', return_value={'agents':[agent, codex]}), \
             patch.object(server.codex_adapter, 'binding', return_value=('codex:fixture', current)):
            self.assertEqual(observe(), ['Native','Other'])
            agent['title'] = '\x1b[32mTemporary\x1b[0m'
            current['title'] = 'Short term'
            self.assertEqual(observe(), ['Temporary','Short term'])
            titles.observe([], complete=False)
            agent.update(agent_status='working', cwd='/changed', title='Temporary')
            self.assertEqual(observe(), ['Temporary','Short term'])
            agent['terminal_title_stripped'] = 'Later'
            current['terminal_title_stripped'] = 'Newer'
            self.assertEqual(observe(), ['Later','Newer'])
            for invalid in ('', None, 'x'*4097, 'bad\nlabel', {'malformed':True}):
                agent['title'] = invalid
                self.assertEqual(observe()[0], 'Later')
            agent['title'] = 'Temporary'
            self.assertEqual(observe()[0], 'Temporary')
            titles.observe([], complete=True)
            self.assertEqual(observe()[0], 'Temporary')
            agent.pop('terminal_title_stripped')
            agent.pop('title')
            self.assertEqual(observe()[0], 'Saved')

    def test_discovery_recovers_title_without_changing_identity_or_other_provider(self):
        self.write(self.row('ai-title', 'Recovered conversation'))
        agent = dict(agent='claude', agent_session={'kind': 'id', 'value': self.session},
                     pane_id='p1', terminal_id='t1', cwd='/fixture', agent_status='idle')
        with patch.object(server.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='name status\nfixture running\n')), patch.object(server, 'run', return_value={'agents': [agent]}):
            row = server.discover()[0]
        self.assertEqual(row['title'], 'Recovered conversation')
        self.assertEqual(row['session'], self.session)
        self.assertEqual((row['pane'], row['terminal']), ('p1', 't1'))
        self.assertEqual(row['id'], server.hashlib.sha256(('fixture\0p1\0t1\0' + self.session).encode()).hexdigest())


if __name__ == '__main__':
    unittest.main()
