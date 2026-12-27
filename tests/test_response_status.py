"""Synthetic status-line evidence only; never invoke an installed command."""
import ast
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid


_spec = importlib.util.spec_from_file_location(
    'tested_response_status', Path(__file__).resolve().parents[1] / 'response_status.py')
status = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(status)
NOW = 1800000000.0
SESSION = '10000000-0000-4000-8000-000000000001'
PROMPT = '20000000-0000-4000-8000-000000000001'
USER = '30000000-0000-4000-8000-000000000001'
ANSWER = '40000000-0000-4000-8000-000000000001'
USAGE = dict(input_tokens=10, output_tokens=3, cache_creation_input_tokens=5,
             cache_read_input_tokens=7)


def stamp(seconds=NOW - 1):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class FieldsTests(unittest.TestCase):
    def test_exact_allowlist_and_individual_validation(self):
        raw = dict(model='example-model', context_used_percentage=12.5,
                   session_cost_usd=0, cache_state='warm', secret='excluded')
        self.assertEqual(set(status.public_fields(raw)), set(raw) - {'secret'})
        raw['model'] = 'model\u202ename'
        raw['session_cost_usd'] = True
        self.assertEqual(status.public_fields(raw),
                         dict(context_used_percentage=12.5, cache_state='warm'))
        for invalid in [None, [], '', 12, True]:
            self.assertEqual(status.public_fields(invalid), {})

    def test_model_strings_are_printable_bounded_and_not_synthetic(self):
        for invalid in ['', ' ', 'a' * 121, '<synthetic>', '\x1b[31mname', 'a\nb',
                        'a\tb', 'a\x7fb', 'a\x85b', 'a\u200bb', '\ud800',
                        {}, [], 0, True]:
            with self.subTest(invalid=repr(invalid)):
                self.assertEqual(status.public_fields({'model': invalid}), {})
        self.assertEqual(status.public_fields({'model': 'x' * 120}), {'model': 'x' * 120})
        self.assertEqual(status.public_fields({'model': '\u540d'}), {'model': '\u540d'})

    def test_numbers_are_finite_not_bools_and_in_range(self):
        for key, limit in [('context_used_percentage', 100), ('session_cost_usd', 1e9)]:
            for invalid in [False, True, '1', None, -1, limit + 1, float('nan'),
                            float('inf'), -float('inf'), 10**1000]:
                with self.subTest(key=key, invalid=repr(invalid)):
                    self.assertEqual(status.public_fields({key: invalid}), {})
            for valid in [0, limit, 0.25]:
                self.assertEqual(status.public_fields({key: valid}), {key: valid})
        for invalid in [True, 'Warm', 'live', 0, {}, None]:
            self.assertEqual(status.public_fields({'cache_state': invalid}), {})

    def test_input_context_count_is_integer_bounded_and_includes_cached_input_not_output(self):
        self.assertEqual(status.input_context_tokens(USAGE), 22)
        self.assertEqual(status.input_context_tokens(dict(USAGE, output_tokens=9999)), 22)
        self.assertEqual(status.input_context_tokens(dict(USAGE, input_tokens=0,
                         cache_creation_input_tokens=0, cache_read_input_tokens=0)), 0)
        for key in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'):
            for invalid in (None, True, -1, 1.5, '10', 10**12+1):
                self.assertIsNone(status.input_context_tokens(dict(USAGE, **{key:invalid})))
        self.assertIsNone(status.input_context_tokens({'input_tokens':10}))
        self.assertIsNone(status.input_context_tokens(dict(USAGE, input_tokens=10**12)))
        for invalid in (None, True, -1, 1.5, '10', 10**12+1):
            self.assertNotIn('context_input_tokens', status.public_fields({'context_input_tokens':invalid}))
        for valid in (0, 1, 627760, 10**12):
            self.assertEqual(status.public_fields({'context_input_tokens':valid}), {'context_input_tokens':valid})

    def test_fingerprint_is_exact_server_formula_without_server_import(self):
        message = dict(id=ANSWER, text='Answer \u540d\n', timestamp=stamp())
        raw = json.dumps([message['id'], message['text'], message['timestamp']],
                         ensure_ascii=True, separators=(',', ':')).encode()
        self.assertEqual(status.fingerprint(message), hashlib.sha256(raw).hexdigest())
        # Read just the helper AST, never import the server and its dependencies.
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'server.py').read_text())
        helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                      and node.name == 'response_fingerprint')
        scope = {'json': json, 'hashlib': hashlib}
        exec(compile(ast.Module(body=[helper], type_ignores=[]), '<helper>', 'exec'), scope)
        self.assertEqual(status.fingerprint(message),
                         scope['response_fingerprint']({'messages': [dict(message, role='assistant')]}))


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='response-status-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = self.root / 'config'
        self.project = self.config / 'projects' / 'example-project'
        self.project.mkdir(parents=True)
        self.path = self.project / (SESSION + '.jsonl')
        self.state = self.root / 'state'
        self.store = status.Store(self.state)
        self.agent = dict(session=SESSION, cli='claude')
        self.user = dict(uuid=USER, parentUuid=None, sessionId=SESSION, type='user',
                         promptId=PROMPT, message={'content': 'A synthetic question'})
        self.answer = dict(uuid=ANSWER, parentUuid=USER, sessionId=SESSION,
                           type='assistant', timestamp=stamp(),
                           message=dict(id='msg-example', model='example-model',
                                        stop_reason='end_turn', usage=dict(USAGE),
                                        content=[{'type': 'text', 'text': 'Saved answer'}]))
        self.payload = dict(session_id=SESSION, prompt_id=PROMPT, version='2.1.0',
                            transcript_path=str(self.path),
                            model=dict(id='example-model', display_name='Example'),
                            context_window=dict(used_percentage=8, current_usage=dict(USAGE)),
                            cost=dict(total_cost_usd=0.25),
                            prompt_cache=dict(warm=True, caching_observed=True))
        self.write()
        self.clock = patch.object(status.time, 'time', return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def write(self, rows=None, suffix=b''):
        rows = [self.user, self.answer] if rows is None else rows
        self.path.write_bytes(b''.join(json.dumps(row).encode() + b'\n' for row in rows) + suffix)

    def capture(self):
        if not self.state.exists():
            self.state.mkdir(mode=0o700)
        return status.capture(self.payload, self.state, self.config)

    def snapshot(self):
        return self.store.snapshot(self.agent, self.path)

    def statefile(self):
        return self.state / 'response-status' / (hashlib.sha256(SESSION.encode()).hexdigest() + '.json')

    def result(self):
        return dict(messages=[dict(id=ANSWER, role='assistant', text='Saved answer',
                                   timestamp=stamp(), response_status={})],
                    activity={'id': 'unchanged'}, receipt={'state': 'unmodified'},
                    ready=False, model='unchanged')

    def test_constructor_reads_and_missing_state_never_write(self):
        self.assertFalse(self.state.exists())
        revision, mapping = self.snapshot()
        self.assertEqual(mapping, {})
        self.assertEqual(revision, self.snapshot()[0])
        self.assertFalse(self.state.exists())
        result = self.result()
        self.assertEqual(self.store.decorate(self.agent, self.path, result), result)
        self.assertFalse(self.state.exists())

    def test_capture_allowlist_modes_binding_and_decoration(self):
        self.assertTrue(self.capture())
        revision, mapping = self.snapshot()
        self.assertNotEqual(revision, status._EMPTY_REVISION)
        self.assertEqual(set(mapping), {ANSWER})
        expected = dict(model='Example', context_used_percentage=8, context_input_tokens=22,
                        session_cost_usd=0.25, cache_state='warm')
        self.assertEqual(mapping[ANSWER]['fields'], expected)
        self.assertEqual(mapping[ANSWER]['sampled_at'], NOW)
        self.assertEqual(stat.S_IMODE(self.statefile().stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.statefile().parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.statefile().with_suffix('.lock').stat().st_mode), 0o600)
        persisted = self.statefile().read_text()
        for private in [str(self.path), 'Saved answer', 'synthetic question', SESSION, PROMPT]:
            self.assertNotIn(private, persisted)
        result = self.result()
        decorated = self.store.decorate(self.agent, self.path, result, mapping)
        self.assertEqual(decorated['messages'][0]['response_status'], expected)
        self.assertEqual(result['messages'][0]['response_status'], {})
        self.assertIsNot(decorated['messages'][0], result['messages'][0])
        self.assertEqual({k: v for k, v in decorated.items() if k != 'messages'},
                         {k: v for k, v in result.items() if k != 'messages'})

    def test_first_capture_is_immutable_including_revision(self):
        self.assertTrue(self.capture())
        before = self.statefile().read_bytes()
        revision = self.snapshot()[0]
        self.payload['context_window']['used_percentage'] = 99
        self.payload['cost']['total_cost_usd'] = 100
        self.payload['prompt_cache']['warm'] = False
        self.assertFalse(self.capture())
        self.assertEqual(self.statefile().read_bytes(), before)
        self.assertEqual(self.snapshot()[0], revision)

    def test_parser_marker_and_exact_id_text_timestamp_required(self):
        self.assertTrue(self.capture())
        for changes in [dict(role='user'), dict(kind='command'), dict(text='Different'),
                        dict(id=USER), dict(timestamp=stamp(NOW - 2)),
                        dict(response_status=None)]:
            result = self.result()
            result['messages'][0].update(changes)
            self.assertEqual(self.store.decorate(self.agent, self.path, result), result)
        result = self.result()
        del result['messages'][0]['response_status']
        self.assertEqual(self.store.decorate(self.agent, self.path, result), result)

    def test_reader_rejects_cross_session_file_replacement_and_unbound_mapping(self):
        self.assertTrue(self.capture())
        _, mapping = self.snapshot()
        other = self.root / 'another' / self.path.name
        other.parent.mkdir()
        other.write_bytes(self.path.read_bytes())
        self.assertEqual(self.store.snapshot(self.agent, other)[1], {})
        self.assertEqual(self.store.decorate(self.agent, other, self.result(), mapping), self.result())
        self.assertEqual(self.store.decorate(self.agent, self.path, self.result(), dict(mapping)), self.result())
        self.assertEqual(self.store.snapshot(dict(self.agent, session=PROMPT), self.path)[1], {})
        self.assertEqual(self.store.snapshot(dict(self.agent, cli='codex'), self.path)[1], {})
        self.path.rename(self.path.with_suffix('.old'))
        self.write()
        self.assertEqual(self.snapshot()[1], {})
        self.assertEqual(self.store.decorate(self.agent, self.path, self.result(), mapping), self.result())

    def test_source_and_state_symlinks_hardlinks_fifo_and_modes_are_rejected(self):
        self.assertTrue(self.capture())
        for kind in ['symlink', 'hardlink', 'fifo', 'public']:
            original = self.statefile().read_bytes()
            self.statefile().unlink()
            backing = self.root / ('backing-' + kind)
            backing.write_bytes(original)
            backing.chmod(0o600)
            if kind == 'symlink':
                self.statefile().symlink_to(backing)
            elif kind == 'hardlink':
                os.link(backing, self.statefile())
            elif kind == 'fifo':
                os.mkfifo(self.statefile(), 0o600)
            else:
                self.statefile().write_bytes(original)
                self.statefile().chmod(0o644)
            with self.subTest(kind=kind):
                self.assertEqual(self.snapshot()[1], {})
                self.assertFalse(self.capture())
            self.statefile().unlink()
            self.statefile().write_bytes(original)
            self.statefile().chmod(0o600)
        self.statefile().parent.chmod(0o755)
        self.assertEqual(self.snapshot()[1], {})
        self.assertFalse(self.capture())
        self.statefile().parent.chmod(0o700)
        self.path.rename(self.path.with_suffix('.real'))
        self.path.symlink_to(self.path.with_suffix('.real'))
        self.assertFalse(self.capture())
        self.assertEqual(self.snapshot()[1], {})

    def test_lock_is_nonblocking_and_never_replaced(self):
        self.assertTrue(self.capture())
        lock_path = self.statefile().with_suffix('.lock')
        inode = lock_path.stat().st_ino
        with lock_path.open('rb') as lock:
            status.fcntl.flock(lock, status.fcntl.LOCK_EX | status.fcntl.LOCK_NB)
            self.assertFalse(self.capture())
        self.assertEqual(lock_path.stat().st_ino, inode)

    def test_malformed_oversized_duplicate_state_and_unknown_fields(self):
        self.assertTrue(self.capture())
        original = self.statefile().read_bytes()
        for invalid in [b'{', b'{}', b'{"records":{},"records":{}}',
                        b'x' * (status.MAX_STATE + 1), b'{"records":NaN}']:
            self.statefile().write_bytes(invalid)
            self.assertEqual(self.snapshot()[1], {})
            self.assertFalse(self.capture())
        self.statefile().write_bytes(original)
        raw = json.loads(original)
        raw['records'][ANSWER]['fields']['untrusted'] = 'private'
        self.statefile().write_text(json.dumps(raw))
        self.assertNotIn('untrusted', self.snapshot()[1][ANSWER]['fields'])

    def test_revision_uses_normalized_accepted_records_not_file_format(self):
        self.assertTrue(self.capture())
        before, _ = self.snapshot()
        raw = json.loads(self.statefile().read_bytes())
        raw['ignored'] = 'not exposed'
        raw['records'][ANSWER]['ignored'] = 'also not exposed'
        self.statefile().write_text(json.dumps(raw, indent=4, sort_keys=True))
        self.assertEqual(self.snapshot()[0], before)

    def test_retention_is_newest_insertion_not_lexical_uuid(self):
        self.assertTrue(self.capture())
        with status._source(self.path, SESSION) as (_fd, _info, binding):
            for number in range(130, 0, -1):
                key = str(uuid.UUID(int=number))
                self.assertTrue(self.store._save(SESSION, binding, key,
                                dict(fingerprint='f' * 64, fields={'model': 'example'},
                                     sampled_at=NOW)))
        records = self.snapshot()[1]
        self.assertEqual(len(records), 128)
        self.assertNotIn(ANSWER, records)
        self.assertNotIn(str(uuid.UUID(int=130)), records)
        self.assertEqual(list(records)[-1], str(uuid.UUID(int=1)))

    def test_required_native_payload_fields(self):
        for key in ['session_id', 'prompt_id', 'version', 'transcript_path', 'model',
                    'context_window']:
            original = self.payload.pop(key)
            with self.subTest(missing=key):
                self.assertFalse(self.capture())
            self.payload[key] = original
        for key in ['session_id', 'prompt_id']:
            original = self.payload[key]
            for invalid in [original.upper(), original.replace('-', ''), '', None]:
                # These fixtures have no letters, so uppercase is unchanged.
                if invalid == original:
                    continue
                self.payload[key] = invalid
                self.assertFalse(self.capture())
            self.payload[key] = original
        self.assertFalse((self.state / 'response-status').exists())

    def test_paths_must_be_exact_session_regular_files_under_effective_root(self):
        original = self.payload['transcript_path']
        for invalid in ['relative.jsonl', str(self.root / self.path.name),
                        str(self.project / (PROMPT + '.jsonl')),
                        str(self.project / '..' / 'example-project' / self.path.name)]:
            self.payload['transcript_path'] = invalid
            self.assertFalse(self.capture())
        self.payload['transcript_path'] = original
        self.assertFalse(status.capture(self.payload, self.state, 'relative-config'))
        self.state.mkdir(mode=0o700, exist_ok=True)
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config)}):
            self.assertTrue(status.capture(self.payload, self.state))

    def test_default_config_root_and_relative_environment_fail_closed(self):
        self.config.rename(self.root / '.claude')
        self.config = self.root / '.claude'
        self.path = self.config / 'projects' / 'example-project' / self.path.name
        self.payload['transcript_path'] = str(self.path)
        self.state.mkdir(mode=0o700)
        outside_home = tempfile.TemporaryDirectory(prefix='response-status-outside-')
        self.addCleanup(outside_home.cleanup)
        self.state = Path(outside_home.name)
        with patch.dict(os.environ, {}, clear=True), patch.object(status.Path, 'home', return_value=self.root):
            self.assertTrue(status.capture(self.payload, self.state))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': 'relative'}):
            self.assertFalse(status.capture(self.payload, self.state))

    def test_final_must_be_current_active_completed_plain_assistant(self):
        original = json.loads(json.dumps(self.answer))
        invalid = [dict(type='user'), dict(isMeta=True), dict(isCompactSummary=True),
                   dict(sessionId=PROMPT), dict(parentUuid=PROMPT),
                   dict(timestamp=None), dict(timestamp='2020-01-01T00:00:00Z')]
        for change in invalid:
            self.answer = dict(original, **change)
            self.write()
            self.assertFalse(self.capture(), repr(change))
        self.answer = original
        for reason in [None, 'tool_use', 'max_tokens', 'stop_sequence']:
            self.answer['message']['stop_reason'] = reason
            self.write()
            self.assertFalse(self.capture())
        self.answer['message']['stop_reason'] = 'end_turn'
        for content in [[{'type': 'tool_use', 'name': 'example'}], 'Saved answer',
                        [{'type': 'text', 'text': '\x1b[31mSaved answer'}],
                        [{'type': 'text', 'text': '<system-reminder>hidden'}],
                        [{'type': 'text', 'text': 'a\u202eb'}]]:
            self.answer['message']['content'] = content
            self.write()
            self.assertFalse(self.capture())

    def test_next_prompt_or_nonfinal_assistant_blocks_previous_final(self):
        following = dict(self.user, uuid=PROMPT, parentUuid=ANSWER, promptId=USER)
        self.write([self.user, self.answer, following])
        self.assertFalse(self.capture())
        following = dict(self.answer, uuid=PROMPT, parentUuid=ANSWER,
                         message=dict(self.answer['message'], id='another', stop_reason=None))
        self.write([self.user, self.answer, following])
        self.assertFalse(self.capture())

    def test_prompt_match_is_exact_most_recent_ordinary_ancestor(self):
        self.user['promptId'] = ANSWER
        self.write()
        self.assertFalse(self.capture())
        earlier = dict(self.user, uuid=PROMPT, promptId=PROMPT)
        self.user['parentUuid'] = PROMPT
        self.write([earlier, self.user, self.answer])
        self.assertFalse(self.capture())  # Do not skip an intervening ordinary prompt.
        self.user['promptId'] = PROMPT
        self.user['isMeta'] = True
        self.user['parentUuid'] = None
        self.write()
        self.assertFalse(self.capture())

    def test_tool_result_ancestors_do_not_replace_ordinary_prompt(self):
        tool = dict(uuid=PROMPT, parentUuid=USER, sessionId=SESSION, type='user',
                    message={'content': [{'type': 'tool_result', 'content': 'Tool result'}]})
        self.answer['parentUuid'] = PROMPT
        self.write([self.user, tool, self.answer])
        self.assertTrue(self.capture())

    def test_usage_and_model_must_match_no_null_zero_bool_or_partial_usage(self):
        self.payload['model']['id'] = 'different'
        self.assertFalse(self.capture())
        self.payload['model']['id'] = 'example-model'
        for key in USAGE:
            for invalid in [True, -1, None, 1.0, USAGE[key] + 1]:
                self.payload['context_window']['current_usage'] = dict(USAGE, **{key: invalid})
                self.assertFalse(self.capture())
        for usage in [None, {}, {key: 0 for key in USAGE}]:
            self.payload['context_window']['current_usage'] = usage
            self.assertFalse(self.capture())
        self.payload['context_window']['current_usage'] = dict(USAGE)
        self.assertTrue(self.capture())

    def test_native_catalog_capitalization_matches_only_the_same_ascii_model_id(self):
        self.payload['model']['id'] = 'EXAMPLE-MODEL'
        self.assertTrue(self.capture())
        self.assertEqual(self.snapshot()[1][ANSWER]['fields']['model'], 'Example')
        for different in ('example-model-v2', 'other-model', 'example-model[1m]', 'example-model '):
            self.payload['model']['id'] = different
            diagnostic = {}
            self.assertFalse(status.capture(self.payload, self.state, self.config, diagnostic=diagnostic))
            self.assertFalse(diagnostic['model_match'])
            self.assertTrue(diagnostic['usage_match'])

    def test_freshness_explicit_timezone_finite_not_future(self):
        for value in [stamp(NOW - 121), stamp(NOW + 0.001), '2027-01-01T00:00:00',
                      'not-a-time', '', 123, None]:
            self.answer['timestamp'] = value
            self.write()
            self.assertFalse(self.capture(), repr(value))
        self.answer['timestamp'] = stamp(NOW - 120)
        self.write()
        self.assertTrue(self.capture())

    def test_duplicate_uuid_native_id_cycles_and_malformed_records_omit(self):
        for rows in [[self.user, self.answer, self.answer],
                     [self.user, dict(self.answer, uuid=PROMPT), self.answer],
                     [dict(self.user, parentUuid=ANSWER, message={'content': []}), self.answer]]:
            self.write(rows)
            self.assertFalse(self.capture())
        self.write()
        with self.path.open('ab') as stream:
            stream.write(b'{"uuid":"duplicate","uuid":"duplicate"}\n')
        self.assertFalse(self.capture())
        self.write()
        with self.path.open('ab') as stream:
            stream.write(b'not JSON\n')
        self.assertFalse(self.capture())

    def test_bounded_tail_complete_newlines_and_display_text_truncation(self):
        self.answer['message']['content'] = [{'type': 'text', 'text': 'x' * 65000},
                                             {'type': 'text', 'text': 'tail'}]
        padding = {'type': 'progress', 'data': 'p' * (status.MAX_TRANSCRIPT + 100)}
        self.write([padding, self.user, self.answer], suffix=b'{"incomplete":')
        self.assertTrue(self.capture())
        message = dict(id=ANSWER, text='x' * 64000, timestamp=stamp())
        self.assertEqual(self.snapshot()[1][ANSWER]['fingerprint'], status.fingerprint(message))

    def test_sidechain_never_supplies_association(self):
        self.answer['isSidechain'] = True
        self.write()
        self.assertFalse(self.capture())
        self.answer.pop('isSidechain')
        self.user['isSidechain'] = True
        self.write()
        self.assertFalse(self.capture())

    def test_cache_observation_strict_and_display_name_fallback(self):
        for cache in [{}, {'warm': True}, {'warm': True, 'caching_observed': 1},
                      {'warm': 1, 'caching_observed': True},
                      {'warm': False, 'caching_observed': False}]:
            payload = dict(self.payload, prompt_cache=cache)
            self.assertNotIn('cache_state', status._payload_fields(payload))
        self.assertEqual(status._payload_fields(dict(self.payload, prompt_cache={
            'warm': False, 'caching_observed': True}))['cache_state'], 'cold')
        self.payload['model']['display_name'] = 'unsafe\nlabel'
        self.assertTrue(self.capture())
        self.assertEqual(self.snapshot()[1][ANSWER]['fields']['model'], 'example-model')

    def test_source_mutation_during_read_prevents_capture(self):
        original = status._final
        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            with self.path.open('ab') as stream:
                stream.write(b'\n')
            return result
        with patch.object(status, '_final', side_effect=mutate):
            self.assertFalse(self.capture())
        self.assertFalse((self.state / 'response-status').exists())

    def test_missing_state_root_is_not_created_and_home_or_0755_is_rejected(self):
        missing = self.root / 'missing' / 'nested-state'
        self.assertFalse(status.capture(self.payload, missing, self.config))
        self.assertFalse(missing.parent.exists())
        self.state.mkdir(mode=0o700)
        with patch.object(status.Path, 'home', return_value=self.root):
            self.assertFalse(status.capture(self.payload, self.state, self.config))
            self.assertEqual(self.snapshot()[1], {})
        self.assertFalse((self.state / 'response-status').exists())
        self.state.chmod(0o755)
        self.assertFalse(status.capture(self.payload, self.state, self.config))
        self.assertEqual(self.snapshot()[1], {})
        self.assertFalse((self.state / 'response-status').exists())

    def test_wrong_uid_and_unsafe_directory_fail_closed(self):
        self.state.mkdir(mode=0o777)
        self.state.chmod(0o777)
        self.assertFalse(self.capture())
        self.state.chmod(0o700)
        with patch.object(status.os, 'getuid', return_value=os.getuid() + 1):
            self.assertFalse(self.capture())
            self.assertEqual(self.snapshot()[1], {})

    def test_lock_symlink_and_fifo_fail_without_blocking(self):
        self.assertTrue(self.capture())
        lock = self.statefile().with_suffix('.lock')
        lock.unlink()
        lock.symlink_to(self.statefile())
        self.assertFalse(self.capture())
        lock.unlink()
        os.mkfifo(lock, 0o600)
        self.assertFalse(self.capture())

    def test_source_fifo_hardlink_and_symlinked_parent_fail_closed(self):
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        self.assertFalse(self.capture())
        self.assertEqual(self.snapshot()[1], {})
        self.path.unlink()
        self.write()
        sibling = self.project / 'linked-transcript'
        os.link(self.path, sibling)
        self.assertFalse(self.capture())
        sibling.unlink()
        real = self.config / 'projects' / 'real-project'
        self.project.rename(real)
        self.project.symlink_to(real, target_is_directory=True)
        self.assertFalse(self.capture())
        self.assertEqual(self.snapshot()[1], {})

    def test_configured_root_symlink_supports_alias_and_canonical_transcript_paths(self):
        alias = self.root / 'config-alias'
        alias.symlink_to(self.config, target_is_directory=True)
        alias_path = alias / 'projects' / self.project.name / self.path.name
        self.payload['transcript_path'] = str(alias_path)
        self.state.mkdir(mode=0o700)
        self.assertTrue(status.capture(self.payload, self.state, alias))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(alias)}):
            revision, through_alias = self.store.snapshot(self.agent, alias_path)
            self.assertIn(ANSWER, through_alias)
            self.assertEqual(self.store.snapshot(self.agent, self.path), (revision, through_alias))
            result = self.store.decorate(self.agent, alias_path, self.result(), through_alias)
            self.assertEqual(result['messages'][0]['response_status']['context_used_percentage'], 8)
        # No state rewrite, even when a producer reports the physical spelling.
        self.payload['transcript_path'] = str(self.path)
        self.assertFalse(status.capture(self.payload, self.state, alias))
        self.assertEqual(self.store.snapshot(self.agent, self.path)[0], revision)

    def test_default_claude_root_symlink_is_supported_without_environment_override(self):
        home = self.root / 'fake-home'
        home.mkdir()
        (home / '.claude').symlink_to(self.config, target_is_directory=True)
        alias_path = home / '.claude' / 'projects' / self.project.name / self.path.name
        self.payload['transcript_path'] = str(alias_path)
        self.state.mkdir(mode=0o700)
        with patch.dict(os.environ, {}, clear=True), patch.object(status.Path, 'home', return_value=home):
            self.assertTrue(status.capture(self.payload, self.state))
            self.assertIn(ANSWER, self.store.snapshot(self.agent, alias_path)[1])

    def test_root_alias_does_not_allow_project_or_transcript_links_or_outside_paths(self):
        alias = self.root / 'config-alias'
        alias.symlink_to(self.config, target_is_directory=True)
        self.state.mkdir(mode=0o700)
        self.payload['transcript_path'] = str(self.path)
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(alias)}):
            original = self.path.read_bytes()
            moved = self.root / self.path.name
            self.path.rename(moved)
            self.path.symlink_to(moved)
            self.assertFalse(status.capture(self.payload, self.state, alias))
            self.assertEqual(self.snapshot()[1], {})
            self.path.unlink()
            self.path.write_bytes(original)
            self.payload['transcript_path'] = str(moved)
            self.assertFalse(status.capture(self.payload, self.state, alias))
            self.payload['transcript_path'] = str(self.path)
            physical = self.config / 'projects' / 'other-project'
            self.project.rename(physical)
            self.project.symlink_to(physical, target_is_directory=True)
            self.assertFalse(status.capture(self.payload, self.state, alias))
            self.assertEqual(self.snapshot()[1], {})
        self.assertFalse((self.state / 'response-status').exists())

    def test_root_alias_retarget_during_read_fails_before_any_snapshot_write(self):
        alias = self.root / 'config-alias'
        alias.symlink_to(self.config, target_is_directory=True)
        replacement = self.root / 'replacement-config'
        replacement.mkdir()
        self.payload['transcript_path'] = str(alias / 'projects' / self.project.name / self.path.name)
        self.state.mkdir(mode=0o700)
        original = status._final
        def retarget(*args, **kwargs):
            result = original(*args, **kwargs)
            alias.unlink()
            alias.symlink_to(replacement, target_is_directory=True)
            return result
        with patch.object(status, '_final', side_effect=retarget):
            self.assertFalse(status.capture(self.payload, self.state, alias))
        self.assertFalse((self.state / 'response-status').exists())

    def test_reader_rejects_retargeted_alias_instead_of_reusing_old_binding(self):
        alias = self.root / 'config-alias'
        alias.symlink_to(self.config, target_is_directory=True)
        self.state.mkdir(mode=0o700)
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(alias)}):
            self.assertTrue(status.capture(self.payload, self.state, alias))
            alias_path = alias / 'projects' / self.project.name / self.path.name
            _, mapping = self.store.snapshot(self.agent, alias_path)
            replacement = self.root / 'replacement-config'
            target = replacement / 'projects' / self.project.name
            target.mkdir(parents=True)
            (target / self.path.name).write_bytes(self.path.read_bytes())
            alias.unlink()
            alias.symlink_to(replacement, target_is_directory=True)
            self.assertEqual(self.store.snapshot(self.agent, alias_path)[1], {})
            self.assertEqual(self.store.decorate(self.agent, alias_path, self.result(), mapping), self.result())

    def test_state_root_and_subdirectory_symlinks_fail_closed(self):
        real = self.root / 'real-state'
        real.mkdir(mode=0o700)
        self.state.symlink_to(real, target_is_directory=True)
        self.assertFalse(self.capture())
        self.assertEqual(self.snapshot()[1], {})
        self.state.unlink()
        self.state.mkdir(mode=0o700)
        (self.state / 'response-status').symlink_to(real, target_is_directory=True)
        self.assertFalse(self.capture())
        self.assertEqual(self.snapshot()[1], {})

    def test_linked_thinking_and_prose_share_native_response_id_safely(self):
        thinking = dict(self.answer, uuid=PROMPT, parentUuid=USER,
                        message=dict(self.answer['message'], stop_reason='end_turn',
                                     content=[{'type': 'thinking', 'thinking': 'internal'}]))
        self.answer['parentUuid'] = PROMPT
        self.write([self.user, thinking, self.answer])
        self.assertTrue(self.capture())
        self.assertEqual(set(self.snapshot()[1]), {ANSWER})
        self.assertNotIn('internal', self.statefile().read_text())

    def test_duplicate_native_id_with_prose_tool_detached_or_mismatched_usage_is_rejected(self):
        for change in ('prose', 'tool', 'detached', 'usage'):
            thinking = dict(self.answer, uuid=PROMPT, parentUuid=USER,
                            message=dict(self.answer['message'], stop_reason=None,
                                         content=[{'type': 'thinking', 'thinking': 'internal'}]))
            self.answer['parentUuid'] = PROMPT
            if change == 'prose':
                thinking['message']['content'] = [{'type':'text','text':'Another prose answer'}]
            elif change == 'tool':
                thinking['message']['content'] = [{'type':'tool_use','id':'tool','name':'Read','input':{}}]
            elif change == 'detached':
                self.answer['parentUuid'] = USER
            else:
                thinking['message']['usage'] = dict(USAGE, output_tokens=USAGE['output_tokens']+1)
            self.write([self.user, thinking, self.answer])
            self.assertFalse(self.capture(), change)

    def test_explicit_native_completion_notice_can_anchor_its_own_prompt(self):
        self.user['message']['content'] = '<task-notification>\n<status>completed</status>\n</task-notification>'
        self.write()
        self.assertTrue(self.capture())
        self.assertIn(ANSWER, self.snapshot()[1])
        self.payload['prompt_id'] = USER
        diagnostic = {}
        self.assertFalse(status.capture(self.payload, self.state, self.config, diagnostic=diagnostic))
        self.assertEqual(diagnostic['reason'], 'prompt_mismatch')

    def test_linked_native_turn_bookkeeping_does_not_hide_final_answer(self):
        stop_id = str(uuid.UUID(int=901))
        duration_id = str(uuid.UUID(int=902))
        stop = dict(uuid=stop_id, parentUuid=ANSWER, sessionId=SESSION, type='system',
                    subtype='stop_hook_summary', preventedContinuation=False)
        duration = dict(uuid=duration_id, parentUuid=stop_id, sessionId=SESSION,
                        type='system', subtype='turn_duration', isMeta=True)
        self.write([self.user, self.answer, stop, duration])
        self.assertTrue(self.capture())
        self.assertIn(ANSWER, self.snapshot()[1])

    def test_old_turn_bookkeeping_cannot_hide_newer_prompt_or_unknown_record(self):
        for record_type in ('user', 'assistant', 'attachment', 'system'):
            intervening = dict(uuid=str(uuid.UUID(int=904)), parentUuid=ANSWER,
                               sessionId=SESSION, type=record_type, message={'content':'New activity'})
            stop = dict(uuid=str(uuid.UUID(int=905)), parentUuid=ANSWER, sessionId=SESSION,
                        type='system', subtype='stop_hook_summary', preventedContinuation=False)
            duration = dict(uuid=str(uuid.UUID(int=906)), parentUuid=stop['uuid'], sessionId=SESSION,
                            type='system', subtype='turn_duration')
            self.write([self.user, self.answer, intervening, stop, duration])
            self.assertFalse(self.capture(), record_type)

    def test_unknown_unlinked_or_blocked_bookkeeping_never_reuses_old_answer(self):
        for change in ('unknown', 'detached', 'prevented', 'missing-flag', 'new-user'):
            extra = dict(uuid=str(uuid.UUID(int=903)), parentUuid=ANSWER, sessionId=SESSION,
                         type='system', subtype='stop_hook_summary', preventedContinuation=False)
            if change == 'unknown':
                extra['subtype'] = 'informational'
            elif change == 'detached':
                extra['parentUuid'] = PROMPT
            elif change == 'prevented':
                extra['preventedContinuation'] = True
            elif change == 'missing-flag':
                del extra['preventedContinuation']
            else:
                extra.update(type='user', message={'content':'A new prompt'})
            self.write([self.user, self.answer, extra])
            self.assertFalse(self.capture(), change)

    def test_capture_diagnostics_are_bounded_metadata_only_and_preserve_fields(self):
        diagnostic = {}
        self.state.mkdir(mode=0o700)
        self.assertTrue(status.capture(self.payload, self.state, self.config, diagnostic=diagnostic))
        self.assertEqual(diagnostic['reason'], 'captured')
        status._write_diagnostic(self.payload, self.state, dict(diagnostic, secret='private', path=str(self.path)))
        file = self.statefile().with_suffix('.diagnostic')
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        saved = json.loads(file.read_bytes())
        self.assertEqual(saved['reason'], 'captured')
        self.assertNotIn('secret', saved)
        self.assertNotIn('path', saved)
        self.assertLess(file.stat().st_size, 1024)
        for private in (SESSION, PROMPT, str(self.path), 'Saved answer'):
            self.assertNotIn(private, file.read_text())
        self.payload['prompt_id'] = USER
        diagnostic = {}
        self.assertFalse(status.capture(self.payload, self.state, self.config, diagnostic=diagnostic))
        self.assertEqual(diagnostic['reason'], 'prompt_mismatch')

    def test_reader_revision_never_depends_on_wall_clock(self):
        self.assertTrue(self.capture())
        before = self.snapshot()
        with patch.object(status.time, 'time', return_value=NOW + 100000):
            self.assertEqual(self.snapshot(), before)


class MainTests(unittest.TestCase):
    def invoke(self, raw=b'{}', command=None, arguments=None, run_effect=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        stdin = io.TextIOWrapper(io.BytesIO(raw), encoding='utf-8')
        arguments = ['--state-dir', '/nonexistent-example-state'] if arguments is None else arguments
        if command is not None:
            arguments += ['--'] + command
        with patch.object(status.sys, 'stdin', stdin), redirect_stdout(stdout), redirect_stderr(stderr), \
                patch.object(status, 'capture', return_value=False) as capture, \
                patch.object(status.subprocess, 'run', side_effect=run_effect,
                             return_value=subprocess.CompletedProcess([], 0)) as run:
            result = status.main(arguments)
        return result, stdout.getvalue(), stderr.getvalue(), capture, run

    def test_exact_byte_forwarding_once_no_shell_timeout_stdout_unchanged(self):
        raw = b' {"private":"example", "a":1}\n'
        result, out, err, capture, run = self.invoke(raw, ['chosen-command', '--flag', 'x; y'])
        self.assertEqual((result, out, err), (0, '', ''))
        capture.assert_called_once()
        run.assert_called_once_with(['chosen-command', '--flag', 'x; y'], input=raw,
                                    shell=False, timeout=5)
        self.assertNotIn('stdout', run.call_args.kwargs)

    def test_malformed_duplicate_nonfinite_json_still_chains_without_capture(self):
        for raw in [b'{', b'[]', b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}',
                    b'\xff', b'\xff\xfe{\x00}\x00']:
            result, out, err, capture, run = self.invoke(raw, ['chosen-command'])
            self.assertEqual((result, out, err), (0, '', ''))
            capture.assert_not_called()
            self.assertEqual(run.call_args.kwargs['input'], raw)

    def test_oversized_input_not_captured_or_forwarded_and_errors_are_generic(self):
        result, out, err, capture, run = self.invoke(b'x' * (status.MAX_INPUT + 1), ['chosen-command'])
        self.assertEqual(result, 1)
        self.assertEqual(out, '')
        self.assertEqual(err, 'Status snapshot: input exceeds limit.\n')
        capture.assert_not_called()
        run.assert_not_called()

    def test_no_downstream_prints_normalized_summary_not_json_or_private_data(self):
        payload = dict(model={'id': 'example'}, cost={'total_cost_usd': 0.5},
                       context_window={'used_percentage': 12},
                       prompt_cache={'caching_observed': True, 'warm': False},
                       cwd='/private-example', secret='not for display')
        result, out, err, _, run = self.invoke(json.dumps(payload).encode())
        self.assertEqual(result, 0)
        self.assertEqual(out, 'Model: example | Context: 12% | Session cost: $0.5 | Cache snapshot: cold\n')
        self.assertEqual(err, '')
        run.assert_not_called()

    def test_downstream_failure_is_generic_and_never_retried(self):
        for error in [OSError('private filename'), subprocess.TimeoutExpired('private command', 5)]:
            result, out, err, _, run = self.invoke(command=['chosen-command'], run_effect=error)
            self.assertEqual(result, 1)
            self.assertEqual(out, '')
            self.assertEqual(err, 'Status snapshot: downstream command unavailable.\n')
            run.assert_called_once()

    def test_arguments_require_explicit_state_and_command_delimiter_with_bounds(self):
        for args in [[], ['--state-dir', 'relative'], ['--state-dir', '/x', 'command'],
                     ['--state-dir', '/x', '--'], ['--unknown', '/x'],
                     ['--state-dir', '/x', '--', 'x' * 33000],
                     ['--state-dir', '/x', '--'] + ['x'] * 130,
                     ['--state-dir', '/x', '--', 'bad\x00command']]:
            result, out, err, capture, run = self.invoke(arguments=args)
            self.assertEqual(result, 2)
            self.assertEqual(out, '')
            self.assertEqual(err, 'Status snapshot: invalid arguments.\n')
            capture.assert_not_called()
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
