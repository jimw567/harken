"""Synthetic completed-response parsing and optional native snapshot HTTP reads."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('status_http_fixture', Path(__file__).with_name('test_thread_registry.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


class ResponseStatusHTTPTests(unittest.TestCase):
    def test_final_saved_prose_only_never_user_tools_partial_or_synthetic(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.jsonl'
            records = []
            parent = None
            for index, (role, stop, model, content) in enumerate([
                ('user', None, None, 'User text'),
                ('assistant', 'tool_use', 'model-one', [{'type':'text','text':'Intermediate'}, {'type':'tool_use','id':'tool','name':'Read','input':{}}]),
                ('assistant', None, 'model-one', [{'type':'text','text':'Partial'}]),
                ('assistant', 'end_turn', 'model-one', [{'type':'text','text':'Final answer'}]),
                ('assistant', 'end_turn', '<synthetic>', [{'type':'text','text':'Synthetic answer'}]),
            ]):
                uid = f'row-{index}'
                records.append(dict(uuid=uid, parentUuid=parent, type=role, message=dict(content=content, stop_reason=stop, model=model)))
                parent = uid
            path.write_text(''.join(json.dumps(row)+'\n' for row in records))
            messages = server.recent(path)['messages']
            self.assertNotIn('response_status', messages[0])
            self.assertNotIn('response_status', messages[1])
            self.assertNotIn('response_status', messages[2])
            self.assertEqual(messages[3]['response_status'], {'model':'model-one'})
            self.assertEqual(messages[4]['response_status'], {})
            self.assertNotIn('stop_reason', messages[3])
            baseline = dict(messages[3])
            enriched = dict(baseline, response_status={'model':'Display model','session_cost_usd':1.2})
            self.assertEqual(server.response_fingerprint({'messages':[baseline]}), server.response_fingerprint({'messages':[enriched]}))

    def test_proceed_consumption_invalidates_cached_messages_without_echo(self):
        self.check_offer_consumption('Next: Inspect the example.', 'proceed_id',
                                     'Proceed with the suggested next step in your preceding response.')

    def test_restart_consumption_invalidates_cached_messages_without_echo(self):
        self.check_offer_consumption(server.RESTART_LINE, 'restart_id', server.RESTART_TEXT)

    def test_raise_pr_consumption_invalidates_cached_messages_without_echo(self):
        scope = 'PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main'
        self.check_offer_consumption(scope + '\n\n' + server.RAISE_PR_LINE, 'raise_pr_id', 'raise PR')

    def check_offer_consumption(self, answer, field, prompt):
        agent = fixture.agent()
        if field == 'restart_id':
            agent['project'] = str(server.ROOT)
        sid = agent['session']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/(sid+'.jsonl')
            rows = [dict(uuid='u', type='user', message={'content':'Question'}),
                    dict(uuid='a', parentUuid='u', type='assistant', sessionId=sid,
                         message=dict(stop_reason='end_turn', content=[dict(type='text', text=answer)])),
                    dict(uuid='s', parentUuid='a', type='system', subtype='stop_hook_summary', preventedContinuation=False)]
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            current = dict(agent='claude', pane_id=agent['pane'], terminal_id=agent['terminal'], cwd=agent['project'],
                           agent_session=dict(kind='id', value=sid), agent_status='idle')
            with patch.object(server.Path, 'glob', return_value=[path]), patch.object(server, 'transcript', return_value=path), \
                 patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), patch.object(server,'run', return_value={'agent':current}) as run, \
                 fixture.running_server(root/'state', [agent], discover_all=True) as request:
                route = '/api/messages?thread='+agent['id']
                code, before = request(route)
                self.assertEqual(code, 200)
                self.assertEqual(set(before) & {'proceed_id', 'restart_id', 'raise_pr_id'}, {field})
                payload = dict(thread=agent['id'], request_id=before[field], text=prompt)
                cached = route+'&revision='+before['revision']
                self.assertTrue(request(cached)[1]['unchanged'])
                for _ in range(2):
                    code, result = request('/api/send', method='POST', payload=payload)
                    self.assertEqual(code, 200)
                    self.assertEqual(result['submission']['state'], 'accepted')
                self.assertEqual(sum('prompt' in call.args for call in run.call_args_list), 1)
                code, after = request(cached)
                self.assertEqual(code, 200)
                self.assertFalse(set(after) & {'proceed_id', 'restart_id', 'raise_pr_id'})
                self.assertEqual(before['messages'], after['messages'])

    def test_proceed_compacted_answer_survives_idle_recap_not_new_input(self):
        self.check_compacted_answer([])

    def test_proceed_large_skill_turn_survives_idle_recap_not_new_input(self):
        # Both calls are launched before either result. The first result and
        # companion are on a sibling branch, not in the later call's ancestry.
        calls, replies = [], []
        for i, parent in [('1', 'q'), ('2', 'call1')]:
            calls.append(dict(uuid='call'+i, type='assistant', parentUuid=parent,
                              message=dict(role='assistant', stop_reason='tool_use',
                                           content=[dict(type='tool_use', name='Skill', id=i)])))
            replies.append(dict(uuid='result'+i, type='user', parentUuid='call'+i, promptId='turn',
                                sourceToolAssistantUUID='call'+i, message=dict(role='user',
                                content=[dict(type='tool_result', tool_use_id=i)])))
            replies.append(dict(uuid='note'+i, type='user', parentUuid='result'+i, promptId='turn',
                                isMeta=True, turnCompanion=True, sourceToolUseID=i,
                                message=dict(role='user', content='Private text')))
        replies.append(dict(replies[-1], uuid='extra', parentUuid='note2',
                            message=dict(role='user', content=[dict(type='text', text='Private instructions')])))
        # Cut the normal tail inside a record before the compaction boundary.
        padding = dict(type='attachment', uuid='large', parentUuid='extra', content='x'*(2*1024*1024))
        self.check_compacted_answer(calls + replies + [padding])

    def check_compacted_answer(self, before_boundary):
        agent = fixture.agent()
        sid = agent['session']
        human = dict(promptId='turn', turnPromptId='turn', turnOrigin='human')
        rows = [dict(uuid='q', type='user', message={'content':'Private question'}, **human),
                *before_boundary,
                dict(uuid='b', type='system', subtype='compact_boundary', parentUuid=None,
                     compactMetadata={'trigger':'auto','preservedSegment':{'anchorUuid':'s'}}),
                dict(uuid='file', type='attachment', parentUuid='b'),
                dict(uuid='s', type='user', parentUuid='file', isCompactSummary=True,
                     summarizedTurnPromptUuids=['q'], message={'content':'Private summary'}, **human),
                dict(uuid='a', type='assistant', parentUuid='s',
                     message=dict(stop_reason='end_turn', content=[dict(type='text', text='Next: Inspect the example.')])),
                dict(uuid='d', type='system', subtype='turn_duration', parentUuid='a')]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/(sid+'.jsonl')
            def append(*records):
                with path.open('a') as stream:
                    for row in records:
                        stream.write(json.dumps(dict(row, sessionId=sid))+'\n')
            append(*rows)
            current = dict(agent='claude', pane_id=agent['pane'], terminal_id=agent['terminal'], cwd=agent['project'],
                           agent_session=dict(kind='id', value=sid), agent_status='idle')
            with patch.object(server.Path, 'glob', return_value=[path]), patch.object(server, 'transcript', return_value=path), \
                 patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), patch.object(server,'run', return_value={'agent':current}) as run, \
                 fixture.running_server(root/'state', [agent], discover_all=True) as request:
                route = '/api/messages?thread='+agent['id']
                before = request(route)[1]
                self.assertNotIn('compacted_prompt_id', before)
                self.assertEqual(before['final_response'], 'a')
                self.assertEqual([m['id'] for m in before['messages']], ['a'])
                append(dict(uuid='idle', type='system', subtype='away_summary', parentUuid='d',
                            isMeta=False, content='Private idle summary'))
                after = request(route+'&revision='+before['revision'])[1]
                self.assertEqual(after['proceed_id'], before['proceed_id'])
                self.assertEqual(after['messages'], before['messages'])
                self.assertNotIn('Private', json.dumps(after))
                append(dict(uuid='hidden', parentUuid='idle', type='user', isMeta=True, message={'content':'Private input'}))
                self.assertNotIn('proceed_id', request(route+'&revision='+after['revision'])[1])
                payload = dict(thread=agent['id'], request_id=before['proceed_id'], text=server.PROCEED_TEXT)
                result = request('/api/send', method='POST', payload=payload)[1]
                self.assertEqual(result['submission']['state'], 'rejected')
                self.assertFalse(any('prompt' in call.args for call in run.call_args_list))

    def test_new_snapshot_invalidates_revision_without_transcript_edit_and_is_immutable(self):
        agent = fixture.agent()
        sid = agent['session']
        prompt = '00000000-0000-4000-8000-999999999999'
        answer_id = '00000000-0000-4000-8000-888888888888'
        usage = dict(input_tokens=12, output_tokens=5, cache_creation_input_tokens=30, cache_read_input_tokens=40)
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as directory, patch.dict(server.os.environ, {'CLAUDE_CONFIG_DIR': str(Path(directory)/'native-alias')}):
            root = Path(directory)
            physical = root/'native'
            project = physical/'projects'/'fixture'
            project.mkdir(parents=True)
            config = root/'native-alias'
            config.symlink_to(physical, target_is_directory=True)
            path = config/'projects'/'fixture'/(sid+'.jsonl')
            records = [dict(uuid=prompt, parentUuid=None, type='user', sessionId=sid, promptId=prompt, timestamp=stamp, message={'content':'Question'}),
                       dict(uuid=answer_id, parentUuid=prompt, type='assistant', sessionId=sid, timestamp=stamp,
                            message=dict(id='msg_final', model='model-one', stop_reason='end_turn', usage=usage, content=[{'type':'text','text':'Final saved answer'}]))]
            # Real CLI appends known linked stop-hook/duration records after the answer.
            stop_id = '00000000-0000-4000-8000-777777777777'
            records.extend([dict(uuid=stop_id, parentUuid=answer_id, sessionId=sid, type='system',
                                 subtype='stop_hook_summary', preventedContinuation=False),
                            dict(uuid='00000000-0000-4000-8000-666666666666', parentUuid=stop_id,
                                 sessionId=sid, type='system', subtype='turn_duration', isMeta=True)])
            path.write_text(''.join(json.dumps(row)+'\n' for row in records))
            path.chmod(0o600)
            state = root/'state'
            payload = dict(session_id=sid, prompt_id=prompt, transcript_path=str(path), version='2.1.354',
                           model={'id':'model-one','display_name':'Recorded model'}, context_window={'used_percentage':42,'current_usage':usage},
                           cost={'total_cost_usd':1.23}, prompt_cache={'warm':True,'caching_observed':True})
            with patch.object(server.Path, 'glob', return_value=[path]), patch.object(server, 'transcript', return_value=path), \
                 patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), fixture.running_server(state, [agent], discover_all=True) as request:
                self.assertEqual(request()[0], 200)
                route = '/api/messages?thread='+agent['id']
                code, before = request(route)
                self.assertEqual(code, 200)
                revision = before['revision']
                self.assertEqual(before['messages'][-1]['response_status'], {'model':'model-one','context_input_tokens':82})
                self.assertTrue(request(route+'&revision='+revision)[1]['unchanged'])
                source_bytes = path.read_bytes()
                self.assertTrue(server.response_status.capture(payload, state, config_dir=config))
                self.assertEqual(path.read_bytes(), source_bytes)
                code, enriched = request(route+'&revision='+revision)
                self.assertEqual(code, 200)
                self.assertNotIn('unchanged', enriched)
                self.assertNotEqual(enriched['revision'], revision)
                fields = enriched['messages'][-1]['response_status']
                self.assertEqual(fields, {'model':'Recorded model','context_used_percentage':42,'context_input_tokens':82,'session_cost_usd':1.23,'cache_state':'warm'})
                self.assertEqual(before['response_token'], enriched['response_token'])
                self.assertEqual(before['messages'][-1]['text'], enriched['messages'][-1]['text'])
                payload['cost']['total_cost_usd'] = 9.99
                payload['prompt_cache']['warm'] = False
                server.response_status.capture(payload, state, config_dir=config)
                self.assertTrue(request(route+'&revision='+enriched['revision'])[1]['unchanged'])
                self.assertEqual(request(route)[1]['messages'][-1]['response_status'], fields)
                for private in ('session_id','prompt_id','transcript_path','current_usage','sampled_at'):
                    self.assertNotIn(private, json.dumps(fields))
            with patch.object(server.Path, 'glob', return_value=[path]), patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), \
                 fixture.running_server(state, [agent], discover_all=True) as request:
                self.assertEqual(request(route)[1]['messages'][-1]['response_status'], fields)


if __name__ == '__main__':
    unittest.main()
