import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location('harken_server', Path(__file__).with_name('server.py'))
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class TranscriptTests(unittest.TestCase):
    def parse(self, rows, suffix=b'', **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'session.jsonl'
            path.write_bytes(b''.join(json.dumps(r).encode() + b'\n' for r in rows) + suffix)
            return server.recent(path, **kwargs)

    def row(self, uid, parent, role, content):
        return {'uuid': uid, 'parentUuid': parent, 'type': role, 'message': {'content': content}}

    def test_command_envelope_is_clean_event(self):
        text = '<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args></command-args>'
        result = self.parse([self.row('cmd', None, 'user', text)])
        self.assertEqual(result['messages'][0]['text'], '/clear')
        self.assertEqual(result['messages'][0]['kind'], 'command')
        self.assertEqual(result['messages'][0]['role'], 'system')

    def test_assistant_command_envelopes_never_establish_user_provenance(self):
        for action in ('review', 'rereview'):
            with self.subTest(action=action):
                text = ('<command-name>/pr</command-name><command-message>pr</command-message>'
                        '<command-args>' + action + ' https://forge.example/team/project/pull/42</command-args>')
                rows = [self.row('question', None, 'user', 'Explain the command format'),
                        self.row('example', 'question', 'assistant', text),
                        self.row('result', 'example', 'assistant', 'A later assistant update')]
                messages = self.parse(rows)['messages']
                self.assertEqual(messages[1]['role'], 'assistant')
                self.assertNotIn('kind', messages[1])
                self.assertEqual(messages[1]['text'], text)
                self.assertFalse(any(message.get('kind') == 'command' for message in messages))

    def test_rename_ack_requires_exact_paired_local_stdout(self):
        name = 'My project'
        command = '<command-name>/rename</command-name><command-message>rename</command-message><command-args>' + name + '</command-args>'
        cmd = self.row('rename', None, 'user', command)
        stdout = '<local-command-stdout>Session renamed to: ' + name + '</local-command-stdout>'
        result = self.parse([cmd, self.row('output', 'rename', 'user', stdout)])
        self.assertEqual(len(result['messages']), 1)
        self.assertEqual(result['messages'][0]['command_ack'], 'Session renamed to: My project')
        for role, output, parent in [('assistant', stdout, 'rename'), ('user', stdout.replace(name, 'Other'), 'rename'),
                                     ('user', stdout + ' extra', 'rename'), ('user', stdout, 'wrong')]:
            with self.subTest(role=role, output=output, parent=parent):
                self.assertTrue(all('command_ack' not in message for message in self.parse([cmd, self.row('output', parent, role, output)])['messages']))
        self.assertEqual(self.parse([self.row('output', None, 'user', stdout)])['messages'], [])
        assistant = dict(cmd, type='assistant')
        self.assertTrue(all('command_ack' not in message for message in self.parse([assistant, self.row('output', 'rename', 'user', stdout)])['messages']))

    def test_command_envelope_tag_orders_and_strict_boundaries(self):
        from itertools import permutations
        fields = ['<command-message>pr</command-message>', '<command-name>/pr</command-name>',
                  '<command-args>review https://example.com/project/pull/73</command-args>']
        expected = '/pr review https://example.com/project/pull/73'
        for tags in permutations(fields):
            text = ' '.join(tags)
            result = self.parse([self.row('cmd', None, 'user', text)])
            self.assertEqual(result['messages'][0]['text'], expected)
            self.assertEqual(result['messages'][0]['kind'], 'command')
            self.assertTrue(server.command_envelope(text, expected, allowed_skills={'/pr'}))
            self.assertFalse(server.command_envelope(text, expected + ' extra', allowed_skills={'/pr'}))
        text = ' '.join(fields)
        for invalid in ('Example: ' + text, text + ' extra', text + fields[0], ' '.join(fields[:2]), text.replace('</command-args>', '</wrong>')):
            self.assertIsNone(server.parse_command_envelope(invalid))
            self.assertFalse(server.command_envelope(invalid, expected, allowed_skills={'/pr'}))

    def test_tool_activity_is_description_not_raw_command(self):
        row = self.row('a', None, 'assistant', [{'type':'tool_use', 'name':'Bash', 'input':{'description':'Run tests', 'command':'private command'}}])
        activity = self.parse([row])['activity']
        self.assertEqual(activity['text'], 'Tool: Bash - Run tests')
        self.assertNotIn('private command', activity['text'])

    def test_terminal_display_text_shared_cases(self):
        cases = json.loads((Path(__file__).parent / 'tests/display-text-cases.json').read_text())
        for case in cases:
            with self.subTest(name=case['name']):
                clean = server.display_text(case['input'])
                self.assertEqual(clean, case['output'])
                self.assertEqual(server.display_text(clean), clean)

    def test_terminal_output_cleaned_without_changing_transcript_or_ids(self):
        raw = '\x1b[2mCompacted\x1b[22m\r\n\tCode: \\x1b[31m\x00'
        rows = [self.row('prompt', None, 'user', 'Question'),
                self.row('answer', 'prompt', 'assistant', [{'type': 'text', 'text': raw}])]
        result = self.parse(rows)
        self.assertEqual(result['messages'][-1]['text'], 'Compacted\n\tCode: \\x1b[31m')
        self.assertEqual(result['messages'][-1]['id'], 'answer')
        self.assertEqual(result['activity']['text'], 'Assistant update: Compacted\n\tCode: \\x1b[31m')
        self.assertEqual(rows[-1]['message']['content'][0]['text'], raw)
        self.assertFalse(self.parse([self.row('empty', None, 'assistant', '\x1b[0m\x00')])['messages'])
        tool = self.row('tool', 'answer', 'assistant', [{'type': 'tool_use', 'name': 'Bash',
                        'input': {'description': '\x1b[32mRun tests\x1b[0m'}}])
        self.assertEqual(self.parse(rows + [tool])['activity']['text'], 'Tool: Bash - Run tests')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'session.jsonl'
            original = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
            path.write_bytes(original)
            server.recent(path)
            self.assertEqual(path.read_bytes(), original)

    def test_compaction_bookkeeping_is_hidden_without_breaking_active_chain(self):
        rows = [self.row('old', None, 'user', 'Before compaction'),
                dict(self.row('boundary', None, 'system', ''), subtype='compact_boundary'),
                dict(self.row('summary', 'boundary', 'user', 'Internal summary'), isCompactSummary=True),
                dict(self.row('command', 'summary', 'user',
                              '<command-name>/compact</command-name><command-message>compact</command-message><command-args></command-args>'),
                     timestamp=datetime.now(timezone.utc).isoformat()),
                self.row('stdout', 'command', 'user',
                         '\x1b[2m <local-command-stdout>Compacted; hook output</local-command-stdout>\x1b[22m'),
                self.row('caveat', 'stdout', 'user',
                         '<local-command-caveat>Internal command context</local-command-caveat>'),
                self.row('prompt', 'caveat', 'user', 'Next question'),
                self.row('answer', 'prompt', 'assistant', [{'type': 'text', 'text': 'Next answer'}])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'session.jsonl'
            original = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
            path.write_bytes(original)
            result = server.recent(path)
            self.assertEqual(path.read_bytes(), original)
        self.assertEqual([message['id'] for message in result['messages']], ['command', 'prompt', 'answer'])
        self.assertEqual(result['messages'][0]['text'], '/compact')
        self.assertEqual(result['messages'][0]['kind'], 'command')
        self.assertEqual(result['activity']['id'], 'answer')

    def test_internal_compaction_filters_handle_text_blocks_and_preserve_literal_examples(self):
        for role in ('user', 'assistant'):
            with self.subTest(role=role):
                rows = [self.row('prompt', None, 'user', 'Question'),
                        self.row('answer', 'prompt', 'assistant', [{'type': 'text', 'text': 'Answer'}]),
                        dict(self.row('summary', 'answer', role, [{'type': 'text', 'text': 'Internal summary'}]),
                             isCompactSummary=True),
                        self.row('stdout', 'summary', 'user', [{'type': 'text', 'text':
                                 ' \n<local-command-stdout>Internal output</local-command-stdout>'}])]
                result = self.parse(rows, limit=2)
                self.assertEqual([message['id'] for message in result['messages']], ['prompt', 'answer'])
                self.assertEqual(result['activity']['id'], 'answer')
        text = 'Example: <local-command-stdout>literal text</local-command-stdout>'
        self.assertEqual(self.parse([self.row('example', None, 'user', text)])['messages'][0]['text'], text)
        self.assertEqual(self.parse([self.row('ordinary', None, 'user', 'Internal summary')])['messages'][0]['text'],
                         'Internal summary')

    def test_model_from_latest_active_assistant(self):
        a = self.row('a', None, 'assistant', 'first'); a['message']['model'] = 'model-one'
        b = self.row('b', 'a', 'assistant', 'other branch'); b['message']['model'] = 'wrong-model'
        c = self.row('c', 'a', 'assistant', 'current'); c['message']['model'] = 'model-two'
        d = self.row('d', 'c', 'user', 'next')
        self.assertEqual(self.parse([a, b, c, d])['model'], 'model-two')
        self.assertIsNone(self.parse([self.row('u', None, 'user', 'hello')])['model'])

    def test_active_chain_excludes_other_branch(self):
        rows = [self.row('a', None, 'user', 'hello'), self.row('b', 'a', 'assistant', 'old branch'), self.row('c', 'a', 'assistant', 'current')]
        self.assertEqual([m['text'] for m in self.parse(rows)['messages']], ['hello', 'current'])

    def test_tool_results_and_partial_lines_not_rendered(self):
        rows = [self.row('a', None, 'user', 'hello'), self.row('b', 'a', 'user', [{'type': 'tool_result', 'content': 'private tool output'}]), self.row('c', 'b', 'assistant', [{'type': 'text', 'text': '<script>literal text</script>'}])]
        result = self.parse(rows, b'{"uuid":')
        self.assertEqual(len(result['messages']), 2)
        self.assertEqual(result['messages'][1]['text'], '<script>literal text</script>')

    def add_exchange(self, rows, name, timestamp=None, replies=3):
        for part in range(replies + 1):
            row = self.row(f'{name}-{part}', rows[-1]['uuid'] if rows else None,
                           'assistant' if part else 'user', f'{name} part {part}')
            if timestamp is not None:
                row['timestamp'] = timestamp
            rows.append(row)

    def test_latest_twenty_old_prompt_exchanges_preserve_all_replies(self):
        rows = []
        for i in range(22):
            self.add_exchange(rows, str(i), '2000-01-01T00:00:00Z', replies=4)
            command = self.row(f'cmd-{i}', rows[-1]['uuid'], 'user',
                               '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>')
            command['timestamp'] = '2000-01-01T00:00:00Z'
            rows.append(command)
        result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows[12:]])
        self.assertEqual(sum(m['role'] == 'user' for m in result['messages']), 20)
        self.assertEqual(sum(m['kind'] == 'command' for m in result['messages'] if 'kind' in m), 20)
        self.assertTrue(result['bounded'])
        self.assertFalse(self.parse(rows[12:])['bounded'])

    def test_older_exchange_kept_by_any_valid_recent_timestamp(self):
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        cutoff = now - timedelta(hours=24)
        expired = (cutoff - timedelta(microseconds=1)).isoformat()
        rows = []
        self.add_exchange(rows, 'expired', expired)
        self.add_exchange(rows, 'boundary', expired)
        rows[-1]['timestamp'] = cutoff.isoformat().replace('+00:00', 'Z')
        self.add_exchange(rows, 'offset', expired)
        rows[-1]['timestamp'] = cutoff.astimezone(timezone(timedelta(hours=-7))).isoformat()
        self.add_exchange(rows, 'naive', expired)
        rows[-1]['timestamp'] = cutoff.replace(tzinfo=None).isoformat()
        self.add_exchange(rows, 'future', (now + timedelta(days=1)).isoformat())
        for i in range(20):
            self.add_exchange(rows, str(i), expired)
        with patch('datetime.datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows[4:]])
        self.assertTrue(result['bounded'])

    def test_missing_or_invalid_timestamps_do_not_expire_latest_twenty(self):
        rows = []
        for i, stamp in enumerate((None, 'invalid', '2026-12-17', 1797508800000,
                                   '9999-12-31T23:59:59-23:59')):
            self.add_exchange(rows, f'expired-{i}', stamp)
        for i in range(20):
            self.add_exchange(rows, str(i), 'invalid' if i % 2 else None)
        result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows[20:]])
        self.assertTrue(result['bounded'])

    def test_leading_orphan_group_requires_recent_timestamp_with_prompts(self):
        rows = [self.row('orphan', None, 'assistant', 'orphan reply'),
                self.row('command', 'orphan', 'user',
                         '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>')]
        self.add_exchange(rows, 'prompt', replies=1)
        self.assertEqual([m['id'] for m in self.parse(rows)['messages']], ['prompt-0', 'prompt-1'])
        rows[1]['timestamp'] = datetime.now(timezone.utc).isoformat()
        result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows])
        self.assertFalse(result['bounded'])

    def test_assistant_only_fallback_keeps_twenty_and_associated_commands(self):
        rows = [self.row('leading-command', None, 'user',
                         '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>')]
        for i in range(22):
            rows.append(self.row(f'a-{i}', rows[-1]['uuid'], 'assistant', str(i)))
            rows.append(self.row(f'cmd-{i}', rows[-1]['uuid'], 'user',
                                 '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>'))
        rows[2]['timestamp'] = datetime.now(timezone.utc).isoformat()
        result = self.parse(rows)
        expected = rows[1:3] + rows[5:]
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in expected])
        self.assertTrue(result['bounded'])

    def test_native_pr_commands_anchor_their_responses_in_retained_exchanges(self):
        rows = []
        for i in range(23):
            verb = ('review', 'rereview', 'address-comments')[i % 3]
            command = '<command-name>/pr</command-name><command-message>pr</command-message><command-args>' + verb + ' https://forge.example/team/project/pull/' + str(i + 1) + '</command-args>'
            rows.append(self.row(f'cmd-{i}', rows[-1]['uuid'] if rows else None, 'user', command))
            for j in range(3):
                rows.append(self.row(f'a-{i}-{j}', rows[-1]['uuid'], 'assistant', 'Saved response'))
        result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows[12:]])
        self.assertEqual(sum(m.get('kind') == 'command' for m in result['messages']), 20)
        self.assertTrue(result['bounded'])

    def test_command_only_fallback_keeps_twenty_or_recent_records(self):
        rows = []
        for i in range(23):
            rows.append(self.row(str(i), rows[-1]['uuid'] if rows else None, 'user',
                                 '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>'))
        rows[0]['timestamp'] = datetime.now(timezone.utc).isoformat()
        result = self.parse(rows)
        self.assertEqual([m['id'] for m in result['messages']], ['0'] + [str(i) for i in range(3, 23)])
        self.assertTrue(result['bounded'])

    def test_retention_does_not_change_model_activity_or_transcript(self):
        rows = []
        self.add_exchange(rows, 'old', '2000-01-01T00:00:00Z', replies=0)
        model = self.row('model', rows[-1]['uuid'], 'assistant', [
            {'type': 'tool_use', 'name': 'Bash', 'input': {'description': 'Run tests'}}])
        model['message']['model'] = 'saved-model'
        model['timestamp'] = '2000-01-01T00:00:00Z'
        rows.append(model)
        for i in range(20):
            self.add_exchange(rows, str(i), replies=0)
        result = self.parse(rows)
        self.assertNotIn('old-0', [m['id'] for m in result['messages']])
        self.assertEqual(result['model'], 'saved-model')
        self.assertEqual(result['model_timestamp'], model['timestamp'])
        self.assertEqual(result['activity']['id'], 'model')
        self.assertEqual(result['activity']['text'], 'Tool: Bash - Run tests')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'session.jsonl'
            raw = b''.join(json.dumps(r).encode() + b'\n' for r in rows)
            path.write_bytes(raw)
            server.recent(path)
            self.assertEqual(path.read_bytes(), raw)

    def test_byte_bound_takes_precedence_over_exchange_retention(self):
        rows = []
        self.add_exchange(rows, 'large', replies=4)
        # Deliberately cut in the prompt: only complete rows in the existing
        # bounded tail can be recovered, even for a protected exchange.
        raw = [json.dumps(r).encode() + b'\n' for r in rows]
        result = self.parse(rows, max_bytes=sum(map(len, raw[1:])) + 10)
        self.assertEqual([m['id'] for m in result['messages']], [r['uuid'] for r in rows[1:]])
        self.assertTrue(result['bounded'])

    def test_limit(self):
        rows = [self.row(str(i), str(i - 1) if i else None, 'user', str(i)) for i in range(10)]
        result = self.parse(rows, limit=3)
        self.assertEqual([m['text'] for m in result['messages']], ['7', '8', '9'])
        self.assertTrue(result['bounded'])
        self.assertFalse(self.parse(rows, limit=10)['bounded'])
        self.assertEqual(len(self.parse(rows, limit=0)['messages']), 10)

    def test_explicit_limit_keeps_original_message_slice_not_exchanges(self):
        rows = []
        self.add_exchange(rows, 'one', replies=5)
        result = self.parse(rows, limit=2)
        self.assertEqual([m['id'] for m in result['messages']], ['one-4', 'one-5'])
        self.assertTrue(result['bounded'])

    def test_sidechain_not_selected(self):
        a = self.row('a', None, 'user', 'main')
        b = self.row('b', None, 'user', 'side'); b['isSidechain'] = True
        self.assertEqual([m['text'] for m in self.parse([a, b])['messages']], ['main'])


class DiscoveryTests(unittest.TestCase):
    def test_stale_server_does_not_hide_running_server(self):
        listing = SimpleNamespace(returncode=0, stdout='name status\nstale running\nlive running\n')
        agent = {'agent': 'claude', 'agent_session': {'kind': 'id', 'value': '12345678-1234-1234-1234-123456789abc'},
                 'pane_id': 'p1', 'terminal_id': 'term1', 'cwd': '/project'}
        with patch.object(server.subprocess, 'run', return_value=listing), patch.object(server, 'run', side_effect=[RuntimeError('stale'), {'agents': [agent]}]):
            found = server.discover()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['server'], 'live')
        self.assertEqual(found[0]['project'], '/project')
        self.assertFalse(found.complete)

    def test_successful_empty_server_listing_is_complete(self):
        listing = SimpleNamespace(returncode=0, stdout='name status\nlive running\n')
        with patch.object(server.subprocess, 'run', return_value=listing), patch.object(server, 'run', return_value={'agents': []}):
            found = server.discover()
        self.assertEqual(found, [])
        self.assertTrue(found.complete)


class IntegrationCheckTests(unittest.TestCase):
    def status(self, stdout, returncode=0):
        result = SimpleNamespace(returncode=returncode, stdout=stdout)
        with patch.object(server.subprocess, 'run', return_value=result):
            return server.claude_integration_installed()

    def test_not_installed(self):
        self.assertFalse(self.status('pi: not installed (/x)\nclaude: not installed (/y)\n'))

    def test_installed(self):
        self.assertTrue(self.status('claude: current (v10) (/y)\n'))

    def test_unknown_when_missing_or_failing(self):
        self.assertIsNone(self.status('pi: not installed (/x)\n'))
        self.assertIsNone(self.status('', returncode=1))
        with patch.object(server.subprocess, 'run', side_effect=OSError):
            self.assertIsNone(server.claude_integration_installed())


if __name__ == '__main__':
    unittest.main()
