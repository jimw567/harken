"""Synthetic only: never calls a live Herdr process."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest
from unittest.mock import patch
import uuid

spec = importlib.util.spec_from_file_location('harken_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class PromptSocketTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HOME=str(self.root / 'home'), XDG_CONFIG_HOME=tmp.name,
                         HERDR_SOCKET_PATH=str(self.root / 'wrong.sock'), HERDR_SESSION='wrong')
        env.start()
        self.addCleanup(env.stop)
        cli = patch.object(server.subprocess, 'run', side_effect=AssertionError('Unexpected CLI call'))
        self.cli = cli.start()
        self.addCleanup(cli.stop)
        self.path = self.root / 'herdr/sessions/fixture/herdr.sock'
        self.text = '--synthetic\n\t"quoted" \\ \u2603'

    def listen(self):
        self.path.parent.mkdir(parents=True)
        for parent in self.path.parents:
            if parent == self.root:
                break
            parent.chmod(0o775)  # Herdr directories with a group-sharing umask.
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.settimeout(3)
        listener.bind(str(self.path))
        self.path.chmod(0o600)
        listener.listen()
        return listener

    def send(self, session='fixture'):
        return server.run('--session', session, 'agent', 'prompt', 'w1:p1', self.text)

    def serve(self, listener, respond):
        with listener.accept()[0] as peer:
            peer.settimeout(3)
            with peer.makefile('rb') as stream:
                line = stream.readline(65536)
            self.assertTrue(line.endswith(b'\n'))
            request = json.loads(line)
            self.assertIsInstance(request['id'], str)
            self.assertEqual(request, {'id': request['id'], 'method': 'agent.prompt',
                                       'params': {'target': 'w1:p1', 'text': self.text}})
            reply = respond(request['id'])
            if reply:
                peer.sendall(reply[:5])
                peer.sendall(reply[5:])

    def success(self, rid):
        return json.dumps({'id': rid, 'result': {'type': 'agent_prompted',
                                                'agent': {'pane_id': 'w1:p1'}}}).encode() + b'\n'

    def test_exact_wire_for_named_and_default_no_subprocess(self):
        for session in ('fixture', 'default'):
            if session == 'default':
                del os.environ['XDG_CONFIG_HOME']
                self.path = self.root / 'home/.config/herdr/herdr.sock'
            with ThreadPoolExecutor(1) as pool:
                worker = pool.submit(self.serve, self.listen(), self.success)
                self.assertEqual(self.send(session)['type'], 'agent_prompted')
                worker.result()
        self.cli.assert_not_called()

    def test_invalid_destination_never_falls_back(self):
        for session in ('', '.', '..', '../fixture', 'a/b', 'a' * 65, 'fixture'):
            with self.assertRaises(RuntimeError):
                self.send(session)
        with self.assertRaises(RuntimeError):
            server.run('agent', 'prompt', 'w1:p1', self.text)
        listener = self.listen()
        self.path.chmod(0o666)
        with self.assertRaises(RuntimeError):
            self.send()
        self.path.chmod(0o600)
        with patch.object(os, 'geteuid', return_value=os.geteuid() + 1), self.assertRaises(RuntimeError):
            self.send()
        original = Path.lstat

        def foreign_socket(path):
            info = original(path)
            if path == self.path:
                fields = list(info)
                fields[4] = os.geteuid() + 1  # st_uid
                return os.stat_result(fields)
            return info

        with patch.object(Path, 'lstat', foreign_socket), self.assertRaises(RuntimeError):
            self.send()
        self.path.rename(self.root / 'actual.sock')
        self.path.symlink_to(self.root / 'actual.sock')
        with self.assertRaises(RuntimeError):
            self.send()
        self.path.unlink()
        self.path.touch(mode=0o600)
        with self.assertRaises(RuntimeError):
            self.send()
        listener.setblocking(False)
        with self.assertRaises(BlockingIOError):
            listener.accept()
        self.cli.assert_not_called()

    def test_wrong_peer_or_replaced_socket_receives_no_bytes(self):
        listener = self.listen()
        other = struct.pack('iII', 123, os.geteuid() + 1, os.getegid())
        for guard in (patch.object(socket.socket, 'getsockopt', return_value=other),
                      patch.object(os.path, 'samestat', return_value=False)):
            with guard, self.assertRaises(RuntimeError):
                self.send()
            with listener.accept()[0] as peer:
                self.assertEqual(peer.recv(1), b'')
        self.cli.assert_not_called()

    def test_bad_or_uncorrelated_acknowledgments(self):
        listener = self.listen()
        for reply in (lambda rid: b'', lambda rid: b'{bad}\n', lambda rid: self.success('wrong'),
                      lambda rid: self.success(rid).rstrip(), lambda rid: self.success(rid).replace(b'w1:p1', b'w1:p2'),
                      lambda rid: self.success(rid).replace(b'agent_prompted', b'agent_info'),
                      lambda rid: b'{"error":"synthetic",' + self.success(rid)[1:],
                      lambda rid: b'{"id":"wrong",' + self.success(rid)[1:]):
            with ThreadPoolExecutor(1) as pool:
                worker = pool.submit(self.serve, listener, reply)
                with self.assertRaisesRegex(RuntimeError, '^Unconfirmed Herdr prompt$'):
                    self.send()
                worker.result()
        with patch.object(server.herdr_prompt, '_MAX_REPLY', 32), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.serve, listener, self.success)
            with self.assertRaises(RuntimeError):
                self.send()
            worker.result()
        self.cli.assert_not_called()

    def test_stalled_response_times_out_without_retry(self):
        listener = self.listen()
        with patch.object(server.herdr_prompt, '_TIMEOUT', 0.2), self.assertRaises(RuntimeError):
            self.send()
        with listener.accept()[0] as peer:
            peer.settimeout(1)
            with peer.makefile('rb') as stream:
                self.assertEqual(json.loads(stream.readline())['params']['text'], self.text)
                self.assertEqual(stream.read(), b'')
        listener.setblocking(False)
        with self.assertRaises(BlockingIOError):
            listener.accept()
        self.cli.assert_not_called()

    def test_journal_unknown_before_write_and_no_replay_after_disconnect(self):
        listener = self.listen()
        journal = server.SubmissionJournal(self.root / 'state')
        agent = dict(id='a' * 64, server='fixture', pane='w1:p1', terminal='t1', session=str(uuid.uuid4()), status='idle')
        current = dict(agent='claude', pane_id='w1:p1', terminal_id='t1', agent_status='idle',
                       agent_session=dict(kind='id', value=agent['session']))
        payload = dict(request_id=str(uuid.uuid4()), thread=agent['id'], text=self.text)
        source = self.root / 'fixture.jsonl'
        source.touch()

        def disconnect(_):
            with closing(journal.connect()) as db:
                self.assertEqual(db.execute('SELECT state FROM requests').fetchone()[0], 'unknown')

        self.cli.side_effect = None
        self.cli.return_value = server.subprocess.CompletedProcess([], 0, json.dumps({'result': {'agent': current}}))
        with patch.object(server, 'transcript', return_value=source), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.serve, listener, disconnect)
            self.assertEqual(journal.send(payload, [agent])['state'], 'unknown')
            worker.result()
            restarted = server.SubmissionJournal(self.root / 'state')
            self.assertEqual(restarted.send(payload, [agent])['state'], 'unknown')
        self.cli.assert_called_once()
        self.assertEqual(self.cli.call_args.args[0], ['herdr', '--session', 'fixture', 'agent', 'get', 'w1:p1'])
        listener.setblocking(False)
        with self.assertRaises(BlockingIOError):
            listener.accept()


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'transcript.jsonl'
        self.source.write_text('')
        self.directory = self.root / 'journal'
        self.journal = server.SubmissionJournal(self.directory)
        self.agent = dict(id='a' * 64, server='fixture', pane='p1', terminal='t1', session=str(uuid.uuid4()), status='idle')
        self.current = dict(agent='claude', pane_id='p1', terminal_id='t1', agent_session=dict(kind='id', value=self.agent['session'], source='fixture'), agent_status='idle')
        self.request = dict(request_id=str(uuid.uuid4()), thread=self.agent['id'], text='Synthetic prompt only')
        self.path_patch = patch.object(server, 'transcript', return_value=self.source)
        self.path_patch.start()
        self.run_patch = patch.object(server, 'run', side_effect=self.query)
        self.run = self.run_patch.start()
        self.dispatch_fails = False
        self.dispatches = 0

    def query(self, *args):
        if 'prompt' in args:
            self.dispatches += 1
            self.assertEqual(args, ('--session', 'fixture', 'agent', 'prompt', 'p1', self.request['text']))
            if self.dispatch_fails:
                raise server.subprocess.TimeoutExpired('mock', 1)
            return {}
        return {'agent': self.current}

    def tearDown(self):
        self.run_patch.stop()
        self.path_patch.stop()
        self.tmp.cleanup()

    def send(self, request=None):
        return self.journal.send(request or self.request, [self.agent])

    def restart_offer(self, data):
        return server.follow_up_id(self.agent, data, server.RESTART_TEXT)

    def recommendation(self, text='Next: Inspect the sample.', stop='end_turn', extra=()):
        rows = [dict(uuid='question', type='user', message=dict(content='What now?')),
                dict(uuid='answer', parentUuid='question', type='assistant',
                     message=dict(stop_reason=stop, content=[dict(type='text', text=text)])), *extra]
        self.source.write_text(''.join(json.dumps(row)+'\n' for row in rows))
        return server.proceed_id(self.agent, server.recent(self.source))

    def test_raise_pr_requires_explicit_scoped_current_turn(self):
        line = 'Authorization required: Reply "raise PR" to commit, push and raise the prepared PR against the specified fork using the PR skill.'
        scope = 'PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main'
        text = scope + '\n\n' + line
        def offer(body):
            self.assertIsNone(self.recommendation(body))
            data = server.recent(self.source)
            self.journal.offer_proceed(self.agent, data)
            self.assertFalse({'proceed_id', 'restart_id'} & data.keys())
            return data.get('raise_pr_id')
        self.assertIsNone(offer(text))
        self.agent['project'] = self.current['cwd'] = '/fixture'
        for invalid in (line, scope, '> ' + text, '```\n\n' + text, text + ' and merge.',
                        text.replace('topic', '../bad'), text.replace(':main', ':main;cmd'),
                        text.replace('team/sample:main','dev/sample:topic'), scope+'\n\n'+text,
                        'Your turn: Wait.\n\n'+text, text.replace('"raise PR"', '"Proceed"')):
            self.assertIsNone(offer(invalid), invalid)
        rid = offer(text)
        self.assertIsNotNone(rid)
        self.request.update(request_id=rid, text='raise PR')
        with self.assertRaises(ValueError):
            self.send(dict(self.request, attachment_ids=['bad']))
        changed = offer(text.replace(':main', ':release'))
        self.assertNotEqual(rid, changed)
        self.assertEqual(self.send()['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)
        self.request.update(request_id=changed)
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)
        self.assertIsNone(offer(text.replace(':main', ':release')))

    def test_raise_pr_rechecks_binding_and_requested_action(self):
        self.agent['project'] = self.current['cwd'] = '/fixture'
        for condition in ('input', 'moved', 'busy', 'swapped', 'new turn'):
            text = ('PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main\n\n'
                    + server.RAISE_PR_LINE)
            self.recommendation(condition + '\n\n' + text)
            data = server.recent(self.source)
            self.journal.offer_proceed(self.agent, data)
            rid = data['raise_pr_id']
            self.current.update(agent_status='working' if condition == 'busy' else 'idle',
                                cwd='/other' if condition == 'moved' else self.agent['project'])
            if condition == 'new turn':
                with self.source.open('a') as stream:
                    stream.write(json.dumps(dict(uuid='newer', parentUuid='answer', type='user', message=dict(role='user', content='New input')))+'\n')
            payload = dict(self.request, request_id=rid, text=server.PROCEED_TEXT if condition == 'swapped' else 'raise PR')
            result = self.journal.send(payload, [self.agent], input_waiting=lambda _: condition == 'input')
            self.assertEqual(result['state'], 'rejected', condition)
        self.assertEqual(self.dispatches, 0)

    def test_restart_offer_is_exact_scoped_and_not_proceed(self):
        line = 'Authorization required: Reply rhs to restart the Harken backend with its existing settings.'
        def offer(text):
            self.assertIsNone(self.recommendation(text))
            data = server.recent(self.source)
            self.journal.offer_proceed(self.agent, data)
            self.assertNotIn('proceed_id', data)
            return data.get('restart_id')
        self.assertIsNone(offer(line))
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        for text in ('> '+line, 'Example:\n'+line, line+' Then publish.', 'Your turn: Test.\n\n'+line,
                     'Status: Done\n\n'+line, line.replace('rhs','restart'), line+'\n\nMore'):
            self.assertIsNone(offer(text), text)
        rid = offer('Ready.\n\n'+line)
        self.assertIsNotNone(rid)
        self.assertEqual(uuid.UUID(rid).version, 8)
        with self.assertRaises(ValueError):
            self.send(dict(self.request, text=server.RESTART_TEXT))
        self.request.update(request_id=rid, text=server.RESTART_TEXT)
        with self.assertRaises(ValueError):
            self.send(dict(self.request, attachment_ids=['unexpected']))
        with self.assertRaises(ValueError):
            self.send(dict(self.request, text='Restart something else.'))
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        self.assertIsNone(offer('Ready.\n\n'+line))

    def test_restart_rechecks_readiness_and_never_retries_unknown(self):
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        for condition in ('busy', 'input', 'moved', 'timeout'):
            self.recommendation(condition + '\n\n' + server.RESTART_LINE)
            data = server.recent(self.source)
            self.journal.offer_proceed(self.agent, data)
            self.request.update(request_id=data['restart_id'], text=server.RESTART_TEXT)
            self.current.update(agent_status='working' if condition == 'busy' else 'idle',
                                cwd='/other' if condition == 'moved' else self.agent['project'])
            self.dispatch_fails = condition == 'timeout'
            result = self.journal.send(self.request, [self.agent], input_waiting=lambda _: condition == 'input')
            self.assertEqual(result['state'], 'unknown' if self.dispatch_fails else 'rejected')
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)

    def test_restart_requires_matching_action_and_current_offer(self):
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        rid = self.recommendation()
        self.assertEqual(self.send(dict(self.request, request_id=rid, text=server.RESTART_TEXT))['state'], 'rejected')
        self.recommendation(server.RESTART_LINE)
        data = server.recent(self.source)
        self.journal.offer_proceed(self.agent, data)
        self.assertEqual(self.send(dict(self.request, request_id=data['restart_id'], text=server.PROCEED_TEXT))['state'], 'rejected')
        self.recommendation('Updated.\n\n'+server.RESTART_LINE)
        data = server.recent(self.source)
        self.journal.offer_proceed(self.agent, data)
        self.recommendation('No longer needed.')
        self.assertEqual(self.send(dict(self.request, request_id=data['restart_id'], text=server.RESTART_TEXT))['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_proceed_rejects_user_steps_and_authorization_requests(self):
        for label in ('Your turn:', 'Authorization required:'):
            for prefix in (label, f'**{label}**'):
                notice = f'{prefix} Confirm in the terminal.'
                for text in (notice, 'Next: Test.\n\n' + notice, notice + '\n\nNext: Test.'):
                    with self.subTest(text=text):
                        self.assertIsNone(self.recommendation(text))
        self.assertEqual(self.dispatches, 0)

    def test_proceed_requires_exact_final_active_answer_and_idle_session(self):
        for stop in (None, 'tool_use', 'max_tokens'):
            self.assertIsNone(self.recommendation(stop=stop))
        for row in [dict(uuid='later', parentUuid='answer', type='user', isMeta=True),
                    dict(uuid='answer', parentUuid='answer', type='assistant'),
                    dict(uuid='later', parentUuid='answer', type='system', subtype='stop_hook_summary', preventedContinuation=True)]:
            self.assertIsNone(self.recommendation(extra=[row]))
        for text in ['Example: Next: Test', 'Next: ', 'Next: Test\n\nMore', 'Next: A\n\nNext: B',
                     '```harken-pr-review\n{}\n```\n\nNext: Test', 'Status: Review\n\nNext: Test']:
            self.assertIsNone(self.recommendation(text), text)
        rid = self.recommendation()
        self.assertEqual(uuid.UUID(rid).version, 8)
        self.request.update(request_id=rid, text='Proceed with the suggested next step in your preceding response.')
        with self.assertRaises(ValueError):
            self.send(dict(self.request, text='Other'))
        newer = self.recommendation('Next: Changed.')
        self.assertNotEqual(rid, newer)
        self.assertEqual(self.send()['state'], 'rejected')
        self.current['agent_status'] = 'working'
        self.assertEqual(self.send(dict(self.request, request_id=newer))['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_proceed_linked_away_summary_preserves_only_current_answer(self):
        rid = self.recommendation()
        duration = dict(uuid='duration', parentUuid='answer', type='system', subtype='turn_duration')
        away = dict(uuid='away', parentUuid='duration', type='system', subtype='away_summary',
                    sessionId=self.source.stem, isMeta=False, content='Background recap')
        self.assertEqual(self.recommendation(extra=[duration, away]), rid)
        for change in (dict(parentUuid='answer'), dict(sessionId='other'), dict(isMeta=True),
                       dict(subtype='other'), dict(content=None), dict(message={'content':'Injected'}),
                       dict(uuid='duration'), dict(preventedContinuation=True)):
            with self.subTest(change=change):
                self.assertIsNone(self.recommendation(extra=[duration, dict(away, **change)]))
        hidden = dict(uuid='hidden', parentUuid='duration', type='user', isMeta=True)
        for parent in ('duration', 'hidden'):
            self.assertIsNone(self.recommendation(extra=[duration, hidden, dict(away, parentUuid=parent)]))
        self.request.update(request_id=rid, text=server.PROCEED_TEXT)
        self.assertEqual(self.send()['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def background_turn(self, ending, compact=True):
        human = dict(promptId='turn', turnPromptId='turn', turnOrigin='human')
        rows = [dict(uuid='question', type='user', origin={'kind':'human'},
                     message=dict(role='user', content='Check this change.'), **human)]
        if compact:
            rows.extend([
                dict(uuid='boundary', type='system', subtype='compact_boundary', parentUuid=None,
                     compactMetadata={'trigger':'auto','preservedSegment':{'anchorUuid':'summary'}}),
                dict(uuid='summary', type='user', parentUuid='boundary', isCompactSummary=True,
                     summarizedTurnPromptUuids=['question'], message=dict(content='Private recap'), **human)])
        # The display tail starts *after* the summary. Parallel calls are linked,
        # but only the second result is on the final answer's parent chain.
        rows.extend([
            dict(uuid='padding', type='attachment', parentUuid=rows[-1]['uuid']),
            dict(uuid='launch', type='assistant', parentUuid='padding',
                 message=dict(role='assistant', stop_reason='tool_use', content=[dict(
                     type='tool_use', name='Bash', id='job', input={'run_in_background':True})])),
            dict(uuid='parallel', type='assistant', parentUuid='launch',
                 message=dict(role='assistant', stop_reason='tool_use', content=[dict(type='tool_use', name='Read', id='read')])),
            dict(uuid='result', type='user', parentUuid='launch', promptId='turn', sourceToolAssistantUUID='launch',
                 toolUseResult=dict(backgroundTaskId='b12345678', backgroundOutputPath='/fixture/job.output', interrupted=False),
                 message=dict(role='user', content=[dict(type='tool_result', tool_use_id='job', is_error=False)])),
            dict(uuid='other', type='user', parentUuid='parallel', promptId='turn', sourceToolAssistantUUID='parallel',
                 message=dict(role='user', content=[dict(type='tool_result', tool_use_id='read')])),
            dict(uuid='note', type='user', parentUuid='other', promptId='turn', isMeta=True, turnCompanion=True,
                 ownNote=True, message=dict(role='user', content='Private note')),
            dict(uuid='waiting', type='assistant', parentUuid='note', message=dict(role='assistant', stop_reason='end_turn',
                 content=[dict(type='text', text='Tests are running.')])),
            dict(uuid='stop', type='system', subtype='stop_hook_summary', preventedContinuation=False, parentUuid='waiting'),
            dict(uuid='duration', type='system', subtype='turn_duration', parentUuid='stop'),
            dict(uuid='notice', type='user', parentUuid='duration', promptSource='system', rowSource='recorded',
                 turnOrigin='task_notification', queueSkipAttachments=True, promptId='completion', turnPromptId='completion',
                 origin=dict(kind='task-notification', producer='session-task', runId='run'),
                 message=dict(role='user', content='<task-notification>\n<task-id>b12345678</task-id>\n'
                              '<tool-use-id>job</tool-use-id>\n<output-file>/fixture/job.output</output-file>\n'
                              '<status>completed</status>\n<summary>Finished.</summary>\n</task-notification>')),
            dict(uuid='answer', type='assistant', parentUuid='notice', message=dict(role='assistant', stop_reason='end_turn',
                 content=[dict(type='text', text=ending)])),
            dict(uuid='end', type='system', subtype='turn_duration', parentUuid='answer')])
        return rows

    def background_snapshot(self, rows, **kwargs):
        self.source.write_text(''.join(json.dumps({'sessionId':self.source.stem, **r})+'\n' for r in rows))
        data = server.recent(self.source, **kwargs)
        self.journal.offer_proceed(self.agent, data)
        for private in ('Private', 'job.output', 'task-notification'):
            self.assertNotIn(private, json.dumps(data))
        return data

    def test_background_completion_rechecks_before_dispatch(self):
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        rows = self.background_turn(server.RESTART_LINE)
        rows.insert(1, dict(uuid='large', type='attachment', parentUuid='question', content='x'*(2*1024*1024)))
        data = self.background_snapshot(rows)
        self.request.update(request_id=data['restart_id'], text=server.RESTART_TEXT)
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        self.assertNotIn('restart_id', self.background_snapshot(rows))

    def silent_background_turn(self, ending=server.RESTART_LINE, compact=False):
        """First turn ends without prose; its failed job starts the next one."""
        rows = {r['uuid']: r for r in self.background_turn(ending, compact)}
        reminder = '[Your previous response had no visible output. Please continue and produce a user-visible response.]'
        rows['note'].update(message=dict(role='user', content=reminder))
        del rows['waiting']
        rows['stop'].update(parentUuid='note', hasOutput=False, hookErrors=[])
        rows['notice'].update(parentUuid='recap', message=dict(role='user', content=
            rows['notice']['message']['content'].replace('completed', 'failed')))
        rows['answer']['parentUuid'] = 'again'
        order = [r for r in rows.values()]
        at = order.index(rows['notice'])
        order.insert(at, dict(uuid='recap', type='system', subtype='away_summary', isMeta=False,
                              parentUuid='duration', content='Private idle recap'))
        order[at + 2:at + 2] = [
            dict(uuid='context', type='attachment', parentUuid='notice', attachment=dict(type='environment')),
            dict(uuid='again', type='user', parentUuid='context', promptId='completion', isMeta=True,
                 turnCompanion=True, ownNote=True, message=dict(role='user', content=reminder))]
        return order

    def use_cleared_session(self):
        launch, session = str(uuid.uuid4()), self.agent['session']
        self.source = self.root / (session + '.jsonl')
        self.path_patch.stop()
        self.path_patch = patch.object(server, 'transcript', return_value=self.source)
        self.path_patch.start()
        self.launch_file = self.root / (launch + '.jsonl')
        self.launch_file.write_text('')
        clear = dict(uuid='clear', type='user', parentUuid='caveat', message=dict(role='user', content=
                     '<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args></command-args>'))
        head = [dict(type='mode'), dict(uuid='caveat', type='user', parentUuid=None, isMeta=True,
                message=dict(role='user', content='<local-command-caveat>Private</local-command-caveat>')), clear,
                dict(uuid='context-0', type='attachment', parentUuid='clear', session_id=launch)]
        return launch, head

    def cleared(self, launch, head, rows):
        rows = [dict(r, session_id=launch) if r.get('uuid') else r for r in rows]
        if rows[0].get('type') == 'user' and 'parentUuid' not in rows[0]:
            rows[0]['parentUuid'] = head[-1]['uuid']
        return head + rows

    def queued_turn(self, text='Private queued question', answer='Next: Inspect the sample.'):
        def new():
            return str(uuid.uuid4())
        turn, source, delivery = new(), new(), new()
        self.source = self.root / (self.agent['session'] + '.jsonl')
        self.path_patch.stop()
        self.path_patch = patch.object(server, 'transcript', return_value=self.source)
        self.path_patch.start()
        human = dict(promptId=turn, turnPromptId=turn, turnOrigin='human',
                     turnPosition=dict(promptIndex=4, turnIndex=6))
        question = dict(type='user', origin=dict(kind='human'), message=dict(role='user', content='Earlier'), **human)
        queue = dict(type='queue-operation', operation='enqueue', content=text)
        remove = dict(queue, operation='remove', reason='absorbed_mid_turn', commandUuid=source, deliveryId=delivery)
        queued = dict(type='attachment', attachment=dict(type='queued_command', prompt=text, source_uuid=source,
                      delivery_id=delivery, commandMode='prompt', origin=dict(kind='human'), humanTurn=True))
        tool = dict(type='assistant', message=dict(role='assistant', stop_reason='tool_use',
                    content=[dict(type='tool_use', name='Read', id='call', input={})]))
        result = dict(type='user', promptId=turn, message=dict(role='user',
                      content=[dict(type='tool_result', tool_use_id='call')]))
        boundary = dict(type='system', subtype='compact_boundary', compactMetadata=dict(trigger='auto'))
        summary = dict(type='user', isCompactSummary=True, isVisibleInTranscriptOnly=True,
                       message=dict(role='user', content='Private recap'), **human)
        recovery = dict(type='user', promptId=turn, isMeta=True, turnCompanion=True, ownNote=True,
                        message=dict(role='user', content='[Your previous response had no visible output. '
                                     'Please continue and produce a user-visible response.]'))
        final = dict(type='assistant', message=dict(role='assistant', stop_reason='end_turn',
                     content=[dict(type='text', text=answer)]))
        rows = [question, queue, remove, queued, tool, result, boundary, summary, recovery, final]
        parent = None
        for row in rows:
            row['sessionId'] = self.source.stem
            if row['type'] != 'queue-operation':
                row.update(uuid=new(), parentUuid=None if row is boundary else parent)
                parent = row['uuid']
        result['sourceToolAssistantUUID'] = tool['uuid']
        boundary['compactMetadata']['preservedSegment'] = dict(headUuid=tool['uuid'], tailUuid=result['uuid'],
                                                               anchorUuid=summary['uuid'])
        return rows

    def test_proceed_recovers_queued_input_across_compaction(self):
        rows = self.queued_turn('<pasted_content id="sample">\nPrivate question\n</pasted_content id="sample">')
        rid = self.compacted_snapshot(rows)
        self.assertIsNotNone(rid)
        data = server.recent(self.source)
        self.assertEqual([m['id'] for m in data['messages']], [rows[-1]['uuid']])
        self.assertNotIn('Earlier', json.dumps(data))
        self.journal.offer_proceed(self.agent, data)
        self.assertEqual(data['proceed_id'], rid)
        away = dict(type='system', subtype='away_summary', isMeta=False, uuid=str(uuid.uuid4()),
                    parentUuid=rows[-1]['uuid'], content='Private idle recap')
        rows.insert(1, dict(type='api-request', params='x' * (2 * 1024 * 1024)))
        self.assertEqual(self.compacted_snapshot(rows + [away]), rid)
        self.request.update(request_id=rid, text=server.PROCEED_TEXT)
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        later = server.recent(self.source)
        self.journal.offer_proceed(self.agent, later)
        self.assertNotIn('proceed_id', later)

    def test_actions_need_only_the_end_of_the_reply(self):
        """Nothing earlier in the turn, known or unknown, can hide an action."""
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        scope = 'PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main\n\n'
        for ending, text in [('Next: Inspect the sample.', server.PROCEED_TEXT), (server.RESTART_LINE, server.RESTART_TEXT),
                             (scope + server.RAISE_PR_LINE, server.RAISE_PR_TEXT)]:
            with self.subTest(action=text):
                self.check_end_of_reply(ending, text)

    def check_end_of_reply(self, ending, text):
        valid = self.queued_turn(answer=ending)
        offered = self.compacted_snapshot(valid)
        self.assertIsNotNone(offered)
        def peer(r):
            r[3].pop('attachment')
            r[3].update(type='user', isMeta=True, origin=dict(kind='peer'), message=dict(role='user', content='Private peer note'))
        for change in [lambda r: None, peer, lambda r: r.pop(1), lambda r: r.pop(2),
                       lambda r: r.insert(4, dict(type='file-history-delta', data='x')),
                       lambda r: r.insert(4, dict(type='future-record', value=[1])),
                       lambda r: r[2].update(sessionId='other'), lambda r: r[6]['compactMetadata'].update(trigger='manual'),
                       lambda r: r[7].update(summarizedTurnPromptUuids=['a', 'b']), lambda r: r[7].update(turnOrigin='peer'),
                       lambda r: r[0].update(promptId='other'), lambda r: r.__delitem__(slice(0, 9)),
                       lambda r: r.append(dict(type='file-history-snapshot')),
                       lambda r: r.append(dict(type='future-record')),
                       lambda r: r.extend([r[1], dict(r[1], operation='remove')])]:
            changed = json.loads(json.dumps(valid))
            change(changed)
            with self.subTest(line=change.__code__.co_firstlineno):
                self.assertEqual(self.compacted_snapshot(changed), offered)
        # Newer input, work or an unfinished or altered reply still hides it.
        end = valid[-1]['uuid']
        def later(**row):
            return lambda r: r.append(dict(uuid=str(uuid.uuid4()), parentUuid=end, **row))
        for change in [lambda r: r.append(r[1]), later(type='user', message=dict(role='user', content='New input')),
                       later(type='user', isMeta=True, message=dict(role='user', content='Private')),
                       later(type='assistant', message=dict(role='assistant', stop_reason='tool_use', content=[])),
                       later(type='attachment', attachment=dict(type='queued_command')),
                       later(type='system', subtype='stop_hook_summary', preventedContinuation=True),
                       lambda r: r[-1].update(sessionId='other'), lambda r: r[-1].update(isApiErrorMessage=True),
                       lambda r: r[-1]['message'].update(stop_reason='tool_use')]:
            changed = json.loads(json.dumps(valid))
            change(changed)
            with self.subTest(line=change.__code__.co_firstlineno):
                self.assertIsNone(self.compacted_snapshot(changed))
        # Every queued item counts, not only the last queue record.
        def queue(*steps):
            rows = [dict(type='queue-operation', operation=op, **({'content': item} if item else {}))
                    for op, item in (step.split(':') if ':' in step else (step, None) for step in steps)]
            return lambda r: r.extend(rows)
        for steps in [('enqueue:A', 'remove:A'), ('enqueue:A', 'enqueue:B', 'popAll'), ('remove:Earlier',),
                      ('enqueue:A', 'enqueue:B', 'remove:B', 'remove:A'), ('enqueue:A', 'enqueue:A', 'remove:A', 'remove:A')]:
            changed = json.loads(json.dumps(valid))
            queue(*steps)(changed)
            with self.subTest(settled=steps):
                self.assertEqual(self.compacted_snapshot(changed), offered)
        waiting = [('enqueue:A', 'enqueue:B', 'remove:A'), ('enqueue:A', 'enqueue:B', 'remove:B'),
                   ('enqueue:A', 'remove:Earlier'), ('enqueue:A', 'enqueue:A', 'remove:A'),
                   ('enqueue:A', 'popAll', 'enqueue:B'), ('enqueue:A', 'future'), ('future',),
                   # A dequeue may have taken an item queued before the reply.
                   ('dequeue',), ('enqueue:B', 'dequeue'), ('enqueue:A', 'enqueue:B', 'dequeue')]
        for steps in waiting:
            changed = json.loads(json.dumps(valid))
            queue(*steps)(changed)
            with self.subTest(waiting=steps):
                self.assertIsNone(self.compacted_snapshot(changed))
        # Removal names only text. The copy queued before the reply goes first.
        def across(earlier, *steps):
            def change(r):
                queue(*steps)(r)
                r[-len(steps) - 1:-len(steps) - 1] = [dict(type='queue-operation', operation=op, **({'content': item} if item else {}))
                                                    for op, item in earlier]
            return change
        old, taken = ('enqueue', 'A'), ('remove', 'A')
        for earlier, steps, shown in [([old], ('enqueue:A', 'remove:A'), False), ([old], ('enqueue:A', 'remove:A', 'remove:A'), True),
                                      ([old, taken], ('enqueue:A', 'remove:A'), True), ([old, ('popAll', None)], ('enqueue:A', 'remove:A'), True),
                                      ([old], ('enqueue:B', 'remove:B'), True), ([old], ('popAll', 'enqueue:A', 'remove:A'), True),
                                      ([old, ('dequeue', None)], ('enqueue:A', 'remove:A'), False),
                                      # A removal of the older copy settles it for later ones.
                                      ([old], ('remove:A', 'enqueue:A', 'remove:A'), True), ([old], ('remove:A', 'enqueue:A'), False),
                                      ([old, old], ('remove:A', 'enqueue:A', 'remove:A'), False)]:
            changed = json.loads(json.dumps(valid))
            across(earlier, *steps)(changed)
            with self.subTest(earlier=earlier, steps=steps):
                (self.assertEqual if shown else self.assertNotEqual)(self.compacted_snapshot(changed), offered)
        # The older copy may be out of the retained history. Only a cleared queue rules that out.
        def distant(earlier, *steps):
            def change(r):
                across(earlier, *steps)(r)
                r[0:0] = [dict(type='queue-operation', operation='enqueue', content='A'), dict(type='mode', padding='x' * (2 * 1024 * 1024))]
            return change
        for earlier, steps, shown in [([], ('enqueue:A', 'remove:A'), False), ([], ('remove:A', 'enqueue:A', 'remove:A'), False),
                                      ([old], ('enqueue:A', 'remove:A', 'remove:A'), False), ([], ('remove:A',), True),
                                      ([('popAll', None)], ('enqueue:A', 'remove:A'), True), ([], ('popAll', 'enqueue:A', 'remove:A'), True),
                                      ([], ('enqueue:A', 'remove:A', 'popAll'), True)]:
            changed = json.loads(json.dumps(valid))
            distant(earlier, *steps)(changed)
            with self.subTest(distant=earlier, steps=steps):
                (self.assertEqual if shown else self.assertIsNone)(self.compacted_snapshot(changed), *([offered] if shown else []))
        with self.source.open('a') as stream:
            stream.write('{"type":"user"')
        self.assertIsNone(server.follow_up_id(self.agent, server.recent(self.source), text))
        self.compacted_snapshot(valid + [valid[1]])
        self.request.update(request_id=offered, text=text)
        self.assertEqual(self.send()['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)
        # The dispatch recheck applies the same rule. Each case needs its own reply:
        # a repeated request ID only returns the saved rejection.
        used = {offered}
        for steps in waiting + [across([old], 'enqueue:A', 'remove:A'), distant([], 'enqueue:A', 'remove:A')]:
            rows = self.queued_turn(answer=ending)
            rid = self.compacted_snapshot(rows)
            self.assertNotIn(rid, used | {None})
            used.add(rid)
            (steps if callable(steps) else queue(*steps))(rows)
            self.compacted_snapshot(rows)
            self.request.update(request_id=rid, text=text)
            with self.subTest(dispatch=steps):
                self.assertEqual(self.send()['state'], 'rejected')
                self.assertEqual(self.dispatches, 0)


    def test_actions_show_whatever_started_the_turn(self):
        """A person, peer, job or skill may start it; only the reply matters."""
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        scope = 'PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main\n\n'
        launch, head = self.use_cleared_session()
        for field, ending in [('restart_id', server.RESTART_LINE), ('proceed_id', 'Next: Check the example.'),
                              ('raise_pr_id', scope + server.RAISE_PR_LINE)]:
            job, compacted = self.background_turn(ending, compact=False), self.background_turn(ending)
            large = json.loads(json.dumps(compacted))
            large[3]['content'] = 'x' * (2 * 1024 * 1024)
            peer = [dict(uuid='peer', type='user', isMeta=True, turnOrigin='peer', origin={'kind':'peer'},
                         message=dict(role='user', content='Private peer request')), dict(job[-2], parentUuid='peer')]
            pr = [dict(uuid='pr', type='user', message=dict(role='user', content='/pr review 42')), dict(job[-2], parentUuid='pr')]
            killed = [dict(r, message=dict(r['message'], content=r['message']['content'].replace('completed', 'killed')))
                      if r['uuid'] == 'notice' else r for r in job]
            cases = dict(job=job, killed=killed, compacted=compacted, large=large, peer=peer, pr=pr,
                         silent=self.silent_background_turn(ending),
                         cleared=self.cleared(launch, head, self.silent_background_turn(ending, compact=True)))
            for name, rows in cases.items():
                with self.subTest(field=field, name=name):
                    self.assertIn(field, self.background_snapshot(rows))
            newer = dict(uuid='newer', parentUuid='end', type='user', message=dict(role='user', content='New input'))
            self.assertFalse({'restart_id', 'proceed_id', 'raise_pr_id'} & self.background_snapshot(job + [newer]).keys())

    def test_peer_started_restart_offer_dispatches_once(self):
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        rows = [dict(uuid='peer', type='user', isMeta=True, turnOrigin='peer', message=dict(role='user', content='Private peer request')),
                dict(uuid='answer', type='assistant', parentUuid='peer', message=dict(role='assistant', stop_reason='end_turn',
                     content=[dict(type='text', text='Done.\n\n' + server.RESTART_LINE)]))]
        rid = self.background_snapshot(rows)['restart_id']
        self.request.update(request_id=rid, text=server.RESTART_TEXT)
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        self.assertNotIn('restart_id', self.background_snapshot(rows))

    def test_cleared_session_requires_proven_launch_id(self):
        launch, head = self.use_cleared_session()
        valid = self.cleared(launch, head, self.background_turn('Next: Check it.', compact=False))
        def proven(rows):
            self.source.write_text(''.join(json.dumps({'sessionId':self.source.stem, **r})+'\n' for r in rows))
            return server._cleared_launch_id(self.source, self.source.stat())
        self.assertEqual(proven(valid), launch)
        other = str(uuid.uuid4())
        (self.root / (other + '.jsonl')).write_text('')
        def head_row(uid, **change):
            return [dict(r, **change) if r.get('uuid') == uid else r for r in valid]
        def command(name, args=''):
            return dict(role='user', content='<command-name>%s</command-name>\n<command-message>clear</command-message>\n'
                        '<command-args>%s</command-args>' % (name, args))
        earlier = dict(uuid='earlier', type='user', parentUuid=None, message=dict(role='user', content='Hello'))
        cases = dict(
            not_uuid=[dict(r, session_id='launch') if 'session_id' in r else r for r in valid],
            no_clear=head_row('clear', message=dict(role='user', content='Hello')),
            other_command=head_row('clear', message=command('/resume')), arguments=head_row('clear', message=command('/clear', 'x')),
            assistant_clear=head_row('clear', type='assistant'), hidden_clear=head_row('clear', isMeta=True),
            foreign_clear=head_row('clear', sessionId=other), before_clear=head_row('caveat', session_id=launch),
            earlier_input=[earlier] + valid,
            distant=[dict(type='mode', padding='x' * (1024 * 1024))] + valid)
        for name, rows in cases.items():
            with self.subTest(name=name):
                self.assertIsNone(proven(rows))
        self.launch_file.unlink()
        self.assertIsNone(proven(valid))
        self.launch_file.mkdir()
        self.assertIsNone(proven(valid))


    def test_proceed_reads_pr_context_from_the_reply_not_the_prompt(self):
        url = 'https://forge.example/team/sample/pull/42'
        for prompt in ('/pr review 42', 'Review ' + url + ' using the PR skill and a read-only subagent.',
                       'Use the PR skill to approve ' + url, 'What now?'):
            for text, shown in [('Next: Inspect the sample.', True),
                                ('**Status:** Review completed for [PR #42](' + url + ')\n\n**Next:** Approve.', False),
                                ('```harken-pr-review\n{}\n```\n\nNext: Approve.', False)]:
                with self.subTest(prompt=prompt, text=text):
                    self.recommendation(text)
                    self.source.write_text(self.source.read_text().replace('What now?', prompt))
                    data = server.recent(self.source)
                    self.assertEqual(server.proceed_id(self.agent, data) is not None, shown)

    def compacted_skill_turn(self):
        self.agent['project'] = self.current['cwd'] = str(server.ROOT)
        self.recommendation(server.RESTART_LINE)
        rid = self.restart_offer(server.recent(self.source))
        self.assertIsNotNone(rid)
        question, answer = map(json.loads, self.source.read_text().splitlines())
        human = dict(promptId='turn', turnPromptId='turn', turnOrigin='human')
        question.update(human)
        call = dict(uuid='call', type='assistant', parentUuid='question',
                    message=dict(role='assistant', stop_reason='tool_use',
                                 content=[dict(type='tool_use', name='Skill', id='skill')]))
        result = dict(uuid='result', type='user', parentUuid='call', promptId='turn', sourceToolAssistantUUID='call',
                      message=dict(role='user', content=[dict(type='tool_result', tool_use_id='skill')]))
        note = dict(uuid='note', type='user', parentUuid='result', isMeta=True, turnCompanion=True,
                    promptId='turn', sourceToolUseID='skill', message=dict(role='user', content='Private note'))
        body = dict(note, uuid='body', parentUuid='note', message=dict(role='user', content=[dict(type='text', text='Private skill')]))
        boundary = dict(uuid='boundary', type='system', subtype='compact_boundary', parentUuid=None,
                        compactMetadata={'trigger':'auto', 'preservedSegment':{'anchorUuid':'summary'}})
        summary = dict(uuid='summary', type='user', parentUuid='boundary', isCompactSummary=True,
                       summarizedTurnPromptUuids=['question'], message=dict(content='Private recap'), **human)
        answer.update(parentUuid='summary')
        return rid, [question, call, result, note, body, boundary, summary, answer]

    def compacted_snapshot(self, rows, **kwargs):
        self.source.write_text(''.join(json.dumps({'sessionId':self.source.stem, **row})+'\n' for row in rows))
        data = server.recent(self.source, **kwargs)
        self.assertNotIn('Private', json.dumps(data))
        return (self.restart_offer(data) or server.proceed_id(self.agent, data)
                or server.follow_up_id(self.agent, data, server.RAISE_PR_TEXT))

    def test_restart_long_compacted_skill_turn_dispatches_once(self):
        rid, rows = self.compacted_skill_turn()
        rows[4]['message']['content'][0]['text'] += 'x'*(2*1024*1024)
        self.assertEqual(self.compacted_snapshot(rows), rid)
        self.request.update(request_id=rid, text=server.RESTART_TEXT)
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)

    def test_proceed_rechecks_pending_input_after_pacing(self):
        self.request.update(request_id=self.recommendation(), text=server.PROCEED_TEXT)
        record = self.journal.send(self.request, [self.agent], input_waiting=lambda thread: thread == self.agent['id'])
        self.assertEqual(record['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_proceed_once_across_clients_expiry_and_restart(self):
        rid = self.recommendation()
        self.assertIsNotNone(rid)
        self.request.update(request_id=rid, text='Proceed with the suggested next step in your preceding response.')
        self.dispatch_fails = True
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual([r['state'] for r in pool.map(self.send, [self.request]*2)], ['unknown']*2)
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=1')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send()['state'], 'discarded')
        self.assertEqual(self.dispatches, 1)

    def test_pr_action_metadata_is_receipt_bound_without_changing_prompt(self):
        action={'generation':'c'*32,'version':2,'snapshot_id':'d'*64,'number':42,'action':'review'}
        payload=dict(self.request,pr_action=action)
        result=self.send(payload)
        self.assertEqual(result['state'],'accepted')
        self.assertEqual(self.dispatches,1)
        with self.journal.connect() as db:
            saved=db.execute('SELECT payload,forwarded_at FROM requests WHERE request_id=?',(payload['request_id'],)).fetchone()
        self.assertEqual(json.loads(saved['payload'])['pr_action'],action)
        self.assertGreater(saved['forwarded_at'],0)
        with self.assertRaises(ValueError):self.send(dict(payload,pr_action={**action,'number':43}))
        self.assertEqual(self.dispatches,1,'Changing action metadata cannot replay an existing request')
        for bad in [None,{},dict(action,number=True),dict(action,number=0),dict(action,action='merge --admin'),dict(action,version=2.0),dict(action,extra=True)]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.send(dict(self.request,request_id=str(uuid.uuid4()),pr_action=bad))

    def test_resolve_comments_action_receipt_is_durable_and_not_replayed(self):
        action={'generation':'c'*32,'version':2,'snapshot_id':'d'*64,'number':42,'action':'resolve-comments'}
        payload=dict(self.request,pr_action=action)
        self.assertEqual(self.send(payload)['state'],'accepted')
        self.assertEqual(self.send(payload)['state'],'accepted')
        self.assertEqual(self.dispatches,1)
        with self.journal.connect() as db:
            saved=db.execute('SELECT payload FROM requests WHERE request_id=?',(payload['request_id'],)).fetchone()
        self.assertEqual(json.loads(saved['payload'])['pr_action'],action)
        with self.assertRaises(ValueError): self.send(dict(payload,pr_action={**action,'action':'review'}))
        self.assertEqual(self.dispatches,1)

    def test_resolve_conflicts_forwards_only_original_prompt_with_durable_receipt(self):
        action = {'generation':'c' * 32, 'version':2, 'snapshot_id':'d' * 64,
                  'number':42, 'action':'resolve-conflicts'}
        payload = dict(self.request, pr_action=action)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        with self.journal.connect() as db:
            saved = db.execute('SELECT payload,forwarded_at FROM requests WHERE request_id=?',
                               (payload['request_id'],)).fetchone()
        self.assertEqual(json.loads(saved['payload']), payload)
        self.assertGreater(saved['forwarded_at'], 0)
        with self.assertRaises(ValueError):
            self.send(dict(payload, pr_action={**action, 'action':'resolve-comments'}))
        with self.assertRaises(ValueError):
            self.send(dict(payload, request_id=str(uuid.uuid4()), attachment_ids=[]))
        self.assertEqual(self.dispatches, 1, 'No replay, rewrite, or direct repository operation')

    def test_merge_receipt_forwards_once_without_repository_operation(self):
        action = {'generation':'c' * 32, 'version':2, 'snapshot_id':'d' * 64,
                  'number':42, 'action':'merge'}
        payload = dict(self.request, pr_action=action)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        with self.journal.connect() as db:
            saved = db.execute('SELECT payload FROM requests WHERE request_id=?',
                               (payload['request_id'],)).fetchone()
        self.assertEqual(json.loads(saved['payload']), payload)
        with self.assertRaises(ValueError):
            self.send(dict(payload, pr_action={**action, 'head_sha':'a' * 40}))
        self.assertEqual(self.dispatches, 1)

    def test_request_rereview_prompt_receipt_forwards_once_and_preserves_text(self):
        action = {'generation':'c' * 32, 'version':2, 'snapshot_id':'d' * 64,
                  'number':42, 'action':'request-rereview'}
        payload = dict(self.request, pr_action=action)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send(payload)['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        with self.journal.connect() as db:
            saved = db.execute('SELECT payload FROM requests WHERE request_id=?',
                               (payload['request_id'],)).fetchone()
        self.assertEqual(json.loads(saved['payload']), payload)
        for invalid in ('request_rereview', 'Request-rereview', 'request-rereview --notify'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                server.validate_pr_action({**action, 'action':invalid})
        with self.assertRaises(ValueError):
            self.send(dict(payload, pr_action={**action, 'head_sha':'a' * 40}))

    def test_interrupt_sends_only_one_escape_without_native_queue_claim(self):
        self.agent['status'] = self.current['agent_status'] = 'working'
        payload = dict(thread=self.agent['id'], request_id=str(uuid.uuid4()))
        def query(*args):
            if 'send-keys' in args:
                self.assertEqual(args, ('--session','fixture','agent','send-keys','p1','esc'))
                with self.journal.connect() as db:
                    self.assertEqual(db.execute('SELECT state FROM interrupts').fetchone()[0], 'unknown')
                    self.assertIsNone(db.execute('SELECT * FROM queues').fetchone())
                return {}
            return {'agent': self.current}
        self.run.side_effect = query
        result = self.journal.interrupt(payload, [self.agent])
        self.assertEqual(result['interrupt']['state'], 'requested')
        self.assertNotIn('queue', result)
        self.journal.interrupt(payload, [self.agent])
        self.assertEqual(sum('send-keys' in call.args for call in self.run.call_args_list), 1)
        self.assertEqual(self.journal.interrupt(dict(payload,request_id=str(uuid.uuid4())), [self.agent])['interrupt']['state'], 'rejected')
        self.assertEqual(sum('send-keys' in call.args for call in self.run.call_args_list), 1)
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.journal.interrupt(payload, [self.agent])['interrupt']['state'], 'requested')
        self.assertEqual(sum('send-keys' in call.args for call in self.run.call_args_list), 1)
        with self.assertRaises(ValueError):
            self.journal.interrupt(dict(payload,thread='b'*64), [self.agent])

    def test_interrupt_unknown_does_not_retry(self):
        self.agent['status'] = self.current['agent_status'] = 'running'
        def query(*args):
            if 'send-keys' in args:
                raise server.subprocess.TimeoutExpired('mock', 1)
            return {'agent':self.current}
        self.run.side_effect = query
        payload = dict(thread=self.agent['id'],request_id=str(uuid.uuid4()))
        self.assertEqual(self.journal.interrupt(payload,[self.agent])['interrupt']['state'], 'unknown')
        self.assertEqual(self.journal.interrupt(payload,[self.agent])['interrupt']['state'], 'unknown')
        self.assertEqual(sum('send-keys' in call.args for call in self.run.call_args_list), 1)

    def test_interrupt_rejects_idle_approval_and_changed_identity(self):
        for field, value in [('agent_status','idle'), ('agent_status','blocked'), ('agent_session',{'kind':'id','value':str(uuid.uuid4())}), ('terminal_id','other'), ('pane_id','p2'), ('agent','shell')]:
            with self.subTest(field=field):
                self.agent['status'] = 'working'
                current = dict(self.current,agent_status='working'); current[field] = value
                self.run.side_effect = lambda *args: {'agent':current}
                result = self.journal.interrupt(dict(thread=self.agent['id'],request_id=str(uuid.uuid4())), [self.agent])
                self.assertEqual(result['interrupt']['state'], 'rejected')
                self.assertNotIn('queue', result)
        self.assertFalse(any('send-keys' in call.args for call in self.run.call_args_list))
        self.run.reset_mock()
        for status in ('idle','done','blocked','unknown'):
            self.agent['status'] = status
            self.assertEqual(self.journal.interrupt(dict(thread=self.agent['id'],request_id=str(uuid.uuid4())),[self.agent])['interrupt']['state'],'rejected')
        self.run.assert_not_called()

    def test_interrupt_validates_exact_fields_and_unique_session(self):
        payload = dict(thread=self.agent['id'],request_id=str(uuid.uuid4()))
        for invalid in (None, {}, dict(payload,key='esc'), dict(payload,text='stop'), dict(payload,thread='bad'), dict(payload,request_id='bad'), dict(payload,request_id=payload['request_id'].upper()), dict(payload,request_id=None)):
            with self.subTest(payload=invalid), self.assertRaises((ValueError,AttributeError)):
                self.journal.interrupt(invalid,[self.agent])
        self.agent['status'] = 'working'
        self.assertEqual(self.journal.interrupt(payload,[self.agent,dict(self.agent,id='b'*64)])['interrupt']['state'],'rejected')
        self.run.assert_not_called()

    def configure_skills(self, names):
        config = self.directory / 'config.json'
        config.write_text(json.dumps({'allowed_skills': names}))
        config.chmod(0o600)
        self.journal = server.SubmissionJournal(self.directory)

    def test_personal_skill_default_deny_and_client_cannot_override(self):
        self.request['text'] = '/pr rereview https://example.com/repository/pull/42'
        with self.assertRaises(ValueError):
            self.send()
        for extra in ({'allowed_skills': ['/pr']}, {'confirmed_skill': True}):
            with self.assertRaises(ValueError):
                self.send(dict(self.request, **extra))
        self.assertEqual(self.dispatches, 0)
        self.run.assert_not_called()

    def test_personal_skill_config_literal_arguments_dedup_and_receipt(self):
        self.configure_skills(['/pr', '/plugin:review'])
        self.request['text'] = '/pr rereview https://example.com/repository/pull/42 && literal'
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.dispatches, 1)
        envelope = '<command-name>/pr</command-name><command-message>pr</command-message><command-args>rereview https://example.com/repository/pull/42 &amp;&amp; literal</command-args>'
        # No entity decoding or substring receipts: only exact arguments count.
        self.assertFalse(server.command_envelope(envelope, self.request['text'], allowed_skills=self.journal.allowed_skills))
        envelope = envelope.replace('&amp;&amp;', '&&')
        self.source.write_text(json.dumps(dict(type='user', uuid='skill-receipt', message={'content': envelope})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'observed')
        self.assertFalse(server.command_envelope(envelope, self.request['text']))
        self.assertFalse(server.command_envelope(envelope.replace('/pr<', '/pr-other<'), self.request['text'], allowed_skills=self.journal.allowed_skills))
        self.assertFalse(server.command_envelope(envelope.replace('rereview', 'review'), self.request['text'], allowed_skills=self.journal.allowed_skills))

    def test_personal_skill_exact_names_and_single_line_only(self):
        self.configure_skills(['/pr', '/plugin:review'])
        for text in ('/pr-other', '/PR', '/prx arg', ' /pr', '/pr ', '/pr  args',
                     '/pr\n/clear', '/pr args\n', '/pr args\tmore', '/pr args\rmore',
                     '/pr a' + chr(0x2028) + 'b', '/pr a' + chr(0x2029) + 'b', '/pr a\x85b', '/plugin:reviews'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.send(dict(self.request, text=text))
        self.assertEqual(self.dispatches, 0)
        for text in ('/pr', '/pr literal arguments', '/plugin:review', '/plugin:review some args'):
            self.assertIsNotNone(server.skill_invocation(text, self.journal.allowed_skills))
        self.request['text'] = '/plugin:review file.py'
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.dispatches, 1)

    def test_personal_skill_cannot_be_queued_or_change_builtin_rules(self):
        self.configure_skills(['/pr'])
        self.assertFalse(hasattr(self.journal, 'queue_action'))
        for text in ('/compact extra', '/model unsafe', '/clear extra', '/exit', '/permissions'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.send(dict(self.request, text=text))
        self.assertEqual(self.dispatches, 0)

    def test_personal_skill_config_restart_removal_and_identity_guard(self):
        self.configure_skills(['/pr'])
        self.assertEqual(server.load_allowed_skills(self.directory), frozenset(['/pr']))
        config = self.directory / 'config.json'
        config.write_text('{"allowed_skills": []}')
        self.assertEqual(self.journal.allowed_skills, frozenset(['/pr']))  # startup snapshot
        self.journal = server.SubmissionJournal(self.directory)
        self.request['text'] = '/pr'
        with self.assertRaises(ValueError):
            self.send()
        self.configure_skills(['/pr'])
        self.current['terminal_id'] = 'replacement'
        self.assertEqual(self.send()['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_voice_gateway_comes_from_owner_only_config_json(self):
        config = self.directory / 'config.json'
        self.assertIsNone(server.load_voice_gateway(self.directory))  # no file
        gateway = {'url': 'wss://gateway.example.com/v1/realtime', 'key': 'private-secret', 'model': 'm-1', 'name': 'Test gateway', 'voices': ['alloy', 'coral']}
        config.write_text(json.dumps({'allowed_skills': ['/pr']})); config.chmod(0o600)
        self.assertIsNone(server.load_voice_gateway(self.directory))  # no voice_gateway
        config.write_text(json.dumps({'allowed_skills': ['/pr'], 'voice_gateway': gateway})); config.chmod(0o600)
        self.assertEqual(server.load_voice_gateway(self.directory), gateway)
        self.assertEqual(server.load_allowed_skills(self.directory), frozenset({'/pr'}))  # still loads beside it
        server.SubmissionJournal(self.directory)
        config.chmod(0o644)  # the key lives here: group/other-readable is refused
        with self.assertRaises(ValueError): server.load_voice_gateway(self.directory)
        config.chmod(0o600)
        for bad in ({**gateway, 'url': 'ws://gateway.example.com/x'}, {**gateway, 'extra': 1}, {'url': gateway['url']}, 'x'):
            config.write_text(json.dumps({'voice_gateway': bad})); config.chmod(0o600)
            with self.subTest(bad=str(bad)[:60]), self.assertRaises(ValueError) as error:
                server.load_voice_gateway(self.directory)
            self.assertNotIn('private-secret', str(error.exception))

    def test_personal_skill_config_invalid_and_unsafe_files_fail_closed(self):
        config = self.directory / 'config.json'
        for data in ('{', '[]', '{"unknown": []}', '{"allowed_skills": "*"}',
                     '{"allowed_skills": [], "allowed_skills": ["/pr"]}',
                     *[json.dumps({'allowed_skills': [name]}) for name in ('*', '/pr*', 'pr', '/pr args', '/pr\n', '/model', '/compact', '/clear', '/rename', '/permissions', '/EXIT', '/a' + 'x' * 80)],
                     json.dumps({'allowed_skills': ['/pr'] * 65}), ' ' * 16385):
            config.write_text(data); config.chmod(0o600)
            with self.subTest(data=data[:100]), self.assertRaises(ValueError):
                server.SubmissionJournal(self.directory)
        config.write_text('{"allowed_skills": ["/pr"]}'); config.chmod(0o644)
        with self.assertRaises(ValueError):
            server.SubmissionJournal(self.directory)
        config.unlink(); config.symlink_to(self.source)
        with self.assertRaises(ValueError):
            server.SubmissionJournal(self.directory)
        config.unlink(); config.mkdir()
        with self.assertRaises(ValueError):
            server.SubmissionJournal(self.directory)
        config.rmdir()
        self.assertEqual(server.load_allowed_skills(self.directory), frozenset())
        self.run.assert_not_called()

    def test_clear_continues_only_same_process_and_preserves_thread(self):
        self.request['text'] = '/clear'
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'):
            result = self.send()
            self.assertEqual(result['state'], 'context-clear-requested')
            self.journal.bind_discovered([self.agent])
            self.assertEqual(self.journal.context_clear_status(self.agent['id'])['state'], 'context-clear-requested')
            fresh = dict(self.agent, id='b' * 64, session=str(uuid.uuid4()))
            mapped = self.journal.bind_discovered([fresh])
            self.assertEqual(mapped[0]['id'], self.agent['id'])
            self.assertEqual(mapped[0]['session'], fresh['session'])
            self.assertEqual(self.send()['state'], 'context-changed')
            clear_id = self.request['request_id']
            self.assertEqual(self.journal.context_clear_status(self.agent['id'])['state'], 'context-changed')
            self.assertIsNone(self.journal.context_clear_status('b' * 64))
            self.assertEqual(self.dispatches, 1)
            self.request = dict(self.request, request_id=str(uuid.uuid4()), text='First prompt after clear')
            self.current['agent_session']['value'] = fresh['session']
            self.assertEqual(self.journal.send(self.request, mapped)['state'], 'accepted')
            self.assertEqual(self.dispatches, 2)
            restarted = server.SubmissionJournal(self.directory)
            self.assertEqual(restarted.bind_discovered([fresh])[0]['id'], self.agent['id'])
            completion = restarted.context_clear_status(self.agent['id'])
            self.assertEqual(completion['state'], 'context-changed')
            self.assertEqual(completion['request_id'], clear_id)
            self.assertEqual(completion['command'], '/clear')
            self.assertIn('not independently verified', completion['detail'])
            replacement = dict(fresh, id='c' * 64, session=str(uuid.uuid4()))
            self.assertEqual(restarted.bind_discovered([replacement])[0]['id'], 'c' * 64)

    def test_legacy_clear_completion_is_demoted_without_independent_evidence(self):
        self.request['text'] = '/clear'
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'):
            self.send()
        with self.journal.connect() as db:
            db.execute("UPDATE requests SET state='context-cleared' WHERE request_id=?", (self.request['request_id'],))
        self.journal = server.SubmissionJournal(self.directory)
        record = self.journal.context_clear_status(self.agent['id'])
        self.assertEqual(record['state'], 'context-changed')
        self.assertIn('not independently verified', record['detail'])
        self.assertEqual(self.dispatches, 1)

    def test_clear_replacement_process_and_expired_intent_not_inherited(self):
        self.request['text'] = '/clear'
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'):
            self.send()
        fresh = dict(self.agent, id='b' * 64, session=str(uuid.uuid4()))
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='789:456'):
            self.assertEqual(self.journal.bind_discovered([fresh])[0]['id'], fresh['id'])
        with self.journal.connect() as db:
            db.execute('UPDATE clear_bindings SET deadline=0')
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'):
            self.assertEqual(self.journal.bind_discovered([fresh])[0]['id'], fresh['id'])

    def test_clear_unknown_ack_does_not_authorize_following(self):
        self.request['text'] = '/clear'
        self.dispatch_fails = True
        with patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'):
            self.assertEqual(self.send()['state'], 'unknown')
            fresh = dict(self.agent, id='b' * 64, session=str(uuid.uuid4()))
            self.assertEqual(self.journal.bind_discovered([fresh])[0]['id'], fresh['id'])
            self.send()
            self.assertEqual(self.dispatches, 1)

    def test_explicit_reconciliation_audit_and_restart(self):
        self.send()
        with self.journal.connect() as db:
            db.execute("UPDATE requests SET state='submitted'")
        candidate = str(uuid.uuid4())
        self.source.write_text(json.dumps(dict(type='user', uuid=candidate, sessionId=self.agent['session'], message={'content': 'Other terminal draft ' + self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'submitted')
        evidence = self.journal.reconciliation_evidence(self.agent['id'], [self.agent])
        payload = dict(thread=self.agent['id'], request_id=self.request['request_id'], evidence_token=evidence['evidence_token'], decision='received', candidate_uuid=candidate, reason='I reviewed the combined user text and confirm inclusion')
        with self.assertRaises(ValueError):
            self.journal.reconcile_submission(dict(payload, candidate_uuid=str(uuid.uuid4())), [self.agent])
        self.assertEqual(self.journal.reconcile_submission(payload, [self.agent])['state'], 'acknowledged')
        with self.assertRaises(ValueError):
            self.journal.reconcile_submission(payload, [self.agent])
        self.assertEqual(self.send()['state'], 'acknowledged')
        self.assertEqual(self.dispatches, 1)
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'acknowledged')
        with self.journal.connect() as db:
            audit = db.execute('SELECT * FROM reconciliation_audit').fetchone()
            self.assertEqual(audit['old_state'], 'submitted')
            self.assertEqual(audit['candidate_uuid'], candidate)
            self.assertEqual(audit['reason'], payload['reason'])
            self.assertEqual(audit['prompt_hash'], server.hashlib.sha256(self.request['text'].encode()).hexdigest())

    def test_reconciliation_stale_and_wrong_identity(self):
        self.send()
        with self.journal.connect() as db:
            db.execute("UPDATE requests SET state='submitted'")
        evidence = self.journal.reconciliation_evidence(self.agent['id'], [self.agent])
        payload = dict(thread=self.agent['id'], request_id=self.request['request_id'], evidence_token=evidence['evidence_token'], decision='close-unresolved', reason='Receipt cannot be established; no resend')
        self.source.write_text('{}\n')
        with self.assertRaises(ValueError):
            self.journal.reconcile_submission(payload, [self.agent])
        with self.assertRaises(ValueError):
            self.journal.reconciliation_evidence(self.agent['id'], [dict(self.agent, session=str(uuid.uuid4()))])
        payload['evidence_token'] = self.journal.reconciliation_evidence(self.agent['id'], [self.agent])['evidence_token']
        self.assertEqual(self.journal.reconcile_submission(payload, [self.agent])['state'], 'closed-unresolved')
        self.assertEqual(self.dispatches, 1)

    def test_reconciliation_first_candidate_and_truncation(self):
        self.send()
        with self.journal.connect() as db:
            db.execute("UPDATE requests SET state='submitted'")
        first, later = str(uuid.uuid4()), str(uuid.uuid4())
        self.source.write_text(''.join(json.dumps(dict(type='user', uuid=i, message={'content': text})) + '\n' for i, text in [(first, 'Interleaved text'), (later, self.request['text'])]))
        evidence = self.journal.reconciliation_evidence(self.agent['id'], [self.agent])
        self.assertEqual([c['uuid'] for c in evidence['candidates']], [first])
        payload = dict(thread=self.agent['id'], request_id=self.request['request_id'], evidence_token=evidence['evidence_token'], decision='received', candidate_uuid=later, reason='Cannot skip earlier user turn')
        with self.assertRaises(ValueError):
            self.journal.reconcile_submission(payload, [self.agent])
        replacement = self.root / 'replacement'
        replacement.write_text('')
        replacement.replace(self.source)
        with self.assertRaises(ValueError):
            self.journal.reconcile_submission(payload, [self.agent])
        self.assertEqual(self.dispatches, 1)

    def test_duplicate_ack_and_digest_conflict(self):
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        with self.assertRaises(ValueError):
            self.send(dict(self.request, text='Different'))

    def test_unknown_restart_and_pending_gate(self):
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send()['state'], 'unknown')
        other = dict(self.request, request_id=str(uuid.uuid4()))
        self.assertEqual(self.send(other)['state'], 'rejected')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)

    def test_identity_busy_blocked(self):
        for state in ('blocked', 'unknown'):
            self.agent['status'] = state
            self.assertEqual(self.send(dict(self.request, request_id=str(uuid.uuid4())))['state'], 'rejected')
        self.agent['status'] = 'idle'
        self.current['terminal_id'] = 'replacement'
        self.assertEqual(self.send()['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_tui_trims_outer_whitespace(self):
        self.request['text'] = '  Synthetic prompt only \n'
        self.send()
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='trimmed', message={'content': 'Synthetic prompt only'})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'observed')

    def test_observation_plain_user_only(self):
        self.send()
        for extra in ({'isMeta': True}, {'isSidechain': True}):
            row = dict(type='user', uuid='ignored', message={'content': self.request['text']}, **extra)
            with self.source.open('a') as stream:
                stream.write(json.dumps(row) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='observed-id', message={'content': self.request['text']})) + '\n')
        result = self.journal.status(self.agent['id'])
        self.assertEqual(result['state'], 'observed')
        self.assertEqual(result['observed_uuid'], 'observed-id')

    def test_changed_inode_and_interleaving_fail_closed(self):
        self.send()
        replacement = self.root / 'new'
        replacement.write_text(json.dumps(dict(type='user', uuid='x', message={'content': self.request['text']})) + '\n')
        replacement.replace(self.source)
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')

    def test_session_pending_survives_new_pane_binding(self):
        self.dispatch_fails = True
        self.send()
        replacement = dict(self.agent, id='b' * 64, pane='p2')
        request = dict(self.request, thread=replacement['id'], request_id=str(uuid.uuid4()))
        result = self.journal.send(request, [replacement])
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(self.journal.status(replacement['id'], replacement['session'])['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)

    def test_information_command_envelope(self):
        self.request['text'] = '/cost'
        self.assertEqual(self.send()['state'], 'submitted')
        envelope = '<command-name>/cost</command-name>\n<command-message>cost</command-message>\n<command-args></command-args>'
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='command-observed', message={'content': envelope})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'observed')
        self.assertFalse(server.command_envelope(envelope.replace('/cost', '/clear'), '/cost'))
        self.assertFalse(server.command_envelope(envelope.replace('<command-args>', '<command-args>extra'), '/cost'))

    def test_clear_confirmation_and_old_transcript_only(self):
        for text, confirmation in [('/clear', False), ('/clear', 1), ('/clear ', True), ('/clear extra', True), ('/cost', True)]:
            with self.assertRaises(ValueError):
                self.send(dict(self.request, text=text, confirmed_clear=confirmation))
        self.request.update(text='/clear')
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)
        envelope = '<command-name>/clear</command-name><command-message>clear</command-message><command-args></command-args>'
        self.assertTrue(server.command_envelope(envelope, '/clear'))
        # New conversation UUID is not blocked or inferred successful by old unknown.
        new_agent = dict(self.agent, id='b' * 64, session=str(uuid.uuid4()))
        self.assertIsNone(self.journal.status(new_agent['id'], new_agent['session']))
        self.current['agent_session']['value'] = new_agent['session']
        other = dict(self.request, request_id=str(uuid.uuid4()), thread=new_agent['id'])
        self.assertEqual(self.journal.send(other, [new_agent])['state'], 'unknown')
        self.assertEqual(self.dispatches, 2)
        self.assertEqual(self.journal.status(self.agent['id'], self.agent['session'])['state'], 'unknown')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='clear-envelope', message={'content': envelope})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'], self.agent['session'])['state'], 'observed')
        self.assertEqual(self.dispatches, 2)

    def test_compact_direct_receipt_and_no_retry(self):
        for fields in ({'confirmed_compact': False}, {'confirmed_compact': 1},
                       {'confirmed_compact': True}, {'confirmed_clear': True},
                       {'confirmed_compact': True, 'confirmed_clear': True}):
            with self.assertRaises(ValueError):
                self.send(dict(self.request, text='/compact', **fields))
        for text in ('/compact extra', '/compact ', ' /compact', '/compact\n'):
            with self.assertRaises(ValueError):
                self.send(dict(self.request, text=text))
        self.assertEqual(self.dispatches, 0)
        self.request.update(text='/compact')
        self.assertEqual(self.send()['state'], 'submitted')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.dispatches, 1)
        envelope = '<command-name>/compact</command-name><command-message>compact</command-message><command-args></command-args>'
        self.assertTrue(server.command_envelope(envelope, '/compact'))
        self.assertFalse(server.command_envelope(envelope.replace('<command-args>', '<command-args>extra'), '/compact'))
        self.assertFalse(server.command_envelope(envelope.replace('/compact', '/clear'), '/compact'))
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='assistant', uuid='not-receipt', message={'content': '/compact'})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'submitted')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='compact-receipt', message={'content': envelope})) + '\n')
        result = self.journal.status(self.agent['id'])
        self.assertEqual(result['state'], 'observed')
        self.assertIn('not proof of completion', result['detail'])
        self.assertEqual(self.send()['state'], 'observed')
        self.assertEqual(self.dispatches, 1)

    def test_compact_plain_text_is_not_receipt(self):
        self.request.update(text='/compact')
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='plain', message={'content': '/compact'})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'unknown')
        self.assertEqual(self.send()['state'], 'unknown')
        self.assertEqual(self.dispatches, 1)

    def test_pasted_transport_receipt(self):
        self.request['text'] = 'First line\nSecond line'
        self.send()
        wrapper = '\n\n<pasted_content id="abc123">\n' + self.request['text'] + '\n</pasted_content id="abc123">\n'
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='pasted-receipt', message={'content': wrapper})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'observed')
        self.assertEqual(self.dispatches, 1)

    def test_rename_metadata_receipt(self):
        self.request['text'] = '/rename llm'
        self.send()
        notification = '<system-reminder>\nThe user named this session "llm". This may indicate the session\'s focus or intent.\n</system-reminder>'
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', isMeta=True, uuid='wrong-rename-meta', message={'content': notification.replace('"llm"', '"other"')})) + '\n')
        self.assertNotIn('command_ack', self.journal.status(self.agent['id']))
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', isMeta=True, uuid='rename-meta', message={'content': notification})) + '\n')
        result = self.journal.status(self.agent['id'])
        self.assertEqual(result['state'], 'observed')
        self.assertEqual(result['command_ack'], 'Session renamed to: llm')
        self.journal = server.SubmissionJournal(self.directory)
        self.assertEqual(self.journal.status(self.agent['id'])['command_ack'], 'Session renamed to: llm')
        self.assertEqual(self.dispatches, 1)

    def test_rename_name_validation_and_receipt(self):
        for text in ('/rename', '/rename ', '/rename  extra', '/rename extra ', '/rename a\nb', '/rename ' + 'a' * 121):
            with self.assertRaises(ValueError):
                self.send(dict(self.request, text=text))
        self.request['text'] = '/rename My project thread'
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.send()['state'], 'submitted')
        self.assertEqual(self.dispatches, 1)
        envelope = '<command-name>/rename</command-name><command-message>rename</command-message><command-args>My project thread</command-args>'
        self.assertFalse(server.command_envelope(envelope.replace('My project thread', 'Other'), self.request['text']))
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='rename-receipt', message={'content': envelope})) + '\n')
        result = self.journal.status(self.agent['id'])
        self.assertEqual(result['state'], 'observed')
        self.assertNotIn('command_ack', result, 'Receipt alone cannot confirm a rename')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='rename-output', parentUuid='rename-receipt', message={'content': '<local-command-stdout>Session renamed to: My project thread</local-command-stdout>'})) + '\n')
        result = self.journal.status(self.agent['id'])
        self.assertEqual(result['command_ack'], 'Session renamed to: My project thread')
        self.assertEqual(result['observed_uuid'], 'rename-receipt')
        self.assertEqual(self.dispatches, 1)

    def test_rename_receipt_does_not_confirm_wrong_name_or_cross_user_turn(self):
        self.request['text'] = '/rename wanted'
        self.send()
        envelope = '<command-name>/rename</command-name><command-message>rename</command-message><command-args>wanted</command-args>'
        self.source.write_text(json.dumps(dict(type='user', uuid='command', message={'content': envelope})) + '\n')
        self.assertNotIn('command_ack', self.journal.status(self.agent['id']))
        with self.source.open('a') as stream:
            for item in [dict(type='user', uuid='next', message={'content': 'Another user prompt'}),
                         dict(type='user', uuid='stdout', parentUuid='command', message={'content': '<local-command-stdout>Session renamed to: wanted</local-command-stdout>'})]:
                stream.write(json.dumps(item) + '\n')
        self.assertNotIn('command_ack', self.journal.status(self.agent['id']))
        self.assertEqual(self.dispatches, 1)

    def test_busy_plain_prompts_forward_directly_and_commands_stay_idle_only(self):
        for state in ('working', 'running'):
            self.agent['status'] = self.current['agent_status'] = state
            request = dict(self.request, request_id=str(uuid.uuid4()))
            self.assertEqual(self.send(request)['state'], 'accepted')
            self.assertEqual(self.send(request)['state'], 'accepted')
        self.assertEqual(self.dispatches, 2)
        self.configure_skills(['/pr'])
        for text in ('/cost', '/context', '/clear', '/compact', '/rename example', '/pr review'):
            request = dict(self.request, request_id=str(uuid.uuid4()), text=text)
            self.assertEqual(self.send(request)['state'], 'rejected')
        self.assertEqual(self.dispatches, 2)

    def test_accepted_plain_send_does_not_block_next_but_blocks_commands(self):
        self.assertEqual(self.send()['state'], 'accepted')
        other = dict(self.request, request_id=str(uuid.uuid4()))
        self.assertEqual(self.send(other)['state'], 'accepted')
        self.assertEqual(self.dispatches, 2)
        command = dict(self.request, request_id=str(uuid.uuid4()), text='/clear')
        self.assertEqual(self.send(command)['state'], 'rejected')
        self.assertEqual(self.dispatches, 2)

    def test_repeated_buffered_prompt_never_reuses_earlier_receipt(self):
        self.send()
        other = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(other)
        self.source.write_text(json.dumps(dict(type='user', uuid='first-only', message={'content':self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        self.assertEqual(self.send()['state'], 'observed')
        command = dict(self.request, request_id=str(uuid.uuid4()), text='/clear')
        self.assertEqual(self.send(command)['state'], 'rejected')
        self.assertEqual(self.dispatches, 2)
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='second-only', message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.send(other)['observed_uuid'], 'second-only')
        self.assertEqual(self.send()['observed_uuid'], 'first-only')
        self.assertEqual(self.dispatches, 2)

    def test_busy_receipts_scan_past_distinct_input_with_different_baselines(self):
        self.agent['status'] = self.current['agent_status'] = 'working'
        self.send()
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='assistant', uuid='progress', message={'content': 'Working'})) + '\n')
        later = dict(self.request, request_id=str(uuid.uuid4()), text='Later synthetic prompt')
        self.run.side_effect = lambda *args: {} if 'prompt' in args else {'agent': self.current}
        self.assertEqual(self.send(later)['state'], 'accepted')
        with self.source.open('a') as stream:
            for uid, text in [('first', self.request['text']), ('second', later['text'])]:
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': text})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'second')
        self.assertEqual(self.send()['observed_uuid'], 'first')
        self.agent['status'] = self.current['agent_status'] = 'idle'
        self.assertEqual(self.send(dict(later, request_id=str(uuid.uuid4()), text='/compact'))['state'], 'submitted')

    def test_repeated_receipts_different_baselines_are_assigned_in_order(self):
        self.send()
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='assistant', uuid='progress', message={'content': 'Working'})) + '\n')
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        def append(uid):
            with self.source.open('a') as stream:
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': self.request['text']})) + '\n')
        append('first')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        self.assertEqual(self.send()['observed_uuid'], 'first')
        append('second')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'second')
        self.assertEqual(self.send()['observed_uuid'], 'first')

    def test_expired_or_missing_baseline_earlier_identical_send_stays_ambiguous(self):
        self.send()
        first = self.request['request_id']
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        self.source.write_text(json.dumps(dict(type='user', uuid='delayed-first', message={'content': self.request['text']})) + '\n')
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=? WHERE request_id=?', (server.time.time() - 31, first))
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.journal.connect() as db:
            db.execute("UPDATE requests SET state='accepted',created_at=?,source=NULL,observed_uuid=NULL WHERE request_id=?", (server.time.time(), first))
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')

    def test_expired_identical_receipt_is_reserved_without_reviving_notification(self):
        self.send()
        first = self.request['request_id']
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=? WHERE request_id=?', (server.time.time() - 31, first))
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        def append(uid):
            with self.source.open('a') as stream:
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': self.request['text']})) + '\n')
        append('late-first')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.journal.connect() as db:
            expired = db.execute('SELECT * FROM requests WHERE request_id=?', (first,)).fetchone()
            self.assertEqual((expired['state'], expired['observed_uuid']), ('discarded', 'late-first'))
        append('actual-second')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'actual-second')
        self.assertEqual(self.send()['state'], 'discarded')
        self.assertEqual(self.dispatches, 2)

    def test_expired_identical_without_baseline_reserves_one_candidate_not_all_future_receipts(self):
        self.send()
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=?,source=NULL WHERE request_id=?',
                       (server.time.time() - 31, self.request['request_id']))
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        self.source.write_text(''.join(json.dumps(dict(type='user', uuid=uid, message={'content': self.request['text']})) + '\n'
                                       for uid in ('reserved-first', 'current-second')))
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'current-second')
        with self.journal.connect() as db:
            expired = db.execute('SELECT * FROM requests WHERE request_id=?', (self.request['request_id'],)).fetchone()
            self.assertEqual((expired['state'], expired['observed_uuid']), ('discarded', 'reserved-first'))
        self.assertEqual(self.dispatches, 2)

    def test_expired_receipts_before_new_baseline_do_not_block_later_identical_send(self):
        self.send()
        self.source.write_text(json.dumps(dict(type='user', uuid='old-receipt', message={'content': self.request['text']})) + '\n')
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=?', (server.time.time() - 31,))
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='new-receipt', message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'new-receipt')
        self.assertEqual(self.dispatches, 2)

    def test_multiple_expired_identical_sends_reserve_distinct_records_across_baselines(self):
        self.send()
        first = self.request['request_id']
        self.source.write_text(json.dumps(dict(type='assistant', uuid='progress', message={'content': 'Working'})) + '\n')
        second = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(second)
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=?', (server.time.time() - 31,))
            db.execute('UPDATE requests SET source=NULL WHERE request_id=?', (second['request_id'],))
        third = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(third)
        with self.source.open('a') as stream:
            for uid in ('first-reserved', 'second-reserved'):
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='third-current', message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'third-current')
        with self.journal.connect() as db:
            rows = db.execute('SELECT state,observed_uuid FROM requests ORDER BY rowid').fetchall()
            self.assertEqual([tuple(row) for row in rows], [('discarded', 'first-reserved'),
                             ('discarded', 'second-reserved'), ('observed', 'third-current')])
        self.assertEqual(self.dispatches, 3)

    def test_expired_timeout_reserves_one_uuid_and_later_identical_send_can_confirm(self):
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=?', (server.time.time() - 31,))
        self.dispatch_fails = False
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.assertEqual(self.send(later)['state'], 'accepted')
        self.source.write_text(json.dumps(dict(type='user', uuid='one', message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.journal.connect() as db:
            expired = db.execute('SELECT * FROM requests WHERE request_id=?', (self.request['request_id'],)).fetchone()
            self.assertEqual((expired['state'], expired['observed_uuid'], expired['forwarded_at']), ('discarded', 'one', 0))
            detail = expired['detail']
        self.journal = server.SubmissionJournal(self.directory)
        with self.source.open('a') as stream:
            for uid in ('one', 'two'):
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.send(later)['observed_uuid'], 'two')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'two')
        self.assertEqual(self.send()['state'], 'discarded')
        with self.journal.connect() as db:
            expired = db.execute('SELECT * FROM requests WHERE request_id=?', (self.request['request_id'],)).fetchone()
            self.assertEqual((expired['state'], expired['detail'], expired['observed_uuid'], expired['forwarded_at']), ('discarded', detail, 'one', 0))
        self.assertEqual(self.dispatches, 2)

    def test_multiple_expired_timeouts_with_missing_baseline_reserve_distinct_records(self):
        self.dispatch_fails = True
        for index in range(2):
            self.send(dict(self.request, request_id=str(uuid.uuid4())))
            with self.journal.connect() as db:
                db.execute('UPDATE requests SET created_at=?', (server.time.time() - 31,))
                if index == 0:
                    db.execute('UPDATE requests SET source=NULL')
            self.source.write_text(json.dumps(dict(type='assistant', uuid='progress', message={'content': 'Working'})) + '\n')
        self.dispatch_fails = False
        later = dict(self.request, request_id=str(uuid.uuid4()))
        self.send(later)
        with self.source.open('a') as stream:
            for uid, text in [('mismatch', 'Different text'), ('one', self.request['text']), ('one', self.request['text']), ('two', self.request['text'])]:
                stream.write(json.dumps(dict(type='user', uuid=uid, message={'content': text})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with self.source.open('a') as stream:
            stream.write(json.dumps(dict(type='user', uuid='three', message={'content': self.request['text']})) + '\n')
        self.assertEqual(self.journal.status(self.agent['id'])['observed_uuid'], 'three')
        with self.journal.connect() as db:
            rows = db.execute('SELECT state,observed_uuid FROM requests ORDER BY rowid').fetchall()
            self.assertEqual([tuple(row) for row in rows], [('discarded', 'one'), ('discarded', 'two'), ('observed', 'three')])
        self.assertEqual(self.dispatches, 3)

    def test_only_acknowledged_receipts_skip_mismatches(self):
        self.dispatch_fails = True
        self.assertEqual(self.send()['state'], 'unknown')
        self.source.write_text(''.join(json.dumps(dict(type='user', uuid=uid, message={'content': text})) + '\n'
                                       for uid, text in [('other', 'Interleaved prompt'), ('later', self.request['text'])]))
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'unknown')

    def test_legacy_queues_preserved_inert_across_restart(self):
        item = str(uuid.uuid4())
        with self.journal.connect() as db:
            db.execute("INSERT INTO queues (thread,session_key,paused,reason,heartbeat) VALUES (?,?,0,'Ready',0)", (self.agent['id'], self.agent['session']))
            db.execute("INSERT INTO queue_items (id,thread,text,state,attachment_ids) VALUES (?,?,?,'queued','[]')", (item, self.agent['id'], 'Legacy unsent text'))
        self.journal = server.SubmissionJournal(self.directory)
        self.assertFalse(hasattr(server, 'QueueScheduler'))
        self.assertFalse(hasattr(self.journal, 'queue_action'))
        self.assertFalse(hasattr(self.journal, 'queue_status'))
        with self.journal.connect() as db:
            self.assertEqual(db.execute('SELECT paused FROM queues').fetchone()[0], 1)
            self.assertEqual(tuple(db.execute('SELECT id,text,state FROM queue_items').fetchone()), (item, 'Legacy unsent text', 'queued'))
        self.assertEqual(self.dispatches, 0)

    def test_busy_preflight_identity_and_status_rechecked(self):
        self.agent['status'] = 'working'
        for current in (dict(self.current, agent_status='blocked'), dict(self.current, terminal_id='replacement'), dict(self.current, agent_session={'kind':'id','value':str(uuid.uuid4())})):
            self.current = current
            self.assertEqual(self.send(dict(self.request, request_id=str(uuid.uuid4())))['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_direct_sends_from_two_clients_serialize_and_deduplicate(self):
        peer = server.SubmissionJournal(self.directory)
        barrier = server.threading.Barrier(2)
        results, errors = [], []
        def submit(journal):
            try:
                barrier.wait(timeout=2)
                results.append(journal.send(self.request, [self.agent])['state'])
            except Exception as error:
                errors.append(error)
        workers = [server.threading.Thread(target=submit, args=(journal,)) for journal in (self.journal, peer)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertTrue(all(state in ('accepted', 'unknown') for state in results))
        self.assertIn('accepted', results)
        self.assertEqual(self.dispatches, 1)

    def test_direct_sends_paced_after_ack_before_identity_recheck(self):
        self.send()
        self.run.reset_mock()
        clock = [server.time.time()]
        def pause(delay):
            # An independent writer can acquire SQLite while the sender waits.
            with self.journal.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                db.rollback()
            self.assertFalse(self.journal.lock._is_owned())
            clock[0] += delay + 0.01
        with patch.object(server.time, 'time', side_effect=lambda: clock[0]), patch.object(server.time, 'sleep', side_effect=pause) as sleep:
            self.send(dict(self.request, request_id=str(uuid.uuid4())))
        sleep.assert_called_once()
        self.assertGreater(sleep.call_args.args[0], 0)
        self.assertLessEqual(sleep.call_args.args[0], 0.5)
        self.assertIn('get', self.run.call_args_list[0].args)
        self.assertIn('prompt', self.run.call_args_list[1].args)

    def test_model_selection_does_not_retain_outer_pacing_lock(self):
        payload = dict(thread=self.agent['id'], request_id=str(uuid.uuid4()), model='fixture-model')
        def send(*args, **kwargs):
            self.assertFalse(self.journal.lock._is_owned())
            return {'state': 'submitted'}
        with patch.object(server, 'model_catalog', return_value={'options': [{'model': 'fixture-model'}]}), patch.object(self.journal, 'send', side_effect=send):
            self.assertEqual(self.journal.select_model(payload, [self.agent])['state'], 'submitted')

    def test_pacing_rechecks_if_another_client_forwarded_while_waiting(self):
        self.send()
        clock = [server.time.time()]
        pauses = []
        def pause(delay):
            pauses.append(delay)
            clock[0] += delay + 0.01
            if len(pauses) == 1:
                with self.journal.connect() as db:
                    db.execute('UPDATE requests SET forwarded_at=?', (clock[0],))
        with patch.object(server.time, 'time', side_effect=lambda: clock[0]), patch.object(server.time, 'sleep', side_effect=pause):
            self.assertEqual(self.send(dict(self.request, request_id=str(uuid.uuid4())))['state'], 'accepted')
        self.assertEqual(len(pauses), 2)
        self.assertEqual(self.dispatches, 2)

    def test_unconfirmed_receipt_auto_discard_no_replay(self):
        self.send()
        now = server.time.time()
        with self.journal.connect() as db:
            db.execute('UPDATE requests SET created_at=? WHERE request_id=?', (now, self.request['request_id']))
        with patch.object(server.time, 'time', return_value=now + 29):
            self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')
        with patch.object(server.time, 'time', return_value=now + 31):
            self.assertEqual(self.journal.status(self.agent['id'])['state'], 'discarded')
        self.assertEqual(self.send()['state'], 'discarded')
        self.assertEqual(self.dispatches, 1)

    def test_model_selection_dedicated_catalog_and_no_retry(self):
        model = 'fixture-model[1m]'
        self.request['text'] = '/model ' + model
        payload = dict(request_id=self.request['request_id'], thread=self.agent['id'], model=model)
        with self.assertRaises(ValueError):
            self.send()
        with patch.object(server, 'model_catalog', return_value={'options': [{'model': model}]}):
            first = self.journal.select_model(payload, [self.agent])
            second = self.journal.select_model(payload, [self.agent])
            self.assertEqual(first['requested_model'], model)
            self.assertEqual(first['model_change_state'], 'unverified')
            self.assertIsInstance(first['requested_model_at'], (float, int))
            self.assertGreater(first['requested_model_at'], 0)
            self.assertEqual(first, second)
            self.assertEqual(self.dispatches, 1)
            self.source.write_text(json.dumps({'type': 'user', 'uuid': str(uuid.uuid4()), 'message': {'content': '<command-name>/model</command-name>\n<command-message>model</command-message>\n<command-args>' + model + '</command-args>'}}) + '\n')
            observed = self.journal.status(self.agent['id'])
            self.assertEqual(observed['state'], 'observed')
            self.assertEqual(observed['model_change_state'], 'unverified')
            for bad in ('unknown', 'fixture\n/model other', '/model other'):
                with self.assertRaises(ValueError):
                    self.journal.select_model(dict(payload, model=bad), [self.agent])
        self.assertEqual(self.dispatches, 1)

    def test_model_selection_busy_and_identity_guard(self):
        self.request['text'] = '/model fixture'
        payload = dict(request_id=self.request['request_id'], thread=self.agent['id'], model='fixture')
        with patch.object(server, 'model_catalog', return_value={'options': [{'model': 'fixture'}]}):
            self.current['agent_session']['value'] = str(uuid.uuid4())
            result = self.journal.select_model(payload, [self.agent])
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(self.dispatches, 0)

    def test_model_catalog_precedence_and_no_secret_leak(self):
        home = self.root / 'home'
        project = self.root / 'project'
        for directory in (home / '.claude', project / '.claude'):
            directory.mkdir(parents=True)
        (home / '.claude/settings.json').write_text(json.dumps({'env': {'API_KEY': 'do-not-expose'}, 'modelPicker': {'replaceBuiltInOptions': True, 'options': [{'model': 'fixture-a', 'label': 'Fixture A'}]}}))
        with patch.object(server.Path, 'home', return_value=home):
            result = server.model_catalog({'project': str(project)})
            self.assertEqual(result['options'][0]['model'], 'fixture-a')
            self.assertNotIn('do-not-expose', json.dumps(result))
            (project / '.claude/settings.local.json').write_text(json.dumps({'modelPicker': {'options': [{'model': 'fixture-b'}]}}))
            self.assertEqual(server.model_catalog({'project': str(project)})['options'][0]['model'], 'fixture-b')
            (project / '.claude/settings.local.json').write_text('{broken')
            self.assertEqual(server.model_catalog({'project': str(project)})['options'], [])

    def test_first_prompt_without_transcript(self):
        with patch.object(server, 'transcript', side_effect=ValueError('No transcript')), patch.object(server.Path, 'glob', return_value=iter([])):
            self.assertEqual(self.send()['state'], 'accepted')
            self.assertEqual(self.send()['state'], 'accepted')
        self.assertEqual(self.dispatches, 1)
        self.assertEqual(self.journal.status(self.agent['id'])['state'], 'accepted')

    def test_forbidden_input_and_private_state(self):
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.journal.path.stat().st_mode & 0o777, 0o600)
        for text in ('/clear extra', '\x1b[A', 'a' * 32769, ''):
            with self.assertRaises(ValueError):
                self.send(dict(self.request, text=text))
        self.assertEqual(self.dispatches, 0)


if __name__ == '__main__':
    unittest.main()
