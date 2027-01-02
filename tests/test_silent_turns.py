"""Synthetic native transcripts and isolated HTTP transport. No live CLI."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('silent_fixture', Path(__file__).with_name('test_thread_registry.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


def uid():
    return str(uuid.uuid4())


class SilentTurns(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.agent = fixture.agent()
        self.sid = self.agent['session']
        self.thread = self.agent['id']
        self.path = root / (self.sid + '.jsonl')
        self.state = root / 'state'
        self.journal = server.SubmissionJournal(self.state)
        self.prompt = self.human(server.PROCEED_TEXT)
        self.meta = dict(type='user', uuid=uid(), sessionId=self.sid, isMeta=True, turnCompanion=True,
                         promptId=self.prompt['promptId'], ownNote=True,
                         message=dict(role='user', content='<system-reminder>\n[Your previous response had no visible output. Please continue and produce a user-visible response.]\n</system-reminder>'))
        self.stop = dict(type='system', uuid=uid(), sessionId=self.sid, subtype='stop_hook_summary',
                         preventedContinuation=False, hasOutput=False, hookErrors=[], failedHookErrorIndexes=[])
        self.end = dict(type='system', uuid=uid(), sessionId=self.sid, subtype='turn_duration', durationMs=1500)
        self.api = dict(type='api-request', sessionId=self.sid)
        self.rows = [self.prompt, dict(type='file-history-snapshot'), self.api, self.meta,
                     dict(type='api-request-blob', sessionId=self.sid), self.api, self.stop, self.end]
        self.write(self.rows)
        self.addCleanup(patch.stopall)
        patch.object(server.Path, 'glob', return_value=[self.path]).start()
        patch.object(server, 'transcript', return_value=self.path).start()
        self.rows_live = fixture.registry_module.Discovery([self.agent])
        self.clock = 0
        patch.object(server.time, 'monotonic', side_effect=lambda: self.clock).start()
        self.shells = server.BackgroundShellIndex()
        self.loops = server.LoopStatusIndex(self.state)
        patch.object(server, 'BackgroundShellIndex', return_value=self.shells).start()
        patch.object(server, 'LoopStatusIndex', return_value=self.loops).start()
        self.http = self.enterContext(fixture.running_server(self.state, self.rows_live, discover_all=True))

    def human(self, text):
        turn = uid()
        return dict(type='user', uuid=uid(), sessionId=self.sid, turnOrigin='human', promptId=turn,
                    turnPromptId=turn, message=dict(role='user', content=text))

    def write(self, rows, extra=b''):
        parent = None
        data = bytearray()
        for r in rows:
            if r.get('uuid'):
                r = dict(parentUuid=parent) | r
                parent = r['uuid']
            data.extend(json.dumps(r).encode() + b'\n')
        self.path.write_bytes(data + extra)

    def receipt(self, **changes):
        info = self.path.stat()
        rid = uid()
        payload = json.dumps(dict(text=server.PROCEED_TEXT, thread=self.thread, request_id=rid), sort_keys=True)
        row = dict(thread=self.thread, session_key=self.sid, request_id=rid, provider='claude',
                   state='observed', observed_uuid=self.prompt['uuid'], source=str(self.path),
                   dev=info.st_dev, inode=info.st_ino, offset=0, payload=payload, created_at=1,
                   forwarded_at=2, digest=hashlib.sha256(payload.encode()).hexdigest())
        row.update(changes)
        with sqlite3.connect(self.journal.path) as db:
            db.execute('INSERT INTO requests (' + ','.join(row) + ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))

    def get(self, last=None):
        query = '/api/messages?thread=' + self.thread
        if last and last.get('revision'):
            query += '&revision=' + last['revision']
        code, result = self.http(query)
        self.assertEqual(code, 200)
        return result

    def notices(self, result):
        return [m['id'] for m in result['messages'] if m.get('silent_turn')]

    def check_none(self):
        first = self.get()
        self.assertEqual(self.notices(first), [])
        self.assertNotIn('silent_peer_turn', first)
        self.clock += 10
        settled = self.get()
        self.assertEqual(self.notices(settled), [])
        self.assertNotIn('silent_peer_turn', settled)

    def test_recovery_settle_cache_and_distinct_followup(self):
        self.receipt()
        first = self.get()
        self.assertEqual(self.notices(first), [])
        self.clock += 0.1
        self.assertFalse(self.notices(self.get()))
        self.clock += 3
        result = self.get(first)
        self.assertNotIn('unchanged', result, 'Settling must bypass cached message snapshots')
        self.assertEqual(self.notices(result), [self.prompt['uuid']])
        self.assertEqual(len(result['messages']), 1)
        self.assertNotIn('final_response', result)
        self.assertNotIn('proceed_id', result)
        self.assertEqual(result['response_token'], first['response_token'])
        self.assertNotIn('system-reminder', json.dumps(result))
        self.assertTrue(self.get(result)['unchanged'])
        followup = self.human(server.PROCEED_TEXT)
        answer = dict(type='assistant', uuid=uid(), sessionId=self.sid, message=dict(content='Separate answer'))
        self.write(self.rows + [followup, answer])
        self.assertEqual(self.notices(self.get(result)), [self.prompt['uuid']])
        self.write(self.rows + [answer])  # A late answer, NOT a distinct turn.
        self.check_none()

    def test_cleared_session_keeps_status_with_proven_launch_id(self):
        launch = uid()
        clear = dict(type='user', uuid=uid(), sessionId=self.sid, message=dict(role='user', content=
                     '<command-name>/clear</command-name><command-message>clear</command-message><command-args></command-args>'))
        head = [clear, dict(type='attachment', uuid=uid(), sessionId=self.sid, session_id=launch)]
        self.receipt()
        self.write(head + [dict(r, session_id=launch) if r.get('uuid') else r for r in self.rows])
        self.check_none()  # The launch transcript is missing.
        self.path.with_name(launch + '.jsonl').write_text('')
        self.get()
        self.clock += 10
        self.assertEqual(self.notices(self.get()), [self.prompt['uuid']])

    def bookkeeping(self):
        kinds = ('last-prompt', 'custom-title', 'ai-title', 'agent-name', 'mode',
                 'permission-mode', 'atis-latch', 'pr-link', 'api-request-route')
        return [dict(type=kind, sessionId=self.sid) for kind in kinds]

    def blob(self):
        # The outgoing request can contain results from *earlier* turns.
        return dict(type='api-request-blob', sessionId=self.sid, hash='a' * 64,
                    message=dict(role='user', content=[dict(type='tool_result', tool_use_id='earlier'),
                                                       dict(type='text', text='Private context')]))

    def test_request_metadata_is_not_output(self):
        self.receipt()
        rows = [self.prompt, self.blob(), self.api, dict(type='file-history-snapshot'),
                *self.bookkeeping(), self.meta, self.blob(), self.api, self.stop, self.end]
        self.write(rows)
        first = self.get()
        self.assertFalse(self.notices(first))
        self.clock += 2
        result = self.get(first)
        self.assertNotIn('unchanged', result, 'Settling must bypass cached message snapshots')
        self.assertEqual(self.notices(result), [self.prompt['uuid']])
        self.assertNotIn('silent_after_tools', result['messages'][0])
        self.assertNotIn('Private context', json.dumps(result))
        for extra in [self.blob() | dict(sessionId=uid()), self.blob() | dict(hash='bad'),
                      self.blob() | dict(message=dict(role='assistant', content='Reply')),
                      self.api | dict(type='last-prompt', message={}), self.api | dict(type='unknown'),
                      self.api | dict(type='mode', uuid=None), self.api | dict(type='pr-link', error=True)]:
            self.write(rows[:2] + [extra] + rows[2:])
            self.check_none()

    def tool_turn(self, peer=False):
        prompt = self.prompt
        if peer:
            prompt = prompt | dict(isMeta=True, turnOrigin='peer', promptSource='system',
                queueSkipAttachments=True, queueSkipSlashCommands=True,
                origin=dict(kind='peer', verifiedLocal=True, msg_id=uid(), body='Private request'),
                message=dict(role='user', content='Private request'))
        def call(name):
            return dict(type='assistant', sessionId=self.sid, uuid=uid(), message=dict(role='assistant',
                stop_reason='tool_use', content=[dict(type='tool_use', name=name, id=uid(), input={})]))
        def result(source):
            return dict(type='user', uuid=uid(), sessionId=self.sid, promptId=prompt['promptId'],
                parentUuid=source['uuid'], sourceToolAssistantUUID=source['uuid'], toolUseResult={},
                message=dict(role='user', content=[dict(type='tool_result', tool_use_id=source['message']['content'][0]['id'])]))
        a, b = call('Read'), call('Bash')
        tool = b['message']['content'][0]['id']
        started = dict(type='call-started', name='Bash', sessionId=self.sid, toolUseId=tool, input={}, lastRowUuid=prompt['uuid'])
        hook = dict(type='attachment', uuid=uid(), sessionId=self.sid,
                    attachment=dict(type='hook_success', hookEvent='PreToolUse', exitCode=0, toolUseID=tool))
        return [prompt, self.api, started, a, b, hook, result(b), *self.bookkeeping(), result(a),
                self.api, self.meta, self.blob(), self.api, *self.bookkeeping(), self.stop, self.end]

    def test_parallel_tools_distinct_notice_on_receipted_prompt(self):
        rows = self.tool_turn()
        self.write(rows)
        self.check_none()
        self.receipt()
        first = self.get()
        self.assertFalse(self.notices(first))
        self.clock += 2
        result = self.get(first)
        self.assertNotIn('unchanged', result, 'Settling must bypass cached message snapshots')
        self.assertEqual(self.notices(result), [self.prompt['uuid']])
        self.assertIs(result['messages'][0]['silent_after_tools'], True)
        self.assertNotIn('silent_peer_turn', result)
        self.assertNotIn('proceed_id', result)
        self.write(rows + [self.human('Next question')])
        self.assertEqual(self.notices(self.get()), [self.prompt['uuid']])
        self.write(rows + [dict(type='assistant', uuid=uid(), sessionId=self.sid, message=dict(content='Late reply'))])
        self.check_none()

    def test_peer_tool_turn_is_private_current_only_and_never_a_receipt(self):
        rows = self.tool_turn(peer=True)
        self.write(rows)
        first = self.get()
        self.assertNotIn('silent_peer_turn', first)
        self.clock += 2
        result = self.get(first)
        self.assertIs(result.get('silent_peer_turn'), True)
        self.assertEqual(result['messages'], [])
        self.assertNotIn('Private', json.dumps(result))
        self.assertNotIn('final_response', result)
        self.assertNotIn('proceed_id', result)
        self.assertTrue(self.get(result)['unchanged'])
        self.write(rows + [dict(type='system', subtype='away_summary', uuid=uid(), sessionId=self.sid,
                                isMeta=False, content='Private recap')])
        self.assertTrue(self.get().get('silent_peer_turn'))
        self.agent['status'] = 'working'
        self.assertNotIn('silent_peer_turn', self.get(result))
        self.agent['status'] = 'idle'
        self.write(rows + [self.human('Another turn')])
        self.check_none()

    def test_peer_cannot_revive_an_old_action_or_consume_a_reply(self):
        answer = dict(type='assistant', uuid=uid(), sessionId=self.sid,
                      message=dict(role='assistant', stop_reason='end_turn',
                                   content=[dict(type='text', text='Ready.\n\nNext: Inspect the sample.')]))
        rows = [self.human('Earlier'), answer]
        self.write(rows)
        before = self.get()
        self.assertIn('proceed_id', before)
        self.write(rows + self.tool_turn(peer=True))
        pending = self.get(before)
        self.assertNotIn('proceed_id', pending)
        self.clock += 3
        result = self.get(pending)
        self.assertTrue(result.get('silent_peer_turn'))
        self.assertEqual(result['messages'], before['messages'])
        self.assertEqual(result['response_token'], before['response_token'])
        self.assertNotIn('proceed_id', result)
        self.assertNotIn('final_response', result)

    def test_peer_interrupt_invalidates_cached_notice(self):
        rows = self.tool_turn(peer=True)
        rows[0]['timestamp'] = '2026-01-01T00:00:00Z'
        self.write(rows)
        self.get()
        self.clock += 3
        seen = self.get()
        self.assertTrue(seen['silent_peer_turn'])
        with sqlite3.connect(self.journal.path) as db:
            db.execute('INSERT INTO interrupts VALUES (?,?,?,?,?,?)',
                       (uid(), self.thread, self.sid, 'unknown', '', 1767225601))
        fresh = self.get(seen)
        self.assertNotIn('unchanged', fresh)
        self.assertNotIn('silent_peer_turn', fresh)
        self.check_none()

    def test_changed_duration_requires_new_stable_read(self):
        self.receipt()
        self.get()
        self.clock += 3
        self.write(self.rows[:-1] + [self.end | dict(durationMs=1700)])
        self.assertFalse(self.notices(self.get()))
        self.clock += 3
        self.assertEqual(self.notices(self.get()), [self.prompt['uuid']])

    def test_unverified_or_incomplete_peer_work(self):
        rows = self.tool_turn(peer=True)
        for mutator in [lambda r: r[0]['origin'].update(verifiedLocal=False),
                        lambda r: r[0].update(turnOrigin='human'),
                        lambda r: r[3]['message']['content'][0].update(name='Agent'),
                        lambda r: r[4]['message']['content'][0]['input'].update(run_in_background=True),
                        lambda r: r[2].update(toolUseId='extra'),
                        lambda r: r[5]['attachment'].update(type='queued_command'),
                        lambda r: r[6].update(sourceToolAssistantUUID=uid()),
                        lambda r: r[6].update(toolUseResult=dict(backgroundTaskId='task')),
                        lambda r: r[6]['message']['content'][0].update(is_error=True),
                        lambda r: r.pop(6), lambda r: r.pop(-2),
                        lambda r: r[3]['message'].update(stop_reason='end_turn'),
                        lambda r: r[3].update(sessionId=uid()), lambda r: r[-2].update(hasOutput=True),
                        lambda r: r.append(dict(type='progress', sessionId=self.sid))]:
            changed = json.loads(json.dumps(rows))
            mutator(changed)
            self.write(changed)
            self.check_none()
        self.write([rows[0], self.api, self.meta, self.api, self.stop, self.end])
        self.check_none()

    def test_metadata_duration_after_clean_stop(self):
        # Native duration bookkeeping can be marked as metadata, not output.
        self.write(self.rows[:-2] + [self.stop | dict(isMeta=True), self.end | dict(isMeta=True)])
        self.receipt()
        self.assertFalse(self.notices(self.get()))
        self.clock += 3
        self.assertEqual(self.notices(self.get()), [self.prompt['uuid']])

    def test_receipt_after_poll_and_revocation(self):
        self.write([self.prompt, self.api, self.stop, self.end])
        before = self.get()
        self.assertFalse(self.notices(before))
        self.receipt()
        pending = self.get(before)
        self.assertFalse(self.notices(pending))
        self.clock += 3
        seen = self.get(pending)
        self.assertEqual(self.notices(seen), [self.prompt['uuid']])
        self.receipt(thread='b'*64)
        self.assertFalse(self.notices(self.get(seen)))

    def test_unverified_receipts_and_interrupt(self):
        for fields in [dict(state='accepted'), dict(state='unknown'), dict(provider='codex'), dict(thread='c'*64),
                       dict(session_key=uid()), dict(source='other'), dict(offset=100), dict(inode=0),
                       dict(forwarded_at=0), dict(observed_uuid=uid()), dict(digest='wrong')]:
            with self.subTest(fields=fields):
                self.receipt(**fields)
                self.check_none()
                with sqlite3.connect(self.journal.path) as db:
                    db.execute('DELETE FROM requests')
        self.receipt()
        with sqlite3.connect(self.journal.path) as db:
            db.execute('INSERT INTO interrupts VALUES (?,?,?,?,?,?)', (uid(), self.thread, self.sid, 'requested', '', 3))
        self.check_none()

    def test_incomplete_busy_input_background_and_late_races(self):
        self.receipt()
        self.get()
        self.clock += 4
        for state in ['running', 'working', 'blocked', 'unknown']:
            self.agent['status'] = state
            self.check_none()
        self.agent['status'] = 'idle'
        self.rows_live.complete = False
        self.check_none()
        self.rows_live.complete = True
        with patch.object(server.input_relay.Relay, 'waiting', return_value='pending'):
            self.check_none()
        self.agent['background_shells'] = 1
        self.check_none()
        del self.agent['background_shells']
        self.assertFalse(self.notices(self.get()))
        self.clock += 3
        self.assertTrue(self.notices(self.get()))
        with patch.object(server.input_relay.Relay, 'waiting', return_value='pending'):
            self.check_none()

    def test_cached_background_work_prevents_settling(self):
        self.receipt()
        self.get()
        self.clock += 3
        # Raw discovery does not include the sidebar's asynchronous hints.
        key = tuple(self.agent[field] for field in ('id', 'server', 'pane', 'terminal', 'session'))
        self.shells.cache[key] = (1, self.clock)
        self.assertFalse(self.notices(self.get()))
        self.clock += 2
        self.assertFalse(self.notices(self.get()))
        self.shells.cache.clear()
        self.loops.cache[key] = ({'pending': True, 'verified': False}, self.clock)
        self.check_none()
        self.loops.cache.clear()
        self.assertFalse(self.notices(self.get()))
        self.clock += 3
        self.assertEqual(self.notices(self.get()), [self.prompt['uuid']])

    def test_late_event_during_verification_vetoes_notice(self):
        self.receipt()
        self.get()
        self.clock += 3
        def discovery():
            yield self.rows_live
            self.write(self.rows, b'{')
            yield self.rows_live
        with patch.object(server, 'discover', side_effect=discovery()):
            self.assertFalse(self.notices(self.get()))

    def test_conflicting_metadata_and_false_boundaries(self):
        self.receipt()
        for index, change in [(0, dict(sourceToolUseID='tool')), (2, dict(sessionId=None)),
                              (2, dict(session_id=uid())), (2, dict(promptId=uid())),
                              (2, dict(isApiErrorMessage=True)), (4, dict(isCompactSummary=True)),
                              (6, dict(isMeta='true')), (6, dict(message=dict(content='Background output'))),
                              (7, dict(interrupted=True))]:
            with self.subTest(index=index, change=change):
                rows = self.rows.copy()
                rows[index] = rows[index] | change
                self.write(rows)
                self.check_none()
        for event in [dict(type='api-request-blob', sessionId=self.sid),
                      self.human('[Request interrupted by user]'),
                      self.human('Later') | dict(session_id=uid()),
                      self.human('Later') | dict(turnCompanion=True)]:
            with self.subTest(event=event):
                self.write(self.rows + [event])
                self.check_none()
        self.write([self.prompt, dict(type='api-request'), self.stop, self.end])
        self.check_none()

    def test_reject_incomplete_or_ambiguous_turns(self):
        self.receipt()
        for change in [dict(isCompactSummary=True), dict(isMeta=True), dict(turnOrigin='task_notification'),
                       dict(turnPromptId=uid()), dict(message=dict(role='user', content='Not the sent text'))]:
            self.write([self.prompt | change, *self.rows[1:]])
            self.check_none()
        for index, change in [(3, dict(isMeta=False)), (3, dict(turnCompanion=False)), (3, dict(promptId=uid())),
                              (3, dict(sourceToolUseID='tool')), (3, dict(message=dict(role='user', content='Other'))),
                              (6, dict(hookErrors=['failed'])), (6, dict(preventedContinuation=True)),
                              (6, dict(hasOutput=True)), (6, dict(stopReason='interrupted')), (6, dict(sessionId=uid())),
                              (7, dict(parentUuid=uid())), (7, dict(durationMs=False)), (7, dict(isSidechain=True)),
                              (7, dict(uuid=self.prompt['uuid']))]:
            with self.subTest(index=index, change=change):
                rows = self.rows.copy(); rows[index] = rows[index] | change
                self.write(rows); self.check_none()
        for event in [dict(type='assistant', message=dict(content=[dict(type='tool_use', input=dict(run_in_background=True))])),
                      dict(type='assistant', message=dict(content='Output')), dict(type='assistant', isApiErrorMessage=True),
                      dict(type='user', message=dict(content=[dict(type='tool_result')])),
                      dict(type='system', subtype='compact_boundary'), dict(type='system', subtype='api_error'),
                      dict(type='user', message=dict(content='[Request interrupted by user]')),
                      dict(type='attachment'), dict(type='progress'), self.human('Buffered')]:
            self.write(self.rows[:3] + [dict(uuid=uid(), sessionId=self.sid) | event] + self.rows[3:]); self.check_none()
        for extra in [b'{', b'bad\n', b'{"type":"call-started"}\n', b'{"type":"unknown"}\n']:
            self.write(self.rows, extra); self.check_none()
        self.write(self.rows[:-1]); self.check_none()
        self.write(self.rows[:-2] + [self.end]); self.check_none()
        self.write(self.rows + [dict(type='assistant', uuid=uid(), sessionId=self.sid, parentUuid=self.prompt['uuid'], message=dict(content='Fork'))]); self.check_none()
