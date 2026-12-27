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
