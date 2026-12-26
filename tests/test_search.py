"""Synthetic transcript and handler tests; never inspect or contact a real session."""
from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode


spec = importlib.util.spec_from_file_location('harken_search_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agent = dict(id='a' * 64, session='11111111-1111-4111-8111-111111111111',
                          server='fixture', pane='p1', terminal='t1', cli='claude', project='/fixture/project')
        self.path = self.root / (self.agent['session'] + '.jsonl')
        self.rows = []
        self.searcher = server.ConversationSearch(b'synthetic-secret' * 2)
        self.resolver = patch.object(server, 'transcript', side_effect=lambda agent: self.root / (agent['session'] + '.jsonl')).start()
        self.addCleanup(patch.stopall)
        self.add('prompt', 'user', 'A full synthetic prompt')
        self.add('answer', 'assistant', 'A full synthetic answer')

    def add(self, uid, role, text, **fields):
        row = dict(uuid=uid, parentUuid=self.rows[-1]['uuid'] if self.rows else None,
                   type=role, message={'content': text}, timestamp='2000-01-01T00:00:00Z')
        row.update(fields)
        self.rows.append(row)
        self.write()
        return row

    def write(self, rows=None, suffix=b''):
        self.path.write_bytes(b''.join(json.dumps(row).encode() + b'\n' for row in (self.rows if rows is None else rows)) + suffix)

    def search(self, query='synthetic', agents=None, **kwargs):
        return self.searcher.search([self.agent] if agents is None else agents, query, **kwargs)

    def token(self, query='answer'):
        return self.search(query)['results'][0]['match_token']

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(server.SearchError) as error:
            function(*args, **kwargs)
        self.assertEqual(error.exception.status, code)
        self.assertNotIn(str(self.root), error.exception.detail)

    def handler(self, allowed=None, discover_all=True):
        captured = {}
        class FakeServer:
            server_port = 4317
            def __init__(self, address, handler):
                captured['handler'] = handler
            def serve_forever(self):
                pass
            def server_close(self):
                pass
        no_shells = type('NoShellIndex', (), {'decorate': lambda self, agents: agents, 'close': lambda self: None})()
        with (patch.object(server, 'PrivateHTTPServer', FakeServer),
              patch.object(server, 'claude_integration_installed', return_value=True),
              patch.object(server, 'BackgroundShellIndex', return_value=no_shells),
              patch.object(server, 'LoopStatusIndex', return_value=no_shells),
              patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43),
              patch('sys.stdout', io.StringIO())):
            server.serve(4317, allowed or set(), discover_all=discover_all, state_dir=self.root / 'state')
        return captured['handler']

    def request(self, handler, path, authorization='Bearer ' + 'f' * 43, host='localhost:4317'):
        request = object.__new__(handler)
        request.path = path
        request.headers = Message()
        request.headers['Host'] = host
        request.headers['Authorization'] = authorization
        response = []
        request.reply = lambda status, data, *args: response.append((status, data))
        request.do_GET()
        return response[0]

    def test_searches_before_retention_and_before_two_mib_tail(self):
        for i in range(24):
            self.add('u' + str(i), 'user', 'unrelated prompt ' + 'x' * 90000)
            self.add('a' + str(i), 'assistant', 'unrelated answer')
        self.assertGreater(self.path.stat().st_size, 2 * 1024 * 1024)
        self.assertNotIn('prompt', [message['id'] for message in server.recent(self.path)['messages']])
        result = self.search()
        self.assertEqual([row['message_id'] for row in result['results']], ['prompt', 'answer'])
        self.assertEqual(result['coverage']['scanned_sessions'], 1)
        self.assertTrue(result['coverage']['complete'])

    def test_literal_case_insensitive_entire_query_and_excerpt(self):
        text = 'x' * 800 + 'Literal [a.*]? punctuation phrase' + 'y' * 800
        self.add('literal', 'assistant', text)
        result = self.search('[A.*]? PUNCTUATION')
        self.assertEqual([row['message_id'] for row in result['results']], ['literal'])
        self.assertIn('[a.*]? punctuation', result['results'][0]['excerpt'])
        self.assertLessEqual(len(result['results'][0]['excerpt']), 320)
        self.assertFalse(self.search('literal punctuation')['results'])
        self.assertFalse(self.search('x.*y')['results'])
        self.add('unicode', 'user', 'synthetic Straße')
        self.assertEqual(self.search('straße')['results'][0]['message_id'], 'unicode')

    def test_only_final_active_parent_chain(self):
        self.add('old-branch', 'assistant', 'needle abandoned')
        self.add('active', 'assistant', 'needle current', parentUuid='answer')
        self.add('side', 'user', 'needle sidechain', isSidechain=True)
        self.add('side-child', 'assistant', 'needle sidechild', parentUuid='side', isSidechain=True)
        self.assertEqual([row['message_id'] for row in self.search('needle')['results']], ['active'])
        self.assertEqual([row['message_id'] for row in self.search()['results']], ['prompt', 'answer'])

    def test_ignores_meta_tools_internal_and_command_envelopes(self):
        self.add('meta', 'user', 'excluded meta', isMeta=True)
        self.add('summary', 'user', 'excluded compaction summary', isCompactSummary=True)
        self.add('tool-use', 'assistant', [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'excluded secret'}}])
        self.add('tool-result', 'user', [{'type': 'tool_result', 'content': 'excluded result'}])
        self.add('thinking', 'assistant', [{'type': 'thinking', 'thinking': 'excluded thought'}])
        self.add('system', 'system', 'excluded system')
        self.add('command', 'user', '<command-name>/cost</command-name><command-message>excluded</command-message><command-args></command-args>')
        self.add('task', 'user', '<task-notification>excluded notification</task-notification>')
        self.add('reminder', 'user', '<system-reminder>excluded reminder</system-reminder>')
        self.add('stdout', 'user', '<local-command-stdout>excluded output</local-command-stdout>')
        self.add('caveat', 'user', '<local-command-caveat>excluded caveat</local-command-caveat>')
        self.add('mixed', 'assistant', [{'type': 'tool_use', 'input': {'secret': 'excluded'}}, {'type': 'text', 'text': 'ordinary visible'}])
        self.assertFalse(self.search('excluded')['results'])
        result = self.search('ordinary visible')['results'][0]
        self.assertEqual(result['message_id'], 'mixed')
        exchange = self.searcher.exchange([self.agent], result['match_token'])
        self.assertFalse(any('excluded' in message['text'] for message in exchange['messages']))

    def test_search_and_exchange_use_clean_display_text_but_raw_digest(self):
        raw = '\x1b[31mcolored\x1b[0m phrase\r\n\tcode\x00'
        self.add('colored', 'assistant', raw)
        original = self.path.read_bytes()
        result = self.search('colored phrase')['results'][0]
        self.assertEqual(result['excerpt'], 'colored phrase\n\tcode')
        exchange = self.searcher.exchange([self.agent], result['match_token'])
        self.assertEqual(exchange['messages'][-1]['text'], 'colored phrase\n\tcode')
        self.assertFalse(self.search('[31m')['results'])
        self.assertEqual(self.path.read_bytes(), original)
        # Changing only formatting must still invalidate raw-record evidence.
        self.rows[-1]['message']['content'] = raw.replace('[31m', '[32m')
        self.write()
        self.assert_error(409, self.searcher.exchange, [self.agent], result['match_token'])

    def test_strict_parameter_validation_and_defaults(self):
        parse = self.searcher.parameters
        self.assertEqual(parse('q=++hello+world++'), ('hello world', 0, 20))
        self.assertEqual(parse('q=x&offset=10000&limit=50'), ('x', 10000, 50))
        self.assertEqual(parse(urlencode({'q': 'é' * 128})), ('é' * 128, 0, 20))
        for raw in ('', 'q=', 'q=+++', 'q=x&q=y', 'q=x&other=y', 'q=x&limit=0',
                    'q=x&limit=51', 'q=x&offset=-1', 'q=x&offset=10001', 'q=x&offset=1.5',
                    'q=x&limit=', 'q=x&offset=+1', 'q=x&limit=2&limit=3', 'q=x&thread=y',
                    'q=%ff', 'q=%ZZ', 'q=x&', 'q=x&limit=000020', 'q=' + 'x' * 257,
                    urlencode({'q': 'é' * 129})):
            with self.subTest(raw=raw):
                self.assert_error(400, parse, raw)
        for raw in ('', 'token=x&token=y', 'token=x&path=secret', 'q=x', 'token=%ff'):
            self.assert_error(400, parse, raw, exchange=True)

    def test_pagination_and_deterministic_thread_then_chain_order(self):
        other = dict(self.agent, id='0' * 64)
        first = self.search(agents=[self.agent, other], limit=3)
        self.assertEqual([(r['thread'], r['message_id']) for r in first['results']],
                         [(other['id'], 'prompt'), (other['id'], 'answer'), (self.agent['id'], 'prompt')])
        self.assertEqual(first['next_offset'], 3)
        second = self.search(agents=[self.agent, other], offset=3, limit=3)
        self.assertEqual([r['message_id'] for r in second['results']], ['answer'])
        self.assertIsNone(second['next_offset'])
        self.assertIn('not a snapshot', first['coverage']['detail'])
        self.assertFalse(self.search(offset=10000)['results'])

    def test_missing_unreadable_and_oversized_sessions_are_explicitly_skipped(self):
        for constant, value in (('SEARCH_FILE_BYTES', 10), ('SEARCH_MAX_BYTES', 10),
                                ('SEARCH_FILE_RECORDS', 1), ('SEARCH_MAX_RECORDS', 1),
                                ('SEARCH_RECORD_BYTES', 10), ('SEARCH_SECONDS', 0)):
            with self.subTest(constant=constant), patch.object(server, constant, value):
                result = self.search()
                self.assertFalse(result['results'])
                self.assertFalse(result['coverage']['complete'])
                self.assertEqual(result['coverage']['skipped_sessions'], 1)
                self.assertNotIn(str(self.root), json.dumps(result))
        missing = dict(self.agent, session='22222222-2222-4222-8222-222222222222')
        result = self.search(agents=[self.agent, missing])
        self.assertEqual(result['coverage']['scanned_sessions'], 1)
        self.assertEqual(result['coverage']['total_sessions'], 2)
        self.assertEqual(result['coverage']['skipped_sessions'], 1)
        self.assertIn('unavailable or ambiguous', result['coverage']['detail'])

    def test_total_and_session_limits_keep_completed_results(self):
        agents = [dict(self.agent, id=str(i) * 64) for i in range(3)]
        with patch.object(server, 'SEARCH_MAX_SESSIONS', 1):
            result = self.search(agents=agents)
        self.assertEqual(len(result['results']), 2)
        self.assertEqual(result['coverage']['skipped_sessions'], 2)
        with patch.object(server, 'SEARCH_MAX_BYTES', self.path.stat().st_size):
            result = self.search(agents=agents)
        self.assertEqual(len(result['results']), 2)
        self.assertEqual(result['coverage']['skipped_sessions'], 2)

    def test_malformed_cycle_or_missing_parent_fails_closed(self):
        variants = [b'{broken}\n', b'[]\n',
                    json.dumps(dict(uuid='bad', parentUuid=[])).encode() + b'\n',
                    json.dumps(dict(uuid='', parentUuid='answer')).encode() + b'\n',
                    json.dumps(dict(type='assistant', message={'content': 'missing identity'})).encode() + b'\n',
                    json.dumps(dict(uuid='cycle', parentUuid='cycle')).encode() + b'\n',
                    json.dumps(dict(uuid='missing', parentUuid='absent')).encode() + b'\n']
        token = self.token()
        for suffix in variants:
            with self.subTest(suffix=suffix):
                self.write(suffix=suffix)
                result = self.search()
                self.assertFalse(result['results'])
                self.assertFalse(result['coverage']['complete'])
                self.assertEqual(result['coverage']['skipped_sessions'], 1)
                self.assert_error(409, self.searcher.exchange, [self.agent], token)
        self.write(suffix=b'{"uuid":')
        self.assertEqual(len(self.search()['results']), 2)

    def test_exact_duplicates_keep_last_unique_leaf_and_token_digest(self):
        token = self.token()
        # Parsed identity is independent of JSON whitespace and key order.
        replay = dict(reversed(list(self.rows[0].items())))
        duplicate = json.dumps(replay, separators=(',', ':')).encode() + b'\n'
        answer_duplicate = json.dumps(self.rows[1]).encode() + b'\n'
        self.write(rows=[self.rows[0], self.rows[0], self.rows[1]],
                   suffix=answer_duplicate + duplicate)
        result = self.search()
        self.assertTrue(result['coverage']['complete'])
        self.assertEqual([row['message_id'] for row in result['results']], ['prompt', 'answer'])
        for match_token in (token, result['results'][1]['match_token']):
            exchange = self.searcher.exchange([self.agent], match_token)
            self.assertEqual([row['id'] for row in exchange['messages']], ['prompt', 'answer'])
        # The parsed duplicate identity must not weaken raw-record token checks.
        changed_first = json.dumps(self.rows[1], separators=(',', ':')).encode() + b'\n'
        self.write(rows=[self.rows[0]], suffix=changed_first + answer_duplicate + duplicate)
        self.assert_error(409, self.searcher.exchange, [self.agent], token)
        # Appending an old branch's exact replay must not select that branch.
        abandoned = self.add('abandoned', 'assistant', 'needle abandoned')
        self.add('active', 'assistant', 'needle current', parentUuid='answer')
        self.write(suffix=json.dumps(abandoned).encode() + b'\n')
        self.assertEqual([row['message_id'] for row in self.search('needle')['results']], ['active'])
        self.assertEqual(self.searcher.exchange([self.agent], token)['messages'][-1]['id'], 'active')

    def test_request_blob_metadata_never_poison_or_enter_active_chain(self):
        self.add('boundary', 'system', '', subtype='compact_boundary', parentUuid=None)
        self.add('current-prompt', 'user', 'needle current prompt')
        self.add('current-answer', 'assistant', 'needle current answer')
        token = self.token('needle current answer')
        blob = dict(type='api-request-blob', message={'content': 'private request payload secret',
                                                   'headers': {'Authorization': 'private fixture token'}})
        self.write(rows=self.rows[:-1] + [blob, self.rows[-1], blob])
        result = self.search('needle')
        self.assertTrue(result['coverage']['complete'])
        self.assertEqual([row['message_id'] for row in result['results']], ['current-prompt', 'current-answer'])
        self.assertFalse(self.search('private')['results'])
        exchange = self.searcher.exchange([self.agent], token)
        self.assertEqual([row['id'] for row in exchange['messages']], ['current-prompt', 'current-answer'])
        self.assertNotIn('private', json.dumps(exchange))
        for ambiguous in (dict(blob, type='unknown-record'), dict(blob, parentUuid='current-answer')):
            with self.subTest(row=ambiguous):
                self.write(suffix=json.dumps(ambiguous).encode() + b'\n')
                self.assertFalse(self.search('needle')['coverage']['complete'])
                self.assert_error(409, self.searcher.exchange, [self.agent], token)

    def test_conflicting_duplicates_fail_closed_without_later_reset(self):
        token = self.token()
        original = self.rows[1]
        variants = [dict(original, message={'content': 'different answer'}),
                    dict(original, message={'content': '\x1b[31mA full synthetic answer\x1b[0m'}),
                    dict(original, parentUuid=None), dict(original, type='user'),
                    dict(original, isMeta=True), dict(original, isSidechain=True),
                    dict(original, timestamp='2001-01-01T00:00:00Z')]
        for conflict in variants:
            with self.subTest(conflict=conflict):
                self.write(suffix=json.dumps(conflict).encode() + b'\n')
                result = self.search()
                self.assertFalse(result['results'])
                self.assertFalse(result['coverage']['complete'])
                self.assert_error(409, self.searcher.exchange, [self.agent], token)

    def test_explicit_compaction_root_discards_corrupt_history_and_old_tokens(self):
        token = self.token()
        corruptions = [b'{broken}\n', b'[]\n',
                       json.dumps(dict(uuid='bad', parentUuid=[])).encode() + b'\n',
                       json.dumps(dict(self.rows[1], message={'content': 'conflicting history'})).encode() + b'\n',
                       json.dumps(dict(uuid='cycle', parentUuid='cycle')).encode() + b'\n',
                       json.dumps(dict(uuid='missing', parentUuid='absent')).encode() + b'\n']
        boundary = dict(uuid='boundary', type='system', subtype='compact_boundary', parentUuid=None)
        summary = dict(uuid='summary', type='user', parentUuid='boundary', isCompactSummary=True,
                       message={'content': 'excluded historical summary'})
        prompt = dict(uuid='current-prompt', type='user', parentUuid='summary', message={'content': 'needle current prompt'})
        answer = dict(uuid='current-answer', type='assistant', parentUuid='current-prompt', message={'content': 'needle current answer'})
        current = b''.join(json.dumps(row).encode() + b'\n' for row in (boundary, summary, prompt, answer))
        for corruption in corruptions:
            with self.subTest(corruption=corruption):
                self.write(suffix=corruption + current)
                result = self.search('needle')
                self.assertTrue(result['coverage']['complete'])
                self.assertEqual([row['message_id'] for row in result['results']], ['current-prompt', 'current-answer'])
                self.assertFalse(self.search('synthetic')['results'])
                self.assertFalse(self.search('excluded')['results'])
                exchange = self.searcher.exchange([self.agent], result['results'][1]['match_token'])
                self.assertEqual([row['id'] for row in exchange['messages']], ['current-prompt', 'current-answer'])
                self.assert_error(404, self.searcher.exchange, [self.agent], token)

    def test_only_later_explicit_unique_compaction_root_can_clear_corruption(self):
        boundary = dict(uuid='boundary', type='system', subtype='compact_boundary', parentUuid=None)
        variants = [dict(boundary, parentUuid='answer'), dict(boundary, type='user'),
                    dict(boundary, subtype='other'), dict(boundary, isSidechain=True),
                    {key: value for key, value in boundary.items() if key != 'parentUuid'}]
        for row in variants:
            with self.subTest(row=row):
                self.write(suffix=b'{broken}\n' + json.dumps(row).encode() + b'\n')
                self.assertFalse(self.search()['coverage']['complete'])
        self.rows.append(boundary)
        self.add('current-prompt', 'user', 'needle current prompt')
        self.add('current-answer', 'assistant', 'needle current answer')
        token = self.token('needle current answer')
        variants = [b'{broken}\n', json.dumps(boundary).encode() + b'\n',
                    json.dumps(dict(boundary, parentUuid='answer')).encode() + b'\n']
        for suffix in variants:
            with self.subTest(suffix=suffix):
                self.write(suffix=b'{broken}\n' + suffix)
                self.assertFalse(self.search()['coverage']['complete'])
                self.assert_error(409, self.searcher.exchange, [self.agent], token)

    def test_compaction_reset_uuid_cannot_reuse_malformed_or_sidechain_identity(self):
        boundary = dict(uuid='boundary', type='system', subtype='compact_boundary', parentUuid=None)
        variants = [dict(boundary, parentUuid=[]), dict(boundary, isSidechain=True)]
        for row in variants:
            with self.subTest(row=row):
                suffix = b'{broken}\n' + b''.join(json.dumps(item).encode() + b'\n' for item in (row, boundary))
                self.write(suffix=suffix)
                result = self.search()
                self.assertFalse(result['results'])
                self.assertFalse(result['coverage']['complete'])

    def test_compaction_cannot_restore_old_nodes_or_hide_broken_active_ancestry(self):
        old = self.rows[0]
        self.add('boundary', 'system', '', subtype='compact_boundary', parentUuid=None)
        for parent in ('prompt', 'absent', 'current'):
            with self.subTest(parent=parent):
                current = dict(uuid='current', type='assistant', parentUuid=parent, message={'content': 'needle'})
                self.write(rows=self.rows + [old, current])
                result = self.search('needle')
                self.assertFalse(result['results'])
                self.assertFalse(result['coverage']['complete'])
        self.add('current', 'assistant', 'needle current')
        token = self.token('needle')
        self.write(suffix=json.dumps(old).encode() + b'\n')
        self.assertFalse(self.search('synthetic')['results'])
        self.assertEqual([row['message_id'] for row in self.search('needle')['results']], ['current'])
        self.assertEqual([row['id'] for row in self.searcher.exchange([self.agent], token)['messages']], ['current'])

    def test_public_fields_exclude_paths_tools_and_internal_metadata(self):
        result = self.search()
        self.assertEqual(set(result), {'results', 'next_offset', 'coverage'})
        self.assertEqual(set(result['results'][0]), {'thread', 'message_id', 'role', 'timestamp', 'excerpt', 'match_token'})
        token = result['results'][0]['match_token']
        self.assertRegex(token, r'^[A-Za-z0-9._=-]+$')
        self.assertLessEqual(len(token), 4096)
        payload = self.searcher.verify(token)
        self.assertNotIn(str(self.root), json.dumps(payload))
        self.assertNotIn(self.agent['session'], json.dumps(payload))
        self.assertNotIn(self.agent['session'], json.dumps(result))
        exchange = self.searcher.exchange([self.agent], token)
        self.assertNotIn('session', exchange)
        self.assertNotIn(self.agent['session'], json.dumps(exchange))
        self.assertEqual(set(result['coverage']), {'complete', 'scanned_sessions', 'total_sessions', 'skipped_sessions', 'detail'})
        self.assertEqual(self.path.read_bytes(), b''.join(json.dumps(row).encode() + b'\n' for row in self.rows))
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_full_exchange_prompt_multiple_answers_and_no_next_prompt(self):
        self.add('tool', 'user', [{'type': 'tool_result', 'content': 'private tool'}])
        long_answer = 'second visible response ' + 'a' * 80000
        self.add('answer-two', 'assistant', long_answer)
        self.add('next-prompt', 'user', 'next exchange')
        self.add('next-answer', 'assistant', 'next response')
        token = self.token('second visible')
        result = self.searcher.exchange([self.agent], token)
        self.assertEqual([row['id'] for row in result['messages']], ['prompt', 'answer', 'answer-two'])
        self.assertEqual(result['messages'][0]['text'], self.rows[0]['message']['content'])
        self.assertEqual(result['messages'][2]['text'], long_answer)
        self.assertEqual(result['match_id'], 'answer-two')
        self.assertFalse(result['bounded'])
        prompt_result = self.searcher.exchange([self.agent], self.token('full synthetic prompt'))
        self.assertEqual([m['id'] for m in prompt_result['messages']], ['prompt', 'answer', 'answer-two'])

    def test_exchange_bounded_payload_includes_late_matched_answer(self):
        for i in range(105):
            self.add('large-' + str(i), 'assistant', 'x' * 2000)
        self.add('late-match', 'assistant', 'x' * 500000 + 'needle near end' + 'x' * 1000)
        result = self.searcher.exchange([self.agent], self.token('needle near end'))
        self.assertTrue(result['bounded'])
        self.assertLessEqual(len(result['messages']), 100)
        self.assertLessEqual(len(json.dumps(result).encode()), server.SEARCH_EXCHANGE_BYTES)
        self.assertEqual(result['messages'][0]['id'], 'prompt')
        self.assertEqual(result['messages'][-1]['id'], 'late-match')
        self.assertIn('needle near end', result['messages'][-1]['text'])

    def test_exchange_payload_bound_accounts_for_json_escaping(self):
        self.rows[0]['message']['content'] = 'é\\\n' * 50000
        self.rows[1]['message']['content'] = 'é\\\n' * 50000 + 'needle'
        self.write()
        result = self.searcher.exchange([self.agent], self.token('needle'))
        self.assertTrue(result['bounded'])
        self.assertLessEqual(len(json.dumps(result).encode()), server.SEARCH_EXCHANGE_BYTES)
        self.assertIn('needle', result['messages'][1]['text'])

    def test_invalid_timestamp_metadata_is_not_reflected(self):
        self.rows[0]['timestamp'] = '/private/source/path-or-secret'
        self.write()
        self.assertIsNone(self.search()['results'][0]['timestamp'])
        self.assertIsNone(self.searcher.exchange([self.agent], self.token('prompt'))['messages'][0]['timestamp'])

    def test_file_replacement_during_read_fails_closed(self):
        original = server.os.fstat
        replacement = self.root / 'new.jsonl'
        replacement.write_bytes(self.path.read_bytes())
        calls = []
        def fstat(fd):
            result = original(fd)
            calls.append(fd)
            if len(calls) == 2:
                os.replace(replacement, self.path)
            return result
        with patch.object(server.os, 'fstat', side_effect=fstat):
            result = self.search()
        self.assertFalse(result['results'])
        self.assertFalse(result['coverage']['complete'])
        self.assertIn('changed', result['coverage']['detail'])

    def test_token_tampering_expiry_future_restart_and_wrong_thread(self):
        token = self.token()
        for changed in ('bad', token[:-1] + ('0' if token[-1] != '0' else '1'), token.replace('.', 'x.', 1)):
            self.assert_error(410, self.searcher.exchange, [self.agent], changed)
        with patch.object(server.time, 'time', return_value=1000):
            token = self.token()
        for now in (999, 1600, 999999):
            with patch.object(server.time, 'time', return_value=now):
                self.assert_error(410, self.searcher.exchange, [self.agent], token)
        token = self.token()
        self.assert_error(410, server.ConversationSearch(b'new-process-secret').exchange, [self.agent], token)
        self.assert_error(404, self.searcher.exchange, [dict(self.agent, id='b' * 64)], token)

    def test_token_stale_sid_ended_and_file_replaced_or_record_modified(self):
        token = self.token()
        self.assert_error(404, self.searcher.exchange, [], token)
        self.assert_error(404, self.searcher.exchange, [dict(self.agent, session='new-session')], token)
        self.resolver.reset_mock()
        self.assert_error(404, self.searcher.exchange, [dict(self.agent, session='new-session')], token)
        self.resolver.assert_not_called()
        replacement = self.root / 'replacement.jsonl'
        replacement.write_bytes(self.path.read_bytes())
        os.replace(replacement, self.path)
        self.assert_error(409, self.searcher.exchange, [self.agent], token)
        token = self.token()
        self.rows[1]['message']['content'] = 'edited answer'
        self.write()
        self.assert_error(409, self.searcher.exchange, [self.agent], token)

    def test_token_match_must_remain_on_active_branch_but_append_is_allowed(self):
        token = self.token()
        self.add('followup', 'assistant', 'more visible')
        self.assertEqual(self.searcher.exchange([self.agent], token)['messages'][-1]['id'], 'followup')
        self.add('branch', 'assistant', 'new branch', parentUuid='prompt')
        self.assert_error(404, self.searcher.exchange, [self.agent], token)

    def test_query_handler_auth_host_validation_and_no_journal_needed(self):
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]), patch.object(server, 'run', side_effect=AssertionError('No actions allowed')):
            self.assertEqual(self.request(handler, '/api/search?q=synthetic', authorization='wrong')[0], 401)
            self.assertEqual(self.request(handler, '/api/search?q=synthetic', host='evil.invalid')[0], 403)
            status, result = self.request(handler, '/api/search?q=synthetic')
            self.assertEqual(status, 200)
            token = result['results'][0]['match_token']
            self.assertEqual(self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))[0], 200)
            self.assertEqual(self.request(handler, '/api/search/exchange?token=bad')[0], 410)
            with patch.object(server.time, 'time', return_value=server.time.time() + 601):
                self.assertEqual(self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))[0], 410)
            self.assertEqual(self.request(handler, '/api/threads')[0], 200)
            self.assertEqual(self.request(handler, '/api/search?q=synthetic&limit=0')[0], 400)
            self.assertEqual(self.request(handler, '/api/search/exchange?token=x&path=hidden')[0], 400)

    def test_message_poll_revision_avoids_unchanged_payload_and_revalidates_auth(self):
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]), patch.object(server.Path, 'glob', side_effect=lambda *args: iter([self.path])), patch.object(server.time, 'time', return_value=1200):
            status, initial = self.request(handler, '/api/messages?thread=' + self.agent['id'])
            self.assertEqual(status, 200)
            revision = initial['revision']
            url = '/api/messages?thread=' + self.agent['id'] + '&revision=' + revision
            with patch.object(server, 'recent', side_effect=AssertionError('Unchanged transcript must not be parsed')):
                status, unchanged = self.request(handler, url)
            self.assertEqual((status, unchanged), (200, {'unchanged': True, 'revision': revision}))
            self.assertLess(len(json.dumps(unchanged).encode()), 128)
            self.assertEqual(self.request(handler, url, authorization='wrong')[0], 401)
            self.assertEqual(self.request(handler, url, host='evil.invalid')[0], 403)
            self.assertEqual(self.request(handler, url + '&revision=' + revision)[0], 400)
            self.add('new-answer', 'assistant', 'New reply')
            changed = self.request(handler, url)[1]
            self.assertNotEqual(changed['revision'], revision)
            self.assertEqual(changed['messages'][-1]['id'], 'new-answer')
            with patch.object(server.time, 'time', return_value=1260):
                refreshed = self.request(handler, '/api/messages?thread=' + self.agent['id'] + '&revision=' + changed['revision'])[1]
                self.assertNotEqual(refreshed['revision'], changed['revision'])
            with patch.object(server, 'discover', return_value=[]):
                self.assertEqual(self.request(handler, url)[0], 404)

    def test_handler_only_authorized_live_current_sid_no_archive_scan(self):
        ended = dict(self.agent, id='e' * 64, session='22222222-2222-4222-8222-222222222222')
        (self.root / (ended['session'] + '.jsonl')).write_text(json.dumps(dict(self.rows[0], message={'content': 'archived secret'})) + '\n')
        unauthorized = dict(ended, id='b' * 64)
        handler = self.handler(allowed={self.agent['session']}, discover_all=False)
        with patch.object(server, 'discover', return_value=[self.agent, unauthorized]):
            status, result = self.request(handler, '/api/search?q=synthetic')
            self.assertEqual(status, 200)
            self.assertEqual(result['coverage']['total_sessions'], 1)
            self.assertEqual({call.args[0]['session'] for call in self.resolver.call_args_list}, {self.agent['session']})
            token = result['results'][0]['match_token']
        with patch.object(server, 'discover', return_value=[dict(self.agent, session=ended['session'])]):
            self.assertEqual(self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))[0], 404)
        with patch.object(server, 'discover', return_value=[]):
            status, result = self.request(handler, '/api/search?q=archived')
            self.assertEqual(status, 200)
            self.assertFalse(result['results'])
            self.assertEqual(result['coverage']['total_sessions'], 0)

    def test_handler_rechecks_current_session_after_exchange_read(self):
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            token = self.request(handler, '/api/search?q=synthetic')[1]['results'][0]['match_token']
        for current in ([], [dict(self.agent, session='replacement-session')]):
            with self.subTest(current=current), patch.object(server, 'discover', side_effect=[[self.agent], current]):
                status, result = self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))
            self.assertEqual(status, 404)
            self.assertNotIn('messages', result)

    def test_handler_serializes_search_and_exchange_with_429(self):
        handler = self.handler()
        nested = []
        original = server.ConversationSearch.search
        def search(searcher, *args):
            nested.append(self.request(handler, '/api/search?q=nested')[0])
            nested.append(self.request(handler, '/api/search/exchange?token=bad')[0])
            return original(searcher, *args)
        with patch.object(server, 'discover', return_value=[self.agent]), patch.object(server.ConversationSearch, 'search', search):
            self.assertEqual(self.request(handler, '/api/search?q=synthetic')[0], 200)
        self.assertEqual(nested, [429, 429])
        with patch.object(server, 'discover', return_value=[self.agent]):
            self.assertEqual(self.request(handler, '/api/search?q=synthetic')[0], 200)

    def test_handler_stale_token_and_io_errors_have_safe_status(self):
        handler = self.handler()
        with patch.object(server, 'discover', return_value=[self.agent]):
            result = self.request(handler, '/api/search?q=synthetic')[1]
            token = result['results'][0]['match_token']
            with patch.object(server, 'transcript', side_effect=OSError('/private/internal/path')):
                status, result = self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))
            self.assertEqual(status, 404)
            self.assertNotIn('/private', json.dumps(result))
        with patch.object(server, 'discover', return_value=[dict(self.agent, session='new-session')]):
            self.assertEqual(self.request(handler, '/api/search/exchange?' + urlencode({'token': token}))[0], 404)


if __name__ == '__main__':
    unittest.main()
