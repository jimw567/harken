"""Synthetic hooks, temporary local sockets and fake HTTP server only."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('relay_fixture', Path(__file__).with_name('test_connectors.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server
relay = server.input_relay
SID = '10000000-0000-4000-8000-000000000001'
THREAD = 'a' * 64
AGENT = dict(id=THREAD, session=SID, server='example', pane='w1:p2', terminal='terminal',
             project='/workspace', cli='claude', status='blocked')
MODEL = dict(session_id=SID, transcript_path='/projects/example/' + SID + '.jsonl', cwd='/workspace',
             hook_event_name='PreModelSwitch', from_model='model-a', to_model='model-b', requested_model=None,
             source='command', context_tokens=1400, cache_ttl='5m', pricing='configured',
             estimated_cache_write_usd=0.4, prompt_cache_warm=True)
QUESTION = dict(header='Colors', question='Which colors?', multiSelect=True,
                options=[dict(label='Red', description='First'), dict(label='Blue', description='Second')])
ASK = dict(hook_event_name='PreToolUse', tool_name='AskUserQuestion', tool_input={'questions': [QUESTION]})
PERMISSION = dict(hook_event_name='PermissionRequest', tool_name='Bash', cwd='/workspace',
                  tool_input=dict(command='test -f sample', description='Check file'), permission_suggestions=['not forwarded'])
FORM = dict(hook_event_name='Elicitation', mcp_server_name='example', message='Select size',
            requested_schema=dict(type='object', required=['size'], properties={'size':dict(type='string', enum=['S', 'M'])}))


class Decisions(unittest.TestCase):
    def test_switch(self):
        self.assertEqual(relay.prompt(MODEL)['target'], 'model-b')
        for action, expected in [('switch', 'allow'), ('deny', 'deny')]:
            output = relay.decision(MODEL, {'action': action})['hookSpecificOutput']
            self.assertEqual(output['hookEventName'], 'PreModelSwitch')
            self.assertEqual(output['permissionDecision'], expected)
        for change in [dict(prompt_cache_warm=False), dict(prompt_cache_warm=1), dict(source='unknown'),
                       dict(context_tokens=True), dict(estimated_cache_write_usd=float('nan')),
                       dict(to_model='model-a'), dict(requested_model='another\ncommand'), dict(agent_id='child')]:
            with self.assertRaises(ValueError):
                relay.prompt(dict(MODEL, **change))

    def test_original_questions_and_exact_choices(self):
        second = dict(QUESTION, question='Which one?', multiSelect=False)
        ask = dict(ASK, tool_input={'questions':[QUESTION, second]})
        out = relay.decision(ask, dict(action='answer', choices=[[0, 1], [1]]))['hookSpecificOutput']
        self.assertEqual(out, dict(hookEventName='PreToolUse', permissionDecision='allow', updatedInput={
            'questions':[QUESTION, second], 'answers':{'Which colors?':'Red, Blue', 'Which one?':'Blue'}}))
        for choices in [[], [[0]], [[0], []], [[0, 0], [1]], [[1], [1, 0]], [[True], [0]], [[-1], [0]], [[0], [2]], [['Red'], [1]]]:
            with self.assertRaises(ValueError):
                relay.decision(ask, dict(action='answer', choices=choices))
        for rows in [[QUESTION, QUESTION], [dict(QUESTION, multiSelect=1)],
                     [dict(QUESTION, options=[QUESTION['options'][0]] * 2)],
                     [dict(QUESTION, options=[dict(QUESTION['options'][0], label='A,B'), QUESTION['options'][1]])]]:
            with self.assertRaises(ValueError):
                relay.prompt(dict(ASK, tool_input={'questions': rows}))

    def test_permission_is_one_shot(self):
        self.assertNotIn('permission_suggestions', relay.prompt(PERMISSION))
        for event in [PERMISSION, dict(PERMISSION, tool_name='Read', tool_input={'file_path':'/work/example'})]:
            out = relay.decision(event, dict(action='allow_once'))
            self.assertEqual(out, {'hookSpecificOutput':dict(hookEventName='PermissionRequest', decision={'behavior':'allow'})})
            self.assertEqual(relay.decision(event, dict(action='deny'))['hookSpecificOutput']['decision']['behavior'], 'deny')
        for args in [{'command':'first\nsecond'}, {'command':'hidden\x1b'}, {'command':'x', 'extra':True},
                     {'command':'x' * 4097}, {'command':'x', 'dangerouslyDisableSandbox':True}]:
            with self.assertRaises(ValueError):
                relay.prompt(dict(PERMISSION, tool_input=args))

    def test_constrained_form(self):
        out = relay.decision(FORM, dict(action='answer', choices=[[1]]))
        self.assertEqual(out, {'hookSpecificOutput':dict(hookEventName='Elicitation', action='accept', content={'size':'M'})})
        self.assertEqual(relay.decision(FORM, dict(action='deny'))['hookSpecificOutput']['action'], 'decline')

    def test_ambiguous_option_display(self):
        for labels in [['Keep files', 'Keep  files'], ['Caf\u00e9', 'Cafe\u0301']]:
            options = [dict(label=label, description='Choose') for label in labels]
            with self.assertRaises(ValueError):
                relay.prompt(dict(ASK, tool_input={'questions':[dict(QUESTION, options=options)]}))
            with self.assertRaises(ValueError):
                relay.prompt(dict(FORM, requested_schema=dict(FORM['requested_schema'],
                             properties={'size': dict(type='string', enum=labels)})))

    def test_no_other_actions(self):
        for event in [dict(FORM, mode='url'), dict(FORM, requested_schema={}), dict(PERMISSION, tool_name='Monitor'),
                      dict(ASK, tool_name='ExitPlanMode'), dict(ASK, tool_input={'questions':[QUESTION], 'answers':{}})]:
            with self.assertRaises(ValueError):
                relay.prompt(event)
        for event in [MODEL, ASK, PERMISSION, FORM]:
            self.assertEqual(relay.decision(event, {'action':'terminal'}), {})
            for answer in [dict(action='allow'), dict(action='deny', updatedPermissions=[]),
                           dict(action='terminal', extra=1), dict(action='allow_once', updatedInput={})]:
                with self.assertRaises(ValueError):
                    relay.decision(event, answer)

    def test_resolve_requires_current_authorized_native_identity(self):
        binding = dict(server='example', pane='w1:p2', pid=123, start=456)
        current = dict(agent='claude', terminal_id='terminal', pane_id='w1:p2', agent_session=dict(kind='id', value=SID))
        with patch.object(server, 'transcript', return_value=Path(MODEL['transcript_path'])), \
             patch.object(server.SubmissionJournal, 'process_generation', return_value='123:456'), \
             patch.object(server, 'run', return_value={'agent': current}):
            self.assertEqual(server.resolve_input(MODEL, binding, [AGENT]), AGENT)
            for agents in [[], [AGENT, AGENT], [dict(AGENT, cli='codex')], [dict(AGENT, read_only=True)],
                           [dict(AGENT, terminal='other')], [dict(AGENT, pane='other')]]:
                with self.assertRaises(ValueError):
                    server.resolve_input(MODEL, binding, agents)
            with self.assertRaises(ValueError):
                server.resolve_input(MODEL, dict(binding, start=457), [AGENT])
            current['agent_session']['value'] = 'replaced'
            with self.assertRaises(ValueError):
                server.resolve_input(MODEL, binding, [AGENT])


class Rendezvous(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.now = 100
        self.agent = AGENT.copy()
        self.binding = dict(pid=111, start=123)
        for mock in [patch.object(relay, 'clock', side_effect=lambda:self.now),
                     patch.object(relay.native, '_native_binding', side_effect=lambda *_: (self.binding.copy(), 100 * os.sysconf('SC_CLK_TCK')))]:
            mock.start()
            self.addCleanup(mock.stop)
        self.pool = ThreadPoolExecutor(max_workers=5)
        self.addCleanup(self.pool.shutdown)
        self.relay = relay.Relay(lambda *_: self.agent.copy())
        self.addCleanup(self.relay.close)
        self.relay.start(self.state)

    def wait(self, test):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            value = test()
            if value:
                return value
            time.sleep(.01)
        self.fail('Timed out waiting for synthetic socket')

    def begin(self, event=MODEL):
        future = self.pool.submit(relay.hook, event, self.state)
        key = self.wait(lambda: self.relay.waiting(THREAD))
        return future, key

    def test_racing_answers_no_replay(self):
        future, key = self.begin()
        read = self.relay.handle(THREAD, key)
        self.assertEqual(read['prompt']['previous'], 'model-a')
        self.assertNotIn('session_id', json.dumps(read))
        barrier = threading.Barrier(2)
        def send():
            barrier.wait(timeout=3)
            try:
                return self.relay.handle(THREAD, key, {'action':'switch'})['state']
            except ValueError:
                return 'rejected'
        jobs = [self.pool.submit(send) for _ in range(2)]
        self.assertCountEqual([j.result(4) for j in jobs], ['forwarded', 'rejected'])
        self.assertEqual(future.result(3)['hookSpecificOutput']['permissionDecision'], 'allow')
        self.assertIsNone(self.relay.waiting(THREAD))
        future, replacement = self.begin()
        self.assertNotEqual(replacement, key)
        for thread, rid in [(THREAD, key), ('b' * 64, replacement)]:
            with self.assertRaises(ValueError):
                self.relay.handle(thread, rid, {'action':'switch'})
        self.relay.handle(THREAD, replacement, {'action':'terminal'})
        self.assertEqual(future.result(3), {})

    def test_replacement_and_shutdown(self):
        future, key = self.begin()
        self.agent['terminal'] = 'new'
        with self.assertRaises(ValueError):
            self.relay.handle(THREAD, key, {'action':'switch'})
        self.assertEqual(future.result(3)['hookSpecificOutput']['permissionDecision'], 'deny')
        future, key = self.begin()
        self.binding['start'] += 1
        with self.assertRaises(ValueError):
            self.relay.handle(THREAD, key, {'action':'switch'})
        self.assertEqual(future.result(3)['hookSpecificOutput']['permissionDecision'], 'deny')
        future, key = self.begin()
        self.relay.close()
        self.assertEqual(future.result(3)['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_expiry(self):
        future, key = self.begin()
        self.now += relay.TTL
        with self.assertRaises(ValueError):
            self.relay.handle(THREAD, key, {'action':'switch'})
        self.assertEqual(future.result(3)['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_disconnect_and_overlap(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
            sock.settimeout(3)
            relay.endpoint(sock, self.state)
            sock.sendall(relay.packet(dict(event=MODEL, route={})))
            self.assertEqual(relay.receive(sock), {'waiting':True})
            key = self.relay.waiting(THREAD)
            with self.assertRaises(ValueError):
                relay.hook(MODEL, self.state)
        self.wait(lambda: not self.relay.waiting(THREAD))
        with self.assertRaises(ValueError):
            self.relay.handle(THREAD, key, {'action':'switch'})

    def test_private_endpoint_rejects_untrusted_state(self):
        self.state.chmod(0o755)
        with self.assertRaises(ValueError):
            relay.hook(MODEL, self.state)
        self.state.chmod(0o700)
        self.relay.close()
        path = self.state / relay.NAME
        path.unlink()
        path.write_text('keep')
        with self.assertRaises(ValueError):
            self.relay.start(self.state)
        self.assertEqual(path.read_text(), 'keep')

    def test_http_controls(self):
        fx = fixture.ConnectorTests('runTest')
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        with patch.object(server.input_relay, 'Relay', return_value=self.relay), patch.object(self.relay, 'close'), \
             patch.object(server, 'claude_integration_installed', return_value=True):
            handler = fx.handler(configured=False)
        future, key = self.begin(ASK)
        path = '/api/input?thread=' + THREAD
        payload = dict(thread=THREAD, request_id=key, action='answer', choices=[[1]])
        with patch.object(server, 'discover', return_value=[AGENT]), patch.object(server, 'run', side_effect=AssertionError('No CLI')):
            listing = fx.request(handler, '/api/threads')[1]
            self.assertEqual(listing['threads'][0]['pending_input'], key)
            self.assertNotIn('Which colors', json.dumps(listing))
            self.assertEqual(fx.request(handler, path, authorized=False)[0], 401)
            self.assertEqual(fx.request(handler, path + '&thread=' + THREAD)[0], 400)
            self.assertEqual(fx.request(handler, path)[1]['input']['request_id'], key)
            self.assertEqual(fx.post(handler, '/api/input', payload, authorized=False)[0], 401)
            for headers, status in [({'Origin':'http://foreign.example'},403), ({'X-Harken-UI-Bundle':'0'*64},409),
                                    ({'Origin':'http://localhost:4317'},400)]:
                self.assertEqual(fx.post(handler, '/api/input', payload, headers=headers)[0], status)
            for bad in [dict(payload, updatedInput={}), dict(payload, action='switch'), dict(payload, thread='b'*64)]:
                self.assertEqual(fx.post(handler, '/api/input', bad)[0], 409)
            for route in ['send','interrupt','model']:
                self.assertEqual(fx.post(handler, '/api/' + route, {'thread': THREAD})[1]['error'], 'Waiting for input')
            self.assertEqual(fx.post(handler, '/api/input', payload)[0], 200)
            self.assertEqual(fx.post(handler, '/api/input', payload)[0], 409)
            self.assertEqual(future.result(3)['hookSpecificOutput']['updatedInput']['answers'], {'Which colors?':'Blue'})
            self.assertIsNone(fx.request(handler, path)[1]['input'])
