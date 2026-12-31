"""Synthetic receipt/compaction fixtures only; no live CLI, forge, or model calls."""
from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

spec = importlib.util.spec_from_file_location('harken_origin_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

URL = 'https://forge.example/team/project/pull/42'


class ReviewOriginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agent = dict(id='a' * 64, session=str(uuid.uuid4()), server='fixture', pane='p1',
                          terminal='t1', cli='claude', project='/fixture/project', status='idle')
        self.path = self.root / (self.agent['session'] + '.jsonl')
        self.path.write_bytes(b'')
        self.journal = server.SubmissionJournal(self.root / 'state')
        self.rows = []
        self.prompt_id = str(uuid.uuid4())
        self.request_id = str(uuid.uuid4())
        self.text = self.prompt()
        self.addCleanup(patch.stopall)
        patch.object(server, 'run', side_effect=AssertionError('No real native commands')).start()
        patch.object(server.subprocess, 'run', side_effect=AssertionError('No real subprocesses')).start()

    def prompt(self, action='review'):
        return (('Re-review ' if action == 'rereview' else 'Review ') + URL
                + ' using the PR skill and a read-only subagent.\n- Work: '
                + ('Verify prior feedback and assess only subsequent changes plus relevant validation evidence.'
                   if action == 'rereview' else 'Assess current changes and relevant validation evidence.')
                + '\n- Limits: No code changes or external actions, including thread resolution.'
                + '\n- Result: Use the Harken completion contract with final Status and Next lines.')

    def add(self, role, text='', uid=None, **fields):
        row = dict(uuid=uid or str(uuid.uuid4()), parentUuid=self.rows[-1]['uuid'] if self.rows else None,
                   type=role, message={'content': text}, sessionId=self.agent['session'])
        row.update(fields)
        self.rows.append(row)
        self.write()
        return row

    def write(self):
        self.path.write_bytes(b''.join(json.dumps(row).encode() + b'\n' for row in self.rows))

    def wrapped(self, text=None):
        return '<pasted_content id="fixture_1">\n' + (self.text if text is None else text) + '\n</pasted_content id="fixture_1">'

    def receipt(self, action='review', **changes):
        info = self.path.stat()
        payload = dict(request_id=self.request_id, thread=self.agent['id'], text=self.text,
                       pr_action=dict(generation='c' * 32, version=1, snapshot_id='d' * 64,
                                      action=action, number=42))
        row = dict(request_id=self.request_id, thread=self.agent['id'], digest='synthetic', state='observed',
                   detail='Synthetic accepted receipt', payload=json.dumps(payload), source=str(self.path),
                   dev=info.st_dev, inode=info.st_ino, offset=0, observed_uuid=self.prompt_id,
                   session_key=self.agent['session'], created_at=1, forwarded_at=1, provider='claude')
        row.update(changes)
        with sqlite3.connect(self.journal.path) as db:
            db.execute('INSERT INTO requests (' + ','.join(row) + ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))
        return row

    def candidates(self):
        return self.journal.review_origins(self.agent, self.path)

    def recent(self, **kwargs):
        return server.recent(self.path, review_origins=self.candidates(), **kwargs)

    def origin(self, action='review', prompt_id=None, request_id=None):
        return dict(schema_version=1, request_id=request_id or self.request_id, action=action,
                    prompt_id=prompt_id or self.prompt_id)

    def compact(self, **changes):
        previous = self.rows[-1]['uuid']
        boundary = self.add('system', parentUuid=None, subtype='compact_boundary', logicalParentUuid=previous)
        boundary.update(changes)
        self.write()
        self.add('user', 'Synthetic internal summary', isCompactSummary=True)
        return boundary

    def test_exact_wrapped_review_pairs_origins_without_copying_history(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Actual saved assessment, deliberately no footer.')
        self.receipt()
        raw, database = self.path.read_bytes(), self.journal.path.read_bytes()
        messages = self.recent()['messages']
        self.assertEqual([m['harken_pr_origin'] for m in messages], [self.origin()] * 2)
        self.assertEqual(messages[0]['text'], self.wrapped())
        self.assertNotIn('harken-pr-review', messages[1]['text'])
        self.assertEqual(set(messages[1]['harken_pr_origin']), {'schema_version', 'request_id', 'action', 'prompt_id'})
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.journal.path.read_bytes(), database)
        self.assertNotIn(str(self.root), json.dumps(messages))

    def test_exact_unwrapped_and_text_block_rows_are_verified(self):
        for content in (self.text, [{'type': 'text', 'text': self.text}]):
            with self.subTest(content_type=type(content).__name__):
                self.rows = []
                self.add('user', content, uid=self.prompt_id)
                self.add('assistant', 'Saved result')
                if not self.candidates():
                    self.receipt()
                self.assertEqual(self.recent()['messages'][-1]['harken_pr_origin'], self.origin())

    def test_native_paste_outer_whitespace_reconciles_then_pairs_exact_origin(self):
        # Match the native receipt fixture: two leading LF and one trailing LF.
        # CRLF and tabs are legal outside the LF-delimited wrapper only.
        envelopes = [self.wrapped(), '\n\n' + self.wrapped() + '\n',
                     self.wrapped() + '\n', '\t' + self.wrapped() + '\t',
                     '\r\n\t ' + self.wrapped() + '\t\r\n']
        for content in envelopes:
            for blocks in (False, True):
                with self.subTest(envelope=repr(content[:30]), blocks=blocks):
                    self.rows = []
                    with sqlite3.connect(self.journal.path) as db:
                        db.execute('DELETE FROM requests')
                    self.add('user', [{'type': 'text', 'text': content}] if blocks else content,
                             uid=self.prompt_id)
                    self.add('assistant', 'Actual saved result, no fabricated footer')
                    self.receipt(state='accepted', observed_uuid=None)
                    raw = self.path.read_bytes()
                    with self.journal.lock, sqlite3.connect(self.journal.path) as db:
                        db.row_factory = sqlite3.Row
                        row = db.execute('SELECT * FROM requests WHERE request_id=?', (self.request_id,)).fetchone()
                        observed = self.journal.reconcile_one(db, row)
                        self.assertEqual(observed['state'], 'observed')
                        self.assertEqual(observed['observed_uuid'], self.prompt_id)
                    messages = self.recent()['messages']
                    self.assertEqual([m['harken_pr_origin'] for m in messages], [self.origin()] * 2)
                    self.assertEqual(messages[0]['text'], server.display_text(content))
                    self.assertEqual(self.path.read_bytes(), raw)

    def test_outer_whitespace_does_not_bypass_receipt_or_raw_body_checks(self):
        self.add('user', '\n\n' + self.wrapped() + '\n', uid=self.prompt_id)
        self.add('assistant', 'Saved result')
        self.receipt(state='accepted')
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))
        with sqlite3.connect(self.journal.path) as db:
            db.execute("UPDATE requests SET state='observed'")
        self.assertEqual(self.recent()['messages'][-1]['harken_pr_origin'], self.origin())
        self.rows[0]['message']['content'] = '\n\n' + self.wrapped(self.text + ' ') + '\n'
        self.write()
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_read_only_candidates_do_not_expire_pending_requests(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt()
        self.receipt(request_id=str(uuid.uuid4()), observed_uuid=None, state='unknown', forwarded_at=0)
        before = self.journal.path.read_bytes()
        with patch.object(self.journal, 'connect', side_effect=AssertionError('Read-only path required')):
            self.assertEqual(len(self.candidates()), 1)
        self.assertEqual(self.journal.path.read_bytes(), before)
        with sqlite3.connect(self.journal.path) as db:
            self.assertEqual(db.execute("SELECT state FROM requests WHERE observed_uuid IS NULL").fetchone()[0], 'unknown')

    def test_receipt_filters_state_provider_session_thread_source_identity_and_offset(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        cases = [dict(state=state) for state in ('accepted', 'unknown', 'acknowledged', 'discarded', 'submitted')]
        cases += [dict(forwarded_at=0), dict(provider='codex'), dict(session_key=str(uuid.uuid4())),
                  dict(thread='b' * 64), dict(source=str(self.root / 'other.jsonl')),
                  dict(dev=-1), dict(inode=-1), dict(offset=-1), dict(offset=self.path.stat().st_size + 1),
                  dict(request_id='not-a-request-id'), dict(observed_uuid='not-a-turn-id')]
        for changes in cases:
            with self.subTest(changes=changes):
                self.receipt(**changes)
                self.assertEqual(self.candidates(), [])
                with sqlite3.connect(self.journal.path) as db:
                    db.execute('DELETE FROM requests')

    def test_payload_identity_action_number_and_shape_are_validated(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        base = json.loads(self.receipt()['payload'])
        with sqlite3.connect(self.journal.path) as db:
            db.execute('DELETE FROM requests')
        bad = ['null', '[]', '{', json.dumps(dict(base, text='Review another task')),
               json.dumps(dict(base, thread='b' * 64)), json.dumps(dict(base, request_id=str(uuid.uuid4()))),
               json.dumps(dict(base, attachment_ids=[])), json.dumps(dict(base, text=self.text + 'x' * 33000))]
        for action in (dict(base['pr_action'], number=43), dict(base['pr_action'], action='rereview'),
                       dict(base['pr_action'], action='approve'), dict(base['pr_action'], number=True), {}):
            bad.append(json.dumps(dict(base, pr_action=action)))
        for payload in bad:
            with self.subTest(payload=payload[:100]):
                self.receipt(payload=payload)
                self.assertEqual(self.candidates(), [])
                with sqlite3.connect(self.journal.path) as db:
                    db.execute('DELETE FROM requests')

    def test_duplicate_observed_uuid_fails_closed_even_across_threads(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt()
        self.receipt(request_id=str(uuid.uuid4()), thread='b' * 64, session_key=str(uuid.uuid4()))
        self.assertEqual(self.candidates(), [])

    def test_absent_receipt_absent_row_and_off_branch_row_never_invent_origins(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result', harken_pr_origin=self.origin())
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))
        self.receipt(observed_uuid=str(uuid.uuid4()))
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))
        with sqlite3.connect(self.journal.path) as db:
            db.execute('DELETE FROM requests')
        self.receipt()
        self.add('user', 'Other branch', parentUuid=None)
        self.add('assistant', 'Unrelated result')
        self.assertEqual(len(self.recent()['messages']), 2)
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_raw_user_exactness_and_single_whole_matching_wrapper_required(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result')
        self.receipt()
        bad = [self.text + ' ', ' ' + self.text, self.wrapped(self.text + '\n'),
               'Example: ' + self.wrapped(), self.wrapped() + '\nextra',
               self.wrapped().replace('</pasted_content id="fixture_1">', '</pasted_content id="different">'),
               self.wrapped(self.wrapped()), self.wrapped() + self.wrapped(),
               self.wrapped().replace('>\n', '>\r\n', 1),
               self.wrapped().replace('\n</pasted_content', '\r\n</pasted_content'),
               self.wrapped(self.text.replace('\n', '\r\n')),
               self.wrapped(self.text + '\t'), self.wrapped('\n' + self.text),
               self.wrapped().replace('id="fixture_1"', 'id=""'),
               self.wrapped().replace('id="fixture_1"', 'id="' + 'x' * 65 + '"'),
               self.wrapped().replace('</pasted_content id="fixture_1">', ''),
               [{'type': 'text', 'text': self.text}, {'type': 'image', 'source': {}}]]
        for text in bad:
            with self.subTest(text=str(text)[:90]):
                self.rows[0]['message']['content'] = text
                self.write()
                self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_meta_sidechain_summary_wrong_session_and_duplicate_uuid_fail_closed(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result')
        self.receipt()
        for field, value in (('isMeta', True), ('isSidechain', True), ('isCompactSummary', True),
                             ('sessionId', str(uuid.uuid4())), ('sessionId', None)):
            with self.subTest(field=field, value=value):
                before = dict(self.rows[0])
                self.rows[0][field] = value
                self.write()
                self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))
                self.rows[0] = before
        self.rows.insert(1, dict(self.rows[0], isSidechain=True))
        self.write()
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_saved_turn_must_begin_after_exact_baseline_offset(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        first_size = self.path.stat().st_size
        self.add('assistant', 'Saved result')
        self.receipt(offset=first_size)
        self.assertEqual(len(self.candidates()), 1)
        self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_origin_survives_tools_and_skill_meta_but_real_user_and_commands_reset(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Progress')
        self.add('user', [{'type': 'tool_result', 'content': 'Synthetic tool data'}])
        self.add('user', 'Synthetic skill expansion', isMeta=True)
        self.add('assistant', 'Actual saved result')
        self.receipt()
        self.assertEqual([m['harken_pr_origin'] for m in self.recent()['messages']], [self.origin()] * 3)
        for boundary in ('Another real question', '<command-name>/cost</command-name><command-message>cost</command-message><command-args></command-args>', '<local-command-caveat>Hidden real input</local-command-caveat>'):
            with self.subTest(boundary=boundary):
                self.add('user', boundary)
                last = self.add('assistant', 'Unrelated answer', harken_pr_origin=self.origin())
                self.assertNotIn('harken_pr_origin', next(m for m in self.recent()['messages'] if m['id'] == last['uuid']))

    def task_sequence(self):
        self.text = self.prompt('rereview')
        prompt = str(uuid.uuid4())
        self.add('user', self.wrapped(), uid=self.prompt_id, promptId=prompt)
        self.compact()
        task = 'a' + '1' * 16
        output = '/fixture/tasks/' + task + '.output'
        call = self.add('assistant', message=dict(role='assistant', content=[
            dict(type='tool_use', id='call-1', name='Agent', input={})]))
        launch = self.add('user', promptId=prompt, sourceToolAssistantUUID=call['uuid'],
                          message=dict(role='user', content=[dict(type='tool_result', tool_use_id='call-1')]),
                          toolUseResult=dict(isAsync=True, status='async_launched', agentId=task, outputFile=output))
        self.add('assistant', 'First completed assessment')
        self.add('system', subtype='turn_duration')
        notification = str(uuid.uuid4())
        event = self.add('user', promptId=notification, turnPromptId=notification,
                         origin=dict(kind='task-notification', producer='session-task', runId='test-run'),
                         promptSource='system', turnOrigin='task_notification', rowSource='recorded',
                         queueSkipAttachments=True, message=dict(role='user', content=(
                             f'<task-notification>\n<task-id>{task}</task-id>\n<output-file>{output}</output-file>\n'
                             '<status>completed</status>\n<summary>Done</summary>\n<result>OK</result>\n</task-notification>')))
        self.add('assistant', 'Second completed assessment')
        self.receipt(action='rereview')
        return call, launch, event

    def test_same_turn_task_completion_preserves_both_results_without_rewriting(self):
        _, _, event = self.task_sequence()
        raw = self.path.read_bytes()
        for _ in range(2):
            messages = self.recent()['messages']
            self.assertEqual([m['harken_pr_origin'] for m in messages], [self.origin('rereview')] * 3)
            self.assertNotIn('task-notification', json.dumps(messages))
            self.assertEqual(self.path.read_bytes(), raw)
        self.add('user', message=event['message'], **{k: event[k] for k in (
            'promptId', 'turnPromptId', 'origin', 'promptSource', 'turnOrigin', 'rowSource', 'queueSkipAttachments')})
        self.add('assistant', 'Replayed notification')
        last = self.recent()['messages'][-1]
        self.assertNotIn('harken_pr_origin', last)
        self.assertIs(last['harken_pr_interrupted'], True)

    def test_native_tool_id_binds_completion_to_the_exact_launch(self):
        _, launch, event = self.task_sequence()
        tool_id = launch['message']['content'][0]['tool_use_id']
        field = f'<tool-use-id>{tool_id}</tool-use-id>\n'
        original = event['message']['content']
        matched = original.replace('<output-file>', field + '<output-file>')
        for text in (matched.replace(tool_id, 'call-2'), matched.replace(tool_id, ''),
                     matched.replace(tool_id, tool_id + ' '), matched.replace(field, field * 2),
                     original.replace('<summary>', field + '<summary>'),
                     matched.replace('/fixture/', '/other/'), matched.replace('completed', 'failed')):
            with self.subTest(text=text):
                event['message']['content'] = text
                self.write()
                before, after = self.recent()['messages'][-2:]
                self.assertEqual(before['harken_pr_origin'], self.origin('rereview'))
                self.assertNotIn('harken_pr_origin', after)
                self.assertIs(after['harken_pr_interrupted'], True)
        event['message']['content'] = matched
        self.write()
        raw = self.path.read_bytes()
        for _ in range(2):
            messages = self.recent()['messages']
            self.assertEqual(messages[-1].get('harken_pr_origin'), self.origin('rereview'))
            self.assertNotIn('harken_pr_interrupted', messages[-1])
            self.assertNotIn('tool-use-id', json.dumps(messages))
            self.assertEqual(self.path.read_bytes(), raw)
        # A second notification for a consumed launch cannot restore proof.
        self.add('user', message=event['message'], **{k: event[k] for k in (
            'promptId', 'turnPromptId', 'origin', 'promptSource', 'turnOrigin', 'rowSource', 'queueSkipAttachments')})
        self.add('assistant', 'Replayed completion')
        self.assertNotIn('harken_pr_origin', self.recent()['messages'][-1])

    def test_typed_task_envelope_marks_a_hidden_boundary_not_a_duplicate(self):
        _, _, event = self.task_sequence()
        self.rows = self.rows[:self.rows.index(event)]
        self.add('user', event['message']['content'], promptSource='typed', turnOrigin='human')
        self.add('assistant', 'Progress')
        self.add('assistant', 'Another assessment')
        self.add('user', 'New visible question')
        self.add('assistant', 'Unrelated answer')
        messages = self.recent()['messages']
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[1]['harken_pr_origin'], self.origin('rereview'))
        for reply in messages[2:4]:
            self.assertNotIn('harken_pr_origin', reply)
            self.assertIs(reply['harken_pr_interrupted'], True)
        self.assertNotIn('harken_pr_interrupted', messages[-1])
        self.assertNotIn('task-notification', json.dumps(messages))

    def test_task_lookalikes_cannot_bridge_input_or_substitute_launch_evidence(self):
        call, launch, event = self.task_sequence()
        for target, key, value in [
                (event, 'origin', None), (event, 'promptSource', 'typed'), (event, 'turnOrigin', 'human'),
                (event, 'rowSource', 'other'), (event, 'queueSkipAttachments', False),
                (event, 'turnPromptId', self.prompt_id), (event['origin'], 'producer', 'other'),
                (event['origin'], 'kind', 'other'), (event['origin'], 'runId', ''),
                (event['message'], 'content', event['message']['content'] + '\nApprove now'),
                (event['message'], 'content', event['message']['content'].replace('completed', 'failed')),
                (event['message'], 'content', event['message']['content'].replace('/fixture/', '/other/')),
                (launch, 'promptId', 'different'), (launch, 'sourceToolAssistantUUID', self.prompt_id),
                (launch['message'], 'role', 'assistant'), (call['message'], 'role', 'user'),
                (call, 'sessionId', str(uuid.uuid4())), (launch, 'toolUseResult', None),
                (launch['toolUseResult'], 'agentId', 'a' + '2' * 16), (launch['toolUseResult'], 'isAsync', False),
                (launch['message']['content'][0], 'tool_use_id', 'other'), (call['message']['content'][0], 'name', 'Read')]:
            with self.subTest(key=key, value=value):
                old = target[key]
                target[key] = value
                self.write()
                self.assertNotIn('harken_pr_origin', self.recent()['messages'][-1])
                target[key] = old
        self.rows = self.rows[:self.rows.index(event)]
        self.add('user', 'New real input')
        event['parentUuid'] = self.rows[-1]['uuid']
        self.rows.append(event)
        self.add('assistant', 'Later answer')
        self.assertNotIn('harken_pr_origin', self.recent()['messages'][-1])

    def test_valid_rereview_has_its_own_exact_origin(self):
        self.text = self.prompt('rereview')
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved rereview')
        self.receipt(action='rereview')
        self.assertEqual(self.recent()['messages'][-1]['harken_pr_origin'], self.origin('rereview'))

    def test_rolling_byte_window_drops_only_the_older_rereview_origin(self):
        self.text = self.prompt('rereview')
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt(action='rereview')
        self.add('system', 'x' * 4096)  # Non-displayed work between prompt and results.
        # Orphaned answers are retained only when still inside the age limit.
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        self.add('assistant', 'First assessment', timestamp=now)
        self.add('assistant', 'Repeated assessment', timestamp=now)
        window = self.path.stat().st_size + 100
        before = self.recent(max_bytes=window)['messages']
        self.assertEqual([m['harken_pr_origin'] for m in before], [self.origin('rereview')] * 3)
        offset = self.path.stat().st_size
        self.request_id, self.prompt_id = str(uuid.uuid4()), str(uuid.uuid4())
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt(action='rereview', offset=offset)
        self.add('assistant', 'Latest assessment')
        after = self.recent(max_bytes=window)
        self.assertTrue(after['bounded'])
        self.assertEqual([m['id'] for m in after['messages'][:2]], [m['id'] for m in before[1:]])
        self.assertEqual([m.get('harken_pr_origin') for m in after['messages']],
                         [None, None, self.origin('rereview'), self.origin('rereview')])

    def test_compaction_restores_only_verified_exchange_and_keeps_raw_transcript(self):
        self.add('user', 'Older unrelated prompt')
        self.add('assistant', 'Older answer')
        self.add('user', self.wrapped(), uid=self.prompt_id)
        old = self.add('assistant', 'Saved partial assessment')
        self.receipt()
        self.compact()
        self.add('user', 'Skill expansion', isMeta=True)
        last = self.add('assistant', 'Actual final assessment without footer')
        raw = self.path.read_bytes()
        ordinary = server.recent(self.path)
        result = self.recent()
        self.assertEqual([m['id'] for m in result['messages']], [self.rows[0]['uuid'], self.rows[1]['uuid'], self.prompt_id, old['uuid'], last['uuid']])
        self.assertTrue(all('harken_pr_origin' not in m for m in result['messages'][:2]))
        self.assertTrue(all(m['harken_pr_origin'] == self.origin() for m in result['messages'][2:]))
        self.assertEqual(result['activity'], ordinary['activity'])
        self.assertEqual(result['model'], ordinary['model'])
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.recent(), result, 'Warm and fresh reads have the same derived proof')
        self.assertNotIn('harken-pr-review', json.dumps(result))

    def test_two_compactions_are_transactional_and_keep_intervening_real_boundaries(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Partial assessment')
        self.receipt()
        self.compact()
        self.add('assistant', 'Continued assessment')
        question = self.add('user', 'Different task after review')
        unrelated = self.add('assistant', 'Unrelated answer')
        self.compact()
        final = self.add('assistant', 'Not a review result')
        messages = self.recent()['messages']
        self.assertEqual(messages[0]['id'], self.prompt_id)
        self.assertEqual(messages[2]['harken_pr_origin'], self.origin())
        for row in (question, unrelated, final):
            self.assertNotIn('harken_pr_origin', next(m for m in messages if m['id'] == row['uuid']))

    def test_missing_middle_cycle_and_invalid_compaction_edges_restore_nothing(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Partial assessment')
        self.receipt()
        first = self.compact()
        self.add('assistant', 'Continued assessment')
        self.compact()
        final = self.add('assistant', 'Saved final')
        for changes in (dict(logicalParentUuid=str(uuid.uuid4())), dict(logicalParentUuid=final['uuid']),
                        dict(type='user'), dict(subtype='other'), dict(parentUuid='missing'),
                        dict(sessionId=str(uuid.uuid4())), dict(isMeta=True), dict(isCompactSummary=True)):
            with self.subTest(changes=changes):
                saved = dict(first)
                first.update(changes)
                self.write()
                messages = self.recent()['messages']
                self.assertEqual([m['id'] for m in messages], [final['uuid']])
                self.assertNotIn('harken_pr_origin', messages[0])
                first.clear()
                first.update(saved)

    def test_hop_cap_and_byte_bound_win_over_receipt(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Partial assessment')
        self.receipt()
        for _ in range(9):
            self.compact()
            self.add('assistant', 'Continued assessment')
        self.assertEqual(len(self.recent()['messages']), 1)
        self.rows = self.rows[:2]
        self.write()
        self.add('assistant', 'x' * 2200000)
        self.compact()
        final = self.add('assistant', 'Only bounded result')
        self.assertEqual([m['id'] for m in self.recent()['messages']], [final['uuid']])
        self.assertNotIn('harken_pr_origin', self.recent()['messages'][0])

    def test_arbitrary_logical_parent_user_and_summary_edges_are_ignored(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt()
        for role, fields in (('user', {}), ('system', {'subtype': 'other'}),
                             ('user', {'isCompactSummary': True}), ('system', {'isMeta': True, 'subtype': 'compact_boundary'})):
            self.rows = self.rows[:1]
            self.add(role, 'Not a valid compaction edge', parentUuid=None, logicalParentUuid=self.prompt_id, **fields)
            self.add('assistant', 'Saved answer')
            self.assertTrue(all('harken_pr_origin' not in m for m in self.recent()['messages']))

    def test_replaced_or_missing_source_and_unavailable_database_have_no_proof(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved answer')
        self.receipt()
        replacement = self.root / 'replacement'
        replacement.write_bytes(self.path.read_bytes())
        replacement.replace(self.path)
        self.assertEqual(self.candidates(), [])
        self.path.unlink()
        self.assertEqual(self.candidates(), [])
        self.journal.path.unlink()
        self.assertEqual(self.candidates(), [])
        self.assertFalse(self.journal.path.exists(), 'Read-only mode cannot recreate the journal')

    def handler(self):
        captured = {}
        class FakeServer:
            server_port = 4317
            def __init__(self, address, handler):
                captured['handler'] = handler
            def serve_forever(self):
                pass
            def server_close(self):
                pass
        no_workers = type('NoWorkers', (), {'close': lambda self: None,
                                             'has_cached_work': lambda self, key: False})()
        with patch.object(server, 'PrivateHTTPServer', FakeServer), \
             patch.object(server, 'BackgroundShellIndex', return_value=no_workers), \
             patch.object(server, 'LoopStatusIndex', return_value=no_workers), \
             patch.object(server, 'SubmissionJournal', return_value=self.journal), \
             patch.object(server, 'claude_integration_installed', return_value=True), \
             patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43), \
             patch('sys.stdout', io.StringIO()):
            server.serve(4317, set(), discover_all=True, state_dir=self.root / 'state')
        return captured['handler']

    def request(self, handler, revision=None):
        request = object.__new__(handler)
        request.path = '/api/messages?thread=' + self.agent['id'] + ('&revision=' + revision if revision else '')
        request.headers = Message()
        request.headers['Host'] = 'localhost:4317'
        request.headers['Authorization'] = 'Bearer ' + 'f' * 43
        output = []
        request.reply = lambda status, data, *args: output.append((status, data))
        with patch.object(server, 'discover', return_value=[self.agent]), \
             patch.object(Path, 'glob', return_value=iter([self.path])):
            request.do_GET()
        self.assertEqual(output[0][0], 200)
        return output[0][1]

    def test_api_revision_changes_when_receipt_arrives_without_transcript_write(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result with no footer')
        self.receipt(state='accepted')
        handler = self.handler()
        first = self.request(handler)
        self.assertTrue(all('harken_pr_origin' not in m for m in first['messages']))
        self.assertTrue(self.request(handler, first['revision'])['unchanged'])
        with sqlite3.connect(self.journal.path) as db:
            db.execute("UPDATE requests SET state='observed'")
        changed = self.request(handler, first['revision'])
        self.assertNotIn('unchanged', changed)
        self.assertNotEqual(changed['revision'], first['revision'])
        self.assertEqual(changed['messages'][1]['harken_pr_origin'], self.origin())
        self.assertEqual(first['response_token'], changed['response_token'])
        self.assertTrue(self.request(handler, changed['revision'])['unchanged'])
        encoded = json.dumps(changed)
        for private in (str(self.root), 'Synthetic accepted receipt', 'session_key', 'observed_uuid'):
            self.assertNotIn(private, encoded)

    def test_all_overlapping_receipt_origins_survive_compaction(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        first = self.origin()
        self.add('assistant', 'First review still pending')
        self.receipt()
        self.prompt_id, self.request_id = str(uuid.uuid4()), str(uuid.uuid4())
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Second review only partly complete')
        self.receipt()
        self.compact()
        self.add('assistant', 'Delayed result: do not infer semantic review completion')
        messages = self.recent()['messages']
        self.assertEqual(messages[0]['harken_pr_origin'], first)
        self.assertEqual(messages[2]['harken_pr_origin'], self.origin())
        self.assertEqual(len([m for m in messages if m['role'] == 'user']), 2)

    def test_unreceipted_older_review_boundary_is_not_cropped_before_verified_origin(self):
        older = self.add('user', self.wrapped())
        self.add('assistant', 'Unproven earlier review still pending')
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Verified review still pending')
        self.receipt()
        self.compact()
        self.add('assistant', 'Delayed result must not hide the older user boundary')
        messages = self.recent()['messages']
        self.assertEqual(messages[0]['id'], older['uuid'])
        self.assertNotIn('harken_pr_origin', messages[0])
        self.assertNotIn('harken_pr_origin', messages[1])
        self.assertEqual(messages[2]['harken_pr_origin'], self.origin())

    def test_ordinary_receipts_do_not_consume_review_budget_or_hide_duplicate_owners(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Verified assessment')
        first = self.receipt()
        with sqlite3.connect(self.journal.path) as db:
            for _ in range(128):
                extra = dict(first, request_id=str(uuid.uuid4()), observed_uuid=str(uuid.uuid4()))
                extra['payload'] = json.dumps(dict(request_id=extra['request_id'],
                                                   thread=self.agent['id'], text='Ordinary follow-up'))
                db.execute('INSERT INTO requests (' + ','.join(extra) + ') VALUES ('
                           + ','.join('?' for _ in extra) + ')', tuple(extra.values()))
        self.assertEqual([m.get('harken_pr_origin') for m in self.recent()['messages']], [self.origin()] * 2)
        with sqlite3.connect(self.journal.path) as db:
            db.execute('UPDATE requests SET observed_uuid=? WHERE request_id=?',
                       (self.prompt_id, extra['request_id']))
        self.assertEqual(self.candidates(), [])

    def test_candidate_count_and_total_text_caps_fail_closed_instead_of_partial_proof(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        first = self.receipt()
        with sqlite3.connect(self.journal.path) as db:
            for _ in range(128):
                extra = dict(first, request_id=str(uuid.uuid4()), observed_uuid=str(uuid.uuid4()))
                payload = json.loads(extra['payload'])
                payload['request_id'] = extra['request_id']
                extra['payload'] = json.dumps(payload)
                db.execute('INSERT INTO requests (' + ','.join(extra) + ') VALUES (' + ','.join('?' for _ in extra) + ')', tuple(extra.values()))
        self.assertEqual(self.candidates(), [])
        with sqlite3.connect(self.journal.path) as db:
            db.execute('DELETE FROM requests')
        for _ in range(9):
            self.request_id = str(uuid.uuid4())
            self.receipt(observed_uuid=str(uuid.uuid4()), payload=json.dumps(dict(
                request_id=self.request_id, thread=self.agent['id'], text=self.text + 'x' * 31000,
                pr_action=dict(generation='c' * 32, version=1, snapshot_id='d' * 64, action='review', number=42))))
        self.assertEqual(self.candidates(), [])

    def test_api_restores_compaction_only_after_observation_and_removes_proof_on_revocation(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Partial assessment')
        self.receipt(state='accepted')
        self.compact()
        self.add('assistant', 'Final saved assessment, no fabricated footer')
        handler = self.handler()
        first = self.request(handler)
        self.assertEqual(len(first['messages']), 1)
        with sqlite3.connect(self.journal.path) as db:
            db.execute("UPDATE requests SET state='observed'")
        restored = self.request(handler, first['revision'])
        self.assertEqual(len(restored['messages']), 3)
        self.assertEqual(restored['messages'][0]['text'], self.wrapped())
        self.assertEqual(restored['messages'][-1]['harken_pr_origin'], self.origin())
        self.assertNotIn('harken-pr-review', restored['messages'][-1]['text'])
        with sqlite3.connect(self.journal.path) as db:
            db.execute("UPDATE requests SET state='discarded'")
        revoked = self.request(handler, restored['revision'])
        self.assertNotEqual(revoked['revision'], restored['revision'])
        self.assertEqual(len(revoked['messages']), 1)
        self.assertNotIn('harken_pr_origin', revoked['messages'][0])

    def test_duplicate_compaction_uuid_and_dangling_cycles_restore_nothing(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved partial assessment')
        self.receipt()
        boundary = self.compact()
        final = self.add('assistant', 'Saved final assessment')
        self.rows.insert(-1, dict(boundary, isSidechain=True))
        self.write()
        self.assertNotIn(self.prompt_id, [m['id'] for m in self.recent()['messages']])
        self.rows.pop(-2)
        self.rows[0]['parentUuid'] = self.rows[1]['uuid']
        self.write()
        self.assertEqual([m['id'] for m in self.recent()['messages']], [final['uuid']])

    def test_bounded_tail_restores_in_window_origin_without_scanning_missing_old_parent(self):
        self.add('user', 'Older prefix ' + 'x' * 5000)
        self.add('assistant', 'Older answer')
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Partial saved assessment')
        self.receipt()
        self.compact()
        self.add('assistant', 'Final saved assessment')
        max_bytes = self.path.stat().st_size - 1000
        result = self.recent(max_bytes=max_bytes)
        self.assertTrue(result['bounded'])
        self.assertIn(self.prompt_id, [m['id'] for m in result['messages']])
        self.assertEqual(result['messages'][-1]['harken_pr_origin'], self.origin())
        self.assertNotIn(self.rows[0]['uuid'], [m['id'] for m in result['messages']])

    def test_no_compaction_truncated_active_chain_preserves_verified_origin(self):
        self.add('user', 'Older prefix ' + 'x' * 5000)
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result')
        self.receipt()
        result = self.recent(max_bytes=self.path.stat().st_size - 1000)
        self.assertTrue(result['bounded'])
        self.assertEqual([m['harken_pr_origin'] for m in result['messages']], [self.origin()] * 2)

    def test_receipt_queries_use_binding_and_uuid_indexes_with_fail_closed_deadline(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.receipt()
        with sqlite3.connect(self.journal.path) as db:
            binding = db.execute("EXPLAIN QUERY PLAN SELECT request_id FROM requests WHERE thread=? AND session_key=? AND provider='claude' AND state='observed' ORDER BY rowid DESC LIMIT 129",
                                 (self.agent['id'], self.agent['session'])).fetchall()
            actions = db.execute('''EXPLAIN QUERY PLAN SELECT request_id FROM requests
                WHERE thread=? AND session_key=? AND provider='claude' AND state='observed'
                AND instr(payload, '"pr_action"') > 0 ORDER BY rowid DESC''',
                (self.agent['id'], self.agent['session'])).fetchall()
            self.assertTrue(any('review_action_binding' in row[3] for row in actions), actions)
            unique = db.execute('EXPLAIN QUERY PLAN SELECT request_id FROM requests WHERE observed_uuid=? LIMIT 2',
                                (self.prompt_id,)).fetchall()
        self.assertTrue(any('review_receipt_binding' in row[3] for row in binding), binding)
        self.assertTrue(any('receipt_observed_uuid' in row[3] for row in unique), unique)
        with patch.object(server.time, 'monotonic', side_effect=[0, 1]):
            self.assertEqual(self.candidates(), [], 'Expired query budget cannot return partial proof')

    def test_pruned_overlapping_review_boundary_withholds_only_assistant_proof(self):
        for earlier, verified, same_target in (
                (self.wrapped(), False, True),
                (self.wrapped(), True, True),
                (self.wrapped(self.text.replace('/pull/42', '/pull/43')), False, False),
                ('<command-name>/pr</command-name><command-message>pr</command-message><command-args>review 42</command-args>', False, True),
                ('<command-name>/pr</command-name><command-message>pr</command-message><command-args>rereview #42</command-args>', False, True),
                (self.wrapped(self.text.replace('forge.example', 'FORGE.EXAMPLE')), False, True)):
            with self.subTest(earlier=earlier[:60], verified=verified):
                self.rows = []
                with sqlite3.connect(self.journal.path) as db:
                    db.execute('DELETE FROM requests')
                self.request_id, self.prompt_id = str(uuid.uuid4()), str(uuid.uuid4())
                self.add('user', earlier, uid=self.prompt_id)
                self.add('assistant', 'Earlier potentially unresolved review')
                if verified:
                    self.receipt()
                for _ in range(20):
                    self.add('user', 'Unrelated task')
                    self.add('assistant', 'Unrelated answer')
                self.request_id, self.prompt_id = str(uuid.uuid4()), str(uuid.uuid4())
                self.add('user', self.wrapped(), uid=self.prompt_id)
                self.add('assistant', 'Partial newer review')
                self.receipt()
                self.compact()
                self.add('assistant', 'Delayed result of uncertain semantic ownership')
                for result in (self.recent(), self.recent(limit=3)):
                    user = next(m for m in result['messages'] if m['id'] == self.prompt_id)
                    self.assertEqual(user['harken_pr_origin'], self.origin())
                    assistants = [m for m in result['messages'] if m['role'] == 'assistant' and m['text'] in
                                  ('Partial newer review', 'Delayed result of uncertain semantic ownership')]
                    self.assertEqual(len(assistants), 2)
                    for message in assistants:
                        if same_target:
                            self.assertNotIn('harken_pr_origin', message)
                        else:
                            self.assertEqual(message['harken_pr_origin'], self.origin())

    def test_file_changed_after_candidate_collection_cannot_receive_proof(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved assessment')
        self.receipt()
        candidates = self.candidates()
        replacement = self.root / 'replacement'
        replacement.write_bytes(self.path.read_bytes())
        replacement.replace(self.path)
        result = server.recent(self.path, review_origins=candidates)
        self.assertTrue(all('harken_pr_origin' not in m for m in result['messages']))

    def test_response_index_never_reads_or_collects_receipts(self):
        self.add('user', self.wrapped(), uid=self.prompt_id)
        self.add('assistant', 'Saved result')
        self.receipt()
        with patch.object(server, 'transcript', return_value=self.path), \
             patch.object(server.SubmissionJournal, 'review_origins', side_effect=AssertionError('No receipt reads in response index')):
            server.ResponseIndex().scan([self.agent])


if __name__ == '__main__':
    unittest.main()
