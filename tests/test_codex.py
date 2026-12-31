"""Codex discovery, durable input and HTTP previews; synthetic processes/media only."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('codex_server_test', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
adapter = server.codex_adapter


def codex_agent():
    return dict(id='c' * 64, cli='codex', session='codex:123:456', server='fixture', pane='w1:p1',
                terminal='term-fixture', project='/fixture', title='Codex fixture', status='idle', read_only=True)


class CodexAdapterTests(unittest.TestCase):
    def setUp(self):
        self.agent = codex_agent()
        self.current = dict(agent='codex', pane_id=self.agent['pane'], terminal_id=self.agent['terminal'], cwd='/fixture')

    def query(self, *args):
        if 'process-info' in args:
            return {'process_info': {'pane_id':self.agent['pane'], 'foreground_processes':[{'name':'codex','pid':123}]}}
        return {'agent':self.current}

    def test_process_identity_checks_same_user_executable_starttime_and_liveness(self):
        import os
        fields = ['S'] + ['0'] * 18 + ['456']
        root = MagicMock()
        root.stat.return_value.st_uid = os.getuid()
        stat_file = MagicMock()
        stat_file.read_text.return_value = '123 (codex process) ' + ' '.join(fields)
        exe_file = MagicMock()
        exe_file.readlink.return_value = Path('/fixture/bin/codex')
        root.__truediv__.side_effect = lambda name: stat_file if name == 'stat' else exe_file
        with patch.object(adapter, 'Path') as paths:
            paths.return_value.__truediv__.return_value = root
            self.assertEqual(adapter.process_identity(123), '123:456')
            root.stat.return_value.st_uid = os.getuid() + 1
            with self.assertRaises(ValueError): adapter.process_identity(123)
            root.stat.return_value.st_uid = os.getuid()
            exe_file.readlink.return_value = Path('/fixture/bin/other')
            with self.assertRaises(ValueError): adapter.process_identity(123)
            exe_file.readlink.return_value = Path('/fixture/bin/codex')
            stat_file.read_text.return_value = '123 (codex) ' + ' '.join(['Z'] + fields[1:])
            with self.assertRaises(ValueError): adapter.process_identity(123)
        for invalid in [True, 0, -1, '123']:
            with self.subTest(pid=invalid), self.assertRaises(ValueError): adapter.process_identity(invalid)

    def test_binding_is_process_not_title_cwd_or_latest_saved_file(self):
        with patch.object(adapter, 'process_identity', return_value='123:456'):
            self.assertEqual(adapter.binding(self.query, 'fixture', 'w1:p1', 'term-fixture')[0], self.agent['session'])
            self.current['terminal_id'] = 'replacement'
            with self.assertRaises(ValueError): adapter.binding(self.query, 'fixture', 'w1:p1', 'term-fixture')
        def ambiguous(*args):
            return {'agent':self.current} if 'process-info' not in args else {'process_info':{'pane_id':'w1:p1','foreground_processes':[{'name':'codex','pid':123},{'name':'codex','pid':124}]}}
        self.current['terminal_id']='term-fixture'
        with self.assertRaises(ValueError): adapter.binding(ambiguous,'fixture','w1:p1','term-fixture')

    def test_preview_pins_identity_before_and_after_and_never_sends_input(self):
        result=SimpleNamespace(returncode=0, stdout=b'Fixture output\n')
        with patch.object(adapter,'process_identity',return_value='123:456'), patch.object(adapter.subprocess,'run',return_value=result) as read:
            self.assertEqual(adapter.preview(self.query,self.agent),('Fixture output\n',False))
            args=read.call_args.args[0]
            self.assertEqual(args,['herdr','--session','fixture','agent','read','w1:p1','--source','visible','--lines','160','--format','text'])
        with patch.object(adapter,'process_identity',side_effect=['123:456','123:789']), patch.object(adapter.subprocess,'run',return_value=result):
            with self.assertRaises(ValueError): adapter.preview(self.query,self.agent)
        result.stdout=b'prefix\n'+b'x'*(adapter.MAX_PREVIEW_BYTES+1)+b'\ntail\n'
        with patch.object(adapter,'process_identity',return_value='123:456'), patch.object(adapter.subprocess,'run',return_value=result):
            text,bounded=adapter.preview(self.query,self.agent)
            self.assertTrue(bounded);self.assertLessEqual(len(text.encode()),adapter.MAX_PREVIEW_BYTES)
            self.assertTrue(text.endswith('tail\n'))

    def test_visible_preview_works_while_blocked_or_status_changes_without_scroll(self):
        calls=[]
        def terminal_read(args, **kwargs):
            calls.append(args)
            if args[args.index('--source')+1] != 'visible':
                return SimpleNamespace(returncode=1,stdout=b'',stderr=b'agent_not_idle')
            return SimpleNamespace(returncode=0,stdout=b'Would you like to run this command?\n')
        with patch.object(adapter,'process_identity',return_value='123:456'),patch.object(adapter.subprocess,'run',side_effect=terminal_read):
            for status in ['idle','working','blocked','unknown']:
                self.current['agent_status']=status
                self.assertIn('Would you like',adapter.preview(self.query,self.agent)[0])
            self.assertEqual(len(calls),4)
            self.assertTrue(all(args[args.index('--source')+1]=='visible' for args in calls))
        self.current['agent_status']='idle'
        count=0
        def changing(*args):
            nonlocal count
            result=self.query(*args)
            if 'process-info' not in args:
                count+=1
                return {'agent':dict(self.current,agent_status='idle' if count==1 else 'blocked')}
            return result
        with patch.object(adapter,'process_identity',return_value='123:456'),patch.object(adapter.subprocess,'run',side_effect=terminal_read):
            self.assertIn('Would you like',adapter.preview(changing,self.agent)[0])

    def test_discovery_accepts_missing_conversation_id_but_requires_exact_live_binding(self):
        listed={'agent':'codex','pane_id':'w1:p1','terminal_id':'term-fixture','cwd':'/fixture','terminal_title_stripped':'not identity'}
        listing=SimpleNamespace(returncode=0,stdout='name status\nfixture running\n')
        def query(*args):
            return {'agents':[listed]} if 'list' in args else self.query(*args)
        with patch.object(server.subprocess,'run',return_value=listing),patch.object(server,'run',side_effect=query),patch.object(adapter,'process_identity',return_value='123:456'):
            rows=server.discover()
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['cli'],'codex');self.assertFalse(rows[0]['read_only'])
        self.assertEqual(rows[0]['capabilities'],adapter.CAPABILITIES);self.assertTrue(rows.complete)
        with patch.object(server.subprocess,'run',return_value=listing),patch.object(server,'run',side_effect=query),patch.object(adapter,'process_identity',side_effect=ValueError('unbound')):
            rows=server.discover()
        self.assertEqual(rows,[]);self.assertFalse(rows.complete)

    def test_saved_history_models_and_mutations_are_not_claude_fallbacks(self):
        with patch.object(Path,'home',side_effect=AssertionError('Do not scan Claude settings/history')):
            self.assertEqual(server.model_catalog(self.agent)['options'],[])
            with self.assertRaises(ValueError): server.transcript(self.agent)
        with tempfile.TemporaryDirectory() as directory, patch.object(server,'run',side_effect=AssertionError('No terminal mutation')):
            journal=server.SubmissionJournal(Path(directory)/'state')
            payload={'thread':self.agent['id'],'request_id':str(uuid.uuid4()),'text':'Never send this'}
            self.assertEqual(journal.send(payload,[self.agent])['state'],'rejected')
            self.agent['status']='working'
            self.assertEqual(journal.interrupt({'thread':self.agent['id'],'request_id':str(uuid.uuid4())},[self.agent])['interrupt']['state'],'rejected')


class CodexResponseIndexTests(unittest.TestCase):
    def setUp(self):
        self.agent = codex_agent()
        self.agent.update(conversation='11111111-1111-4111-8111-111111111111', codex_home='/fixture/codex',
                          capabilities={**adapter.CAPABILITIES, 'structured_messages': True})
        self.path = MagicMock(spec=Path)
        self.path.__str__.return_value = '/fixture/codex/rollout.jsonl'
        self.info = dict(st_dev=1, st_ino=2, st_size=100, st_mtime_ns=3, st_ctime_ns=4)
        self.path.stat.return_value = SimpleNamespace(**self.info)
        self.data = {'messages': [{'id': 'codex-answer', 'role': 'assistant', 'text': 'Fixture answer',
                                   'timestamp': '2026-12-20T20:00:01Z'}]}
        self.clock = self.mock(server.time, 'monotonic', return_value=100)
        self.transcript = self.mock(server, 'transcript', return_value=self.path)
        self.recent = self.mock(adapter, 'recent', return_value=self.data)
        self.claude_recent = self.mock(server, 'recent', return_value=self.data)
        self.index = server.ResponseIndex()
        self.expected = {self.agent['id']: server.response_fingerprint(self.data)}

    def mock(self, target, name, **kwargs):
        mocker = patch.object(target, name, **kwargs)
        self.addCleanup(mocker.stop)
        return mocker.start()

    def test_three_second_polls_reuse_verification_until_fixed_fifteen_second_expiry(self):
        expected = (self.expected, {self.agent['id']: server.response_timestamp(self.data)})
        self.assertEqual(self.index.scan([self.agent], include_times=True), expected)
        for elapsed in (3, 6, 9, 12):
            self.clock.return_value = 100 + elapsed
            self.assertEqual(self.index.scan([self.agent], include_times=True), expected)
            self.assertEqual(self.transcript.call_count, 1)
            self.assertEqual(self.index.codex_paths[self.agent['id']][1], 100, 'Hits never renew verification')
        self.clock.return_value = 115
        self.assertEqual(self.index.scan([self.agent], include_times=True), expected)
        self.assertEqual(self.transcript.call_count, 2)
        self.assertEqual(self.index.codex_paths[self.agent['id']][1], 115)
        self.recent.assert_called_once()  # The verified file itself is unchanged.
        self.clock.return_value = 129
        self.index.scan([self.agent])
        self.assertEqual(self.transcript.call_count, 2)
        self.clock.return_value = 130
        self.index.scan([self.agent])
        self.assertEqual(self.transcript.call_count, 3)

    def test_each_full_binding_field_invalidates_even_with_identical_file_stat(self):
        for field in ('id', 'cli', 'server', 'pane', 'terminal', 'session', 'project', 'conversation', 'codex_home'):
            with self.subTest(field=field):
                index = server.ResponseIndex()
                self.transcript.reset_mock()
                self.recent.reset_mock()
                self.claude_recent.reset_mock()
                self.assertEqual(index.scan([self.agent]), self.expected)
                changed = dict(self.agent, **{field: 'claude' if field == 'cli' else self.agent[field] + '-changed'})
                self.assertEqual(index.scan([changed]), {changed['id']: self.expected[self.agent['id']]})
                self.assertEqual(self.transcript.call_count, 2)
                self.assertEqual(self.recent.call_count + self.claude_recent.call_count, 2)
                self.assertEqual(index.scan([self.agent]), self.expected)
                self.assertEqual(self.transcript.call_count, 3)

    def test_each_rollout_stat_field_invalidates_before_expiry(self):
        for field in self.info:
            with self.subTest(field=field):
                index = server.ResponseIndex()
                self.path.stat.return_value = SimpleNamespace(**self.info)
                self.transcript.reset_mock()
                self.recent.reset_mock()
                self.assertEqual(index.scan([self.agent]), self.expected)
                self.path.stat.return_value = SimpleNamespace(**{**self.info, field: self.info[field] + 1})
                self.assertEqual(index.scan([self.agent]), self.expected)
                self.assertEqual(self.transcript.call_count, 2)
                self.assertEqual(self.recent.call_count, 2)

    def test_reverified_path_change_invalidates_summary_with_identical_stat(self):
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        replacement = MagicMock(spec=Path)
        replacement.__str__.return_value = '/fixture/codex/moved-rollout.jsonl'
        replacement.stat.return_value = SimpleNamespace(**self.info)
        self.transcript.return_value = replacement
        self.clock.return_value = 115
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        self.assertEqual(self.transcript.call_count, 2)
        self.assertEqual(self.recent.call_count, 2)
        self.assertIs(self.recent.call_args.args[0], replacement)

    def test_removal_and_structured_capability_loss_drop_cached_evidence(self):
        for remaining in ([], [dict(self.agent, capabilities=dict(adapter.CAPABILITIES))]):
            with self.subTest(remaining=remaining):
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                before = self.transcript.call_count
                self.assertEqual(self.index.scan(remaining), {})
                self.assertEqual(self.index.cache, {})
                self.assertEqual(self.index.codex_paths, {})
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                self.assertEqual(self.transcript.call_count, before + 1)

    def test_clock_rollback_requires_new_verification(self):
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        self.clock.return_value = 103
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        self.clock.return_value = 99
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        self.assertEqual(self.transcript.call_count, 2)
        self.assertEqual(self.index.codex_paths[self.agent['id']][1], 99)

    def test_verification_errors_drop_both_caches_and_require_retry(self):
        errors = (OSError('unavailable'), ValueError('changed'), KeyError('binding'), RuntimeError('failed'),
                  subprocess.TimeoutExpired('fixture', 1))
        for error in errors:
            with self.subTest(error=error):
                self.index = server.ResponseIndex()
                self.clock.return_value = 100
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                self.clock.return_value = 115
                self.transcript.side_effect = error
                self.assertEqual(self.index.scan([self.agent]), {})
                self.assertEqual(self.index.cache, {})
                self.assertEqual(self.index.codex_paths, {})
                before = self.transcript.call_count
                self.transcript.side_effect = None
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                self.assertEqual(self.transcript.call_count, before + 1)

    def test_cached_path_stat_and_recent_read_errors_drop_evidence(self):
        for stage in ('stat', 'recent'):
            with self.subTest(stage=stage):
                self.index = server.ResponseIndex()
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                if stage == 'stat':
                    self.path.stat.side_effect = FileNotFoundError('removed')
                else:
                    self.path.stat.return_value = SimpleNamespace(**{**self.info, 'st_size': 101})
                    self.recent.side_effect = ValueError('unreadable history')
                self.assertEqual(self.index.scan([self.agent]), {})
                self.assertEqual(self.index.cache, {})
                self.assertEqual(self.index.codex_paths, {})
                self.path.stat.side_effect = None
                self.path.stat.return_value = SimpleNamespace(**self.info)
                self.recent.side_effect = None
                before = self.transcript.call_count
                self.assertEqual(self.index.scan([self.agent]), self.expected)
                self.assertEqual(self.transcript.call_count, before + 1)

    def test_stat_change_during_read_is_not_retained(self):
        self.path.stat.side_effect = [SimpleNamespace(**self.info),
                                     SimpleNamespace(**{**self.info, 'st_size': 101})]
        self.assertEqual(self.index.scan([self.agent]), {})
        self.assertEqual(self.index.cache, {})
        self.assertEqual(self.index.codex_paths, {})
        self.path.stat.side_effect = None
        self.assertEqual(self.index.scan([self.agent]), self.expected)
        self.assertEqual(self.transcript.call_count, 2)


class CodexSendTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent=codex_agent();self.agent.update(codex_send=True,read_only=False,capabilities=dict(adapter.CAPABILITIES))
        self.current=dict(agent='codex',pane_id='w1:p1',terminal_id='term-fixture',cwd='/fixture',agent_status='idle')
        self.dispatches=[];self.fail=False;self.started=[]

    def query(self,*args):
        if 'prompt' in args:
            with self.journal.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0],'unknown','Intent committed before dispatch')
            self.dispatches.append(args)
            if self.fail:raise subprocess.TimeoutExpired('fixture',8)
            return {}
        if 'process-info' in args:return {'process_info':{'pane_id':'w1:p1','foreground_processes':[{'name':'codex','pid':123}]}}
        return {'agent':self.current}

    def send(self,text='Hello Codex',rid=None):
        payload={'thread':self.agent['id'],'request_id':rid or str(uuid.uuid4()),'text':text}
        with patch.object(server,'run',side_effect=self.query),patch.object(adapter,'process_identity',return_value='123:456'):
            return self.journal.send(payload,[self.agent])

    def test_idle_text_committed_once_and_no_transcript_observation_claimed(self):
        rid=str(uuid.uuid4());result=self.send(rid=rid)
        self.assertEqual(result['state'],'accepted');self.assertIsNone(result['observed_uuid'])
        self.assertIn('not confirmed',result['detail'])
        self.assertEqual(self.send(rid=rid)['state'],'accepted');self.assertEqual(len(self.dispatches),1)
        self.assertEqual(self.dispatches[0],('--session','fixture','agent','prompt','w1:p1','Hello Codex'))
        self.journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.assertEqual(self.journal.status(self.agent['id'],self.agent['session'])['state'],'accepted')
        self.assertEqual(self.send(rid=rid)['state'],'accepted');self.assertEqual(len(self.dispatches),1)

    def test_busy_command_identity_change_and_unconfirmed_outcome_never_resend(self):
        for status in ['working','running','blocked','unknown']:
            self.agent['status']=status;self.current['agent_status']=status
            self.assertEqual(self.send()['state'],'rejected')
        self.agent['status']=self.current['agent_status']='idle'
        for command in ['/cost','/context','/clear','/compact','/rename name','!printf test','  ! printf test']:
            self.assertEqual(self.send(command)['state'],'rejected')
        self.current['terminal_id']='replacement';self.assertEqual(self.send()['state'],'rejected')
        self.current['terminal_id']='term-fixture';self.current['agent_status']='working';self.assertEqual(self.send()['state'],'rejected')
        self.current['agent_status']='idle';self.current['cwd']='/replacement';self.assertEqual(self.send()['state'],'rejected')
        self.current['cwd']='/fixture'
        with patch.object(server,'run',side_effect=self.query),patch.object(adapter,'process_identity',return_value='123:456'):
            self.assertEqual(self.journal.send(dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='Ambiguous'),[self.agent,dict(self.agent,id='d'*64)])['state'],'rejected')
        self.assertEqual(self.dispatches,[])
        self.current['agent_status']='idle';self.fail=True;rid=str(uuid.uuid4())
        self.assertEqual(self.send(rid=rid)['state'],'unknown')
        self.assertEqual(self.send(rid=rid)['state'],'unknown');self.assertEqual(len(self.dispatches),1)
        self.fail=False
        self.assertEqual(self.send()['state'],'rejected','Unknown earlier delivery blocks new input')
        with self.journal.connect() as db:db.execute('UPDATE requests SET created_at=?',(server.time.time()-31,))
        self.assertEqual(self.send()['state'],'accepted');self.assertEqual(len(self.dispatches),2)
        self.assertEqual(self.send(rid=rid)['state'],'discarded');self.assertEqual(len(self.dispatches),2)


    def test_screenshot_reference_same_process_and_duplicate_protection(self):
        import base64
        from PIL import Image
        image=io.BytesIO();Image.new('RGB',(8,8),'red').save(image,format='PNG')
        upload=dict(thread=self.agent['id'],upload_id=str(uuid.uuid4()),mime='image/png',data_base64=base64.b64encode(image.getvalue()).decode())
        uid=self.journal.attachments.upload(upload,[self.agent])['attachment_id']
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='Inspect this image',attachment_ids=[uid])
        with patch.object(server,'run',side_effect=self.query),patch.object(adapter,'process_identity',return_value='123:456'):
            self.assertEqual(self.journal.send(payload,[self.agent])['state'],'accepted')
            self.assertEqual(self.journal.send(payload,[self.agent])['state'],'accepted')
        self.assertEqual(len(self.dispatches),1)
        self.assertIn(str(self.journal.path.parent/'attachments'),self.dispatches[0][-1])
        self.assertIn('not a native image attachment',self.dispatches[0][-1])
        with self.assertRaises(ValueError):
            self.journal.attachments.prompt(self.agent['id'],'Inspect',[uid],[dict(self.agent,session='replacement')])
        with self.assertRaises(ValueError):
            self.journal.attachments.upload(dict(upload,upload_id=str(uuid.uuid4())),[dict(self.agent,capabilities={})])
        with patch.object(server,'run',side_effect=self.query),patch.object(adapter,'process_identity',return_value='123:789'):
            self.assertEqual(self.journal.send(dict(payload,request_id=str(uuid.uuid4())),[self.agent])['state'],'rejected')
        self.assertEqual(len(self.dispatches),1)


class CodexStructuredTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)/'codex';self.directory=self.home/'sessions/2026/12/20';self.directory.mkdir(parents=True)
        self.sid=str(uuid.uuid4());self.path=self.directory/('rollout-fixture-'+self.sid+'.jsonl')
        self.agent=codex_agent();self.agent.update(conversation=self.sid,codex_home=str(self.home),read_only=False,codex_send=True,
            capabilities={**adapter.CAPABILITIES,'structured_messages':True})
        self.current=dict(agent='codex',pane_id='w1:p1',terminal_id='term-fixture',cwd='/fixture',agent_status='idle',
            agent_session=dict(agent='codex',kind='id',source='herdr:codex',value=self.sid))
        self.write(dict(type='session_meta',payload={'id':self.sid}))
        info=self.path.stat();self.current['_codex_rollout_identity']=(info.st_dev,info.st_ino)

    def write(self,*rows):
        self.path.write_text(''.join(json.dumps(row)+'\n' for row in rows))

    def append(self,*rows):
        with self.path.open('a') as stream:
            for row in rows:stream.write(json.dumps(row)+'\n')

    def user(self,uid,text):
        return dict(type='event_msg',timestamp='2026-12-20T20:00:00Z',payload=dict(type='item_completed',thread_id=self.sid,
            turn_id='turn',item=dict(type='UserMessage',id=uid,content=[dict(type='text',text=text)])))

    def answer(self,uid,text):
        return dict(type='response_item',timestamp='2026-12-20T20:00:01Z',payload=dict(type='message',id=uid,role='assistant',
            phase='final_answer',content=[dict(type='output_text',text=text)]))

    def test_display_only_endings_never_offer_proceed(self):
        for text in ('Your turn: Reload the page.', 'Authorization required: Reply restart.',
                     'Your turn: Reload the page.\n\nNext: Test.'):
            self.write(dict(type='session_meta', payload={'id': self.sid}),
                       dict(type='event_msg', payload=dict(type='task_started', turn_id='turn')),
                       self.user('u', 'Question'), self.answer('a', text),
                       dict(type='event_msg', payload=dict(type='task_complete', turn_id='turn', last_agent_message=text)))
            result = adapter.recent(self.path, server.display_text, self.sid)
            self.assertEqual(result['messages'][-1]['text'], text)
            self.assertEqual(result['final_response'], result['messages'][-1]['id'])
            self.assertIsNone(server.proceed_id(self.agent, result), text)

    def raise_pr_offer(self, journal):
        result = adapter.recent(self.path, server.display_text, self.sid)
        journal.offer_proceed(self.agent, result)
        self.assertFalse({'proceed_id', 'restart_id'} & result.keys())
        return result.get('raise_pr_id')

    def prepared_pr(self):
        journal = server.SubmissionJournal(Path(self.temp.name)/'state')
        text = 'PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main\n\n' + server.RAISE_PR_LINE
        self.append(dict(type='event_msg', payload=dict(type='task_started', turn_id='turn')),
                    self.user('u', 'Prepare the change.'), self.answer('a', text))
        self.assertIsNone(self.raise_pr_offer(journal))
        self.append(dict(type='event_msg', payload=dict(type='task_complete', turn_id='turn', last_agent_message=text)))
        rid = self.raise_pr_offer(journal)
        self.assertIsNotNone(rid)
        return journal, dict(thread=self.agent['id'], request_id=rid, text='raise PR')

    def test_raise_pr_only_for_current_completed_turn(self):
        journal, payload = self.prepared_pr()
        self.append(dict(type='event_msg', payload=dict(type='task_started', turn_id='new')))
        self.assertIsNone(self.raise_pr_offer(journal))
        self.append(dict(type='event_msg', payload=dict(type='turn_aborted', turn_id='new')))
        self.assertIsNone(self.raise_pr_offer(journal))
        with patch.object(adapter, 'verified', return_value=self.current), patch.object(adapter, 'ready'), patch.object(server, 'run') as run:
            self.assertEqual(journal.send(payload, [self.agent])['state'], 'rejected')
            run.assert_not_called()

    def test_raise_pr_dispatches_only_the_literal_reply_once(self):
        journal, payload = self.prepared_pr()
        with patch.object(adapter, 'verified', return_value=self.current), patch.object(adapter, 'ready') as ready, patch.object(server, 'run') as run:
            for _ in range(2):
                self.assertEqual(journal.send(payload, [self.agent])['state'], 'accepted')
            ready.assert_called_once_with(run, self.agent, busy=False)
            run.assert_called_once_with('--session', 'fixture', 'agent', 'prompt', 'w1:p1', 'raise PR')
        self.assertIsNone(self.raise_pr_offer(journal))

    def test_restart_only_for_completed_answer_in_server_checkout(self):
        journal = server.SubmissionJournal(Path(self.temp.name)/'state')
        def offer():
            result = adapter.recent(self.path, server.display_text, self.sid)
            journal.offer_proceed(self.agent, result)
            self.assertNotIn('proceed_id', result)
            return result.get('restart_id')
        self.write(dict(type='session_meta', payload={'id':self.sid}),
                   dict(type='event_msg', payload=dict(type='task_started', turn_id='turn')),
                   self.user('u','Question'), self.answer('a', server.RESTART_LINE))
        self.agent['project'] = str(server.ROOT)
        self.assertIsNone(offer())
        self.append(dict(type='event_msg', payload=dict(type='task_complete', turn_id='turn', last_agent_message=server.RESTART_LINE)))
        rid = offer()
        self.assertIsNotNone(rid)
        self.agent['project'] = str(server.ROOT / 'other')
        self.assertIsNone(offer())
        self.agent['project'] = str(server.ROOT)
        payload = dict(thread=self.agent['id'], request_id=rid, text=server.RESTART_TEXT)
        with patch.object(server.codex_adapter, 'verified', return_value=self.current), patch.object(server.codex_adapter, 'ready') as ready, patch.object(server, 'run') as run:
            self.assertEqual(journal.send(payload, [self.agent])['state'], 'accepted')
            ready.assert_called_once_with(run, self.agent, busy=False)
            run.assert_called_once_with('--session', 'fixture', 'agent', 'prompt', 'w1:p1', payload['text'])
        self.assertIsNone(offer())

    def test_proceed_only_for_successful_final_answer_in_current_turn(self):
        text = 'Next: Check the sample.'
        def current():
            return server.proceed_id(self.agent, adapter.recent(self.path, server.display_text, self.sid))
        for phase, end in [('commentary','task_complete'), (None,'task_complete'), ('final_answer','turn_aborted'),
                           ('final_answer','task_complete')]:
            answer = self.answer('a', text)
            answer['payload']['phase'] = phase
            self.write(dict(type='session_meta',payload={'id':self.sid}),
                       dict(type='event_msg', payload=dict(type='task_started', turn_id='turn')), self.user('u','Question'), answer)
            self.assertIsNone(current())
            self.append(dict(type='event_msg', payload=dict(type=end, turn_id='turn', last_agent_message=text)))
            self.assertEqual(current() is not None, phase == 'final_answer' and end == 'task_complete')
        journal = server.SubmissionJournal(Path(self.temp.name)/'state')
        payload = dict(thread=self.agent['id'], request_id=current(), text='Proceed with the suggested next step in your preceding response.')
        with patch.object(server.codex_adapter, 'verified', return_value=self.current), patch.object(server.codex_adapter, 'ready') as ready, patch.object(server, 'run') as run:
            self.assertEqual(journal.send(payload, [self.agent])['state'], 'accepted')
            ready.assert_called_once_with(run, self.agent, busy=False)
            run.assert_called_once_with('--session', 'fixture', 'agent', 'prompt', 'w1:p1', payload['text'])
        self.append(dict(type='event_msg', payload=dict(type='task_started', turn_id='another')))
        self.assertIsNone(current())

    def test_exact_rollout_metadata_ambiguity_symlink_and_wrong_id_rejected(self):
        self.assertEqual(adapter.transcript(self.sid,self.home),self.path.resolve())
        self.write(dict(type='session_meta',payload={'id':str(uuid.uuid4())}))
        with self.assertRaises(ValueError):adapter.transcript(self.sid,self.home)
        self.write(dict(type='session_meta',payload={'id':self.sid}))
        other=self.directory/('rollout-other-'+self.sid+'.jsonl');other.write_bytes(self.path.read_bytes())
        with self.assertRaises(ValueError):adapter.transcript(self.sid,self.home)
        other.unlink();self.path.unlink();self.path.symlink_to(self.directory/'absent')
        with self.assertRaises(ValueError):adapter.transcript(self.sid,self.home)
        with self.assertRaises(ValueError):adapter.transcript('../bad',self.home)

    def test_binding_needs_hook_exact_id_no_daemon_and_revalidates_conversation(self):
        def query(*args):
            if 'process-info' in args:return {'process_info':{'pane_id':'w1:p1','foreground_processes':[{'name':'codex','pid':123,'argv':['codex','--no-daemon']}]}}
            return {'agent':self.current}
        with patch.object(adapter,'process_identity',return_value='123:456'),patch.object(adapter,'live_rollout',return_value=self.path),patch.object(adapter.Path,'read_bytes',return_value=('CODEX_HOME='+str(self.home)).encode()+b'\0'):
            key,current=adapter.binding(query,'fixture','w1:p1','term-fixture')
            self.assertEqual(key,'codex:123:456:'+self.sid);self.assertEqual(current['_codex_home'],str(self.home))
            self.agent['session']=key
            self.assertEqual(adapter.ready(query,self.agent)['agent_status'],'idle')
            self.current['agent_session']['value']=str(uuid.uuid4())
            with self.assertRaises(ValueError):adapter.ready(query,self.agent)
        self.current['agent_session']['source']='other-hook'
        self.assertIsNone(adapter.conversation(self.current))

    def test_discovery_enables_structured_only_for_exact_open_rollout(self):
        listing=SimpleNamespace(returncode=0,stdout='name status\nfixture running\n')
        current=dict(self.current,_codex_conversation=self.sid,_codex_home=str(self.home))
        info=self.path.stat();current['_codex_rollout_identity']=(info.st_dev,info.st_ino)
        def query(*args):return {'agents':[self.current]}
        with patch.object(server.subprocess,'run',return_value=listing),patch.object(server,'run',side_effect=query),patch.object(server.codex_adapter,'binding',return_value=('codex:123:456:'+self.sid,current)):
            row=server.discover()[0]
            self.assertTrue(row['capabilities']['structured_messages']);self.assertTrue(row['capabilities']['handsfree'])
            self.assertTrue(row['capabilities']['send_while_busy']);self.assertTrue(row['capabilities']['interrupt'])
            self.assertIn('/clear',row['capabilities']['commands']);self.assertFalse(row['capabilities']['change_model'])
            current['_codex_rollout_identity']=(0,0)
            row=server.discover()[0]
            self.assertFalse(row['capabilities']['structured_messages']);self.assertFalse(row['capabilities']['handsfree'])

    def test_structured_prose_excludes_injected_user_context_tools_and_event_duplicates(self):
        self.append(dict(type='response_item',payload=dict(type='message',id='injected',role='user',content=[{'type':'input_text','text':'PRIVATE CONTEXT'}])),
            dict(type='event_msg',payload={'type':'task_started','turn_id':'turn'}),
            dict(type='turn_context',payload={'turn_id':'turn','model':'fixture-model'}),self.user('u','Actual question'),
            dict(type='event_msg',payload={'type':'user_message','message':'Actual question'}),
            dict(type='response_item',payload={'type':'reasoning','summary':'PRIVATE REASONING'}),
            dict(type='response_item',payload={'type':'message','id':'private-analysis','role':'assistant','channel':'analysis','content':[{'type':'output_text','text':'PRIVATE ANALYSIS'}]}),
            dict(type='response_item',payload={'type':'custom_tool_call_output','output':'PRIVATE TOOL OUTPUT'}),
            self.answer('a','**Public answer**'),dict(type='event_msg',payload={'type':'task_complete','turn_id':'turn','last_agent_message':'**Public answer**'}))
        result=adapter.recent(self.path,server.display_text)
        self.assertEqual([(m['id'],m['role'],m['text']) for m in result['messages']],[('codex-u','user','Actual question'),('codex-a','assistant','**Public answer**')])
        self.assertEqual(result['model'],'fixture-model');self.assertTrue(result['turn']['complete'])
        self.assertEqual(result['turn']['user_ids'],['codex-u'])
        self.assertNotIn('PRIVATE',json.dumps(result))
        self.append(dict(type='event_msg',payload={'type':'task_started','turn_id':'next'}))
        self.assertFalse(adapter.recent(self.path,server.display_text)['turn']['complete'])
        self.append({'type':'compacted','payload':{'replacement_history':[{'role':'user','text':'PRIVATE COMPACTION'}]}})
        self.assertNotIn('PRIVATE',json.dumps(adapter.recent(self.path,server.display_text)))
        self.append(dict(type='event_msg',payload={'type':'thread_rolled_back','num_turns':1}))
        with self.assertRaises(ValueError):adapter.recent(self.path,server.display_text)

    def test_live_rollout_must_be_unique_and_match_hook_id(self):
        directory=Path(self.temp.name)/'proc/123/fd';directory.mkdir(parents=True)
        (directory/'44').symlink_to(self.path)
        real_path=Path
        with patch.object(adapter,'Path',side_effect=lambda name:real_path(self.temp.name)/'proc' if name=='/proc' else real_path(name)):
            self.assertEqual(adapter.live_rollout(123,self.sid).resolve(),self.path.resolve())
            with self.assertRaises(ValueError):adapter.live_rollout(123,str(uuid.uuid4()))
            other_id=str(uuid.uuid4());other=self.directory/('rollout-other-'+other_id+'.jsonl')
            other.write_text(json.dumps({'type':'session_meta','payload':{'id':other_id}})+'\n')
            (directory/'45').symlink_to(other)
            with self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)

    def test_live_rollout_accepts_verified_subagent_and_nested_children(self):
        directory=Path(self.temp.name)/'proc/123/fd';directory.mkdir(parents=True)
        (directory/'44').symlink_to(self.path)
        child,grandchild=str(uuid.uuid4()),str(uuid.uuid4())
        def write_child(sid,parent,fd):
            path=self.directory/('rollout-child-'+sid+'.jsonl')
            path.write_text(json.dumps({'type':'session_meta','payload':{'id':sid,'parent_thread_id':parent,
                'forked_from_id':parent,'source':{'subagent':{'thread_spawn':{'parent_thread_id':parent,'depth':1}}}}})+'\n')
            (directory/str(fd)).symlink_to(path)
        write_child(child,self.sid,45);write_child(grandchild,child,46)
        real_path=Path
        with patch.object(adapter,'Path',side_effect=lambda name:real_path(self.temp.name)/'proc' if name=='/proc' else real_path(name)):
            self.assertEqual(adapter.live_rollout(123,self.sid).resolve(),self.path.resolve())
            with self.assertRaises(ValueError):adapter.live_rollout(123,child)
            (directory.parent/'environ').write_bytes(('CODEX_HOME='+str(self.home)).encode()+b'\0')
            def query(*args):
                if 'process-info' in args:return {'process_info':{'pane_id':'w1:p1','foreground_processes':[{'name':'codex','pid':123,'argv':['codex','--no-daemon']}]}}
                return {'agents':[self.current]} if 'list' in args else {'agent':self.current}
            listing=SimpleNamespace(returncode=0,stdout='name status\nfixture running\n')
            with patch.object(adapter,'process_identity',return_value='123:456'),patch.object(server.subprocess,'run',return_value=listing),patch.object(server,'run',side_effect=query):
                rows=server.discover()
                self.assertEqual(len(rows),1,'Child rollouts do not hide or duplicate the main Codex thread')
                self.assertTrue(rows[0]['capabilities']['structured_messages'])
                self.assertEqual(rows[0]['conversation'],self.sid)
                self.assertEqual(server.transcript(rows[0]),self.path.resolve())
                key=rows[0]['id']
                (directory/'46').unlink()  # A closed child is not a new main identity.
                self.assertEqual(server.discover()[0]['id'],key)
            # A child's parent claim alone is not a verified subagent source.
            other=self.directory/('rollout-other-'+str(uuid.uuid4())+'.jsonl')
            other.write_text(json.dumps({'type':'session_meta','payload':{'id':other.name[-42:-6],
                'parent_thread_id':self.sid,'forked_from_id':self.sid,'source':'cli'}})+'\n')
            (directory/'47').symlink_to(other)
            with self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)

    def test_live_rollout_rejects_bad_metadata_and_unrelated_children(self):
        directory=Path(self.temp.name)/'proc/123/fd';directory.mkdir(parents=True)
        (directory/'44').symlink_to(self.path)
        child=str(uuid.uuid4());other=self.directory/('rollout-child-'+child+'.jsonl')
        (directory/'45').symlink_to(other)
        def metadata(parent):
            return {'type':'session_meta','payload':{'id':child,'parent_thread_id':parent,
                'source':{'subagent':{'thread_spawn':{'parent_thread_id':parent,'depth':1}}}}}
        invalid=[metadata(str(uuid.uuid4())),metadata(child),
            {'type':'session_meta','payload':{'id':child,'parent_thread_id':self.sid,'source':'cli'}},
            {'type':'session_meta','payload':{'id':child,'source':{'subagent':{'thread_spawn':{'parent_thread_id':self.sid,'depth':True}}}}}]
        value=metadata(self.sid);value['payload']['id']=str(uuid.uuid4());invalid.append(value)
        value=metadata(self.sid);value['payload']['parent_thread_id']=str(uuid.uuid4());invalid.append(value)
        value=metadata(self.sid);value['payload']['forked_from_id']=str(uuid.uuid4());invalid.append(value)
        real_path=Path
        with patch.object(adapter,'Path',side_effect=lambda name:real_path(self.temp.name)/'proc' if name=='/proc' else real_path(name)):
            for value in invalid:
                other.write_text(json.dumps(value)+'\n')
                with self.subTest(value=value),self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)
            for raw in (b'not json\n',b'[]\n',json.dumps(metadata(self.sid)).encode(),b'x'*(adapter.RECORD_LIMIT+1)):
                other.write_bytes(raw)
                with self.subTest(raw=raw[:30]),self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)
            other.write_text(json.dumps(metadata(self.sid))+'\n')
            duplicate=self.directory/('rollout-duplicate-'+self.sid+'.jsonl');duplicate.write_bytes(self.path.read_bytes())
            (directory/'46').symlink_to(duplicate)
            with self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)

    def test_live_rollout_rejects_cycles_symlinks_replaced_files_and_limits(self):
        directory=Path(self.temp.name)/'proc/123/fd';directory.mkdir(parents=True)
        (directory/'44').symlink_to(self.path)
        ids=[str(uuid.uuid4()),str(uuid.uuid4())]
        paths=[]
        for index,sid in enumerate(ids):
            path=self.directory/('rollout-child-'+sid+'.jsonl');paths.append(path)
            path.write_text(json.dumps({'type':'session_meta','payload':{'id':sid,
                'source':{'subagent':{'thread_spawn':{'parent_thread_id':ids[1-index],'depth':1}}}}})+'\n')
            (directory/str(45+index)).symlink_to(path)
        real_path=Path
        redirect=lambda name:real_path(self.temp.name)/'proc' if name=='/proc' else real_path(name)
        with patch.object(adapter,'Path',side_effect=redirect):
            with self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)
            for fd in ('45','46'):(directory/fd).unlink()
            # Multiple descriptors for the same main file are not two conversations.
            (directory/'45').symlink_to(self.path)
            self.assertEqual(adapter.live_rollout(123,self.sid).resolve(),self.path.resolve())
            # Following a target symlink must not bypass regular-file verification.
            alias=self.directory/('rollout-alias-'+self.sid+'.jsonl');alias.symlink_to(self.path)
            (directory/'45').unlink();(directory/'44').unlink();(directory/'44').symlink_to(alias)
            with self.assertRaises(OSError):adapter.live_rollout(123,self.sid)
            (directory/'44').unlink();(directory/'44').symlink_to(self.path)
            original_open=adapter.os.open
            def replaced(path,*args,**kwargs):
                fd=original_open(path,*args,**kwargs)
                if path==self.path:
                    moved=self.path.with_suffix('.old');self.path.rename(moved)
                    self.path.write_bytes(moved.read_bytes())
                return fd
            with patch.object(adapter.os,'open',side_effect=replaced):
                with self.assertRaises(ValueError):adapter.live_rollout(123,self.sid)
        # Refuse excessive descriptors before reading any metadata.
        entries=[MagicMock() for _ in range(4097)]
        for entry in entries:entry.readlink.return_value=real_path('/fixture/unrelated')
        with patch.object(adapter,'Path') as fake:
            fake.return_value.__truediv__.return_value.__truediv__.return_value.iterdir.return_value=iter(entries)
            with self.assertRaisesRegex(ValueError,'descriptor scan exceeds'):adapter.live_rollout(123,self.sid)

    def test_completed_turn_never_claims_foreign_or_missing_turn_user_events(self):
        self.append(dict(type='event_msg',payload={'type':'task_started','turn_id':'B'}),self.user('foreign','From turn A'),
            dict(type='event_msg',payload=dict(type='item_completed',thread_id=self.sid,item=dict(type='UserMessage',id='missing',content=[dict(type='text',text='No turn')]))),
            dict(type='event_msg',payload={'type':'task_complete','turn_id':'B'}))
        result=adapter.recent(self.path,server.display_text,self.sid)
        self.assertTrue(result['turn']['complete']);self.assertEqual(result['turn']['user_ids'],[])
        search=server.ConversationSearch(b'fixture')
        self.append(dict(type='event_msg',payload=dict(type='item_completed',thread_id=str(uuid.uuid4()),turn_id='B',item=dict(type='UserMessage',id='wrong-thread',content=[dict(type='text',text='Private foreign needle')]))))
        with self.assertRaises(ValueError):adapter.recent(self.path,server.display_text,self.sid)
        with patch.object(server.codex_adapter,'verified',return_value=self.current):
            result=search.search([self.agent],'needle')
        self.assertFalse(result['coverage']['complete']);self.assertEqual(result['results'],[])

    def test_configured_codex_model_catalog_filter_selection_and_confirmation(self):
        catalog=self.home/'catalog.json'
        catalog.write_text(json.dumps({'models':[
            {'slug':'fixture-model','display_name':'Fixture','visibility':'list','supported_in_api':True},
            {'slug':'hidden','visibility':'hide','supported_in_api':True},
            {'slug':'unavailable-api','visibility':'list','supported_in_api':False},
            {'slug':'bad model','visibility':'list','supported_in_api':True}]}))
        (self.home/'config.toml').write_text('model_catalog_json = '+json.dumps(str(catalog))+'\n')
        result=server.model_catalog(self.agent)
        self.assertEqual([row['model'] for row in result['options']],['fixture-model'])
        journal=server.SubmissionJournal(Path(self.temp.name)/'state');self.agent['capabilities']['change_model']=True
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),model='fixture-model')
        calls=[]
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',side_effect=lambda *args:calls.append(args) or {}):
            result=journal.select_model(payload,[self.agent]);self.assertEqual(result['state'],'submitted');self.assertEqual(result['model_change_state'],'unverified')
        self.assertEqual(calls[0][-1],'/model fixture-model')
        self.append(dict(type='event_msg',payload={'type':'thread_settings_applied','thread_id':self.sid,'thread_settings':{'model':'different'}}))
        self.assertEqual(journal.status(self.agent['id'])['model_change_state'],'unverified')
        self.append(dict(type='event_msg',payload={'type':'thread_settings_applied','thread_id':self.sid,'thread_settings':{'model':'fixture-model'}}))
        self.assertEqual(journal.status(self.agent['id'])['model_change_state'],'confirmed')
        (self.home/'config.toml').write_text('')
        self.assertEqual(server.model_catalog(self.agent)['options'],[])

    def test_codex_clear_follows_only_verified_same_process_transition(self):
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent['capabilities']['commands']=['/clear']
        self.agent['session']='codex:123:456:'+self.sid
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='/clear')
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server.SubmissionJournal,'process_generation',return_value='codex:123:456'),patch.object(server,'run',return_value={}):
            self.assertEqual(journal.send(payload,[self.agent])['state'],'context-clear-requested')
            followup=dict(payload,request_id=str(uuid.uuid4()),text='Do not send into stale conversation')
            self.assertEqual(journal.send(followup,[self.agent])['state'],'rejected')
        fresh=dict(self.agent,id='d'*64,session='codex:123:456:'+str(uuid.uuid4()),conversation=str(uuid.uuid4()))
        with patch.object(server.SubmissionJournal,'process_generation',return_value='codex:123:456'):
            self.assertEqual(journal.bind_discovered([fresh])[0]['id'],self.agent['id'])
        self.assertEqual(journal.context_clear_status(self.agent['id'])['state'],'context-changed')
        replacement=dict(fresh,id='e'*64,session='codex:999:456:'+str(uuid.uuid4()))
        with patch.object(server.SubmissionJournal,'process_generation',return_value='codex:999:456'):
            self.assertEqual(journal.bind_discovered([replacement])[0]['id'],replacement['id'])

    def test_codex_compact_requires_explicit_event_before_another_user_turn(self):
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent['capabilities']['commands']=['/compact']
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='/compact')
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',return_value={}):
            self.assertEqual(journal.send(payload,[self.agent])['state'],'submitted')
        self.append(dict(type='compacted',payload={}))
        self.assertEqual(journal.status(self.agent['id'])['state'],'submitted')
        self.append(dict(type='event_msg',payload={'type':'context_compacted'}))
        self.assertEqual(journal.status(self.agent['id'])['state'],'observed')
        payload['request_id']=str(uuid.uuid4())
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',return_value={}):
            self.assertEqual(journal.send(payload,[self.agent])['state'],'submitted')
        self.append(self.user('next','Another prompt'),dict(type='event_msg',payload={'type':'context_compacted'}))
        self.assertEqual(journal.status(self.agent['id'])['state'],'submitted','Later auto-compaction cannot confirm this command')

    def test_structured_send_receipt_first_turn_exact_and_durable_without_resend(self):
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='Exact question')
        def query(*args):
            if 'prompt' in args:return {}
            return {'agent':self.current}
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',side_effect=query):
            self.assertEqual(journal.send(payload,[self.agent])['state'],'accepted')
            self.append(self.user('u','Exact question'))
            result=journal.status(self.agent['id'],self.agent['session'])
            self.assertEqual(result['state'],'observed');self.assertEqual(result['observed_uuid'],'codex-u')
            journal=server.SubmissionJournal(Path(self.temp.name)/'state')
            with patch.object(server,'run',side_effect=AssertionError('Never resend')):
                self.assertEqual(journal.send(payload,[self.agent])['state'],'observed')

    def test_verified_busy_input_forwards_once_but_commands_and_shell_escapes_do_not(self):
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent['capabilities']['send_while_busy']=True;self.agent['status']='working'
        self.current['agent_status']='working'
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='Native steer prompt')
        calls=[]
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',side_effect=lambda *args:calls.append(args) or {}):
            self.assertEqual(journal.send(payload,[self.agent])['state'],'accepted')
            self.assertEqual(journal.send(payload,[self.agent])['state'],'accepted')
            self.assertEqual(len(calls),1)
            self.agent['capabilities']['commands']=['/rename']
            for text in ['/rename Busy name','!printf test']:
                self.assertEqual(journal.send(dict(payload,request_id=str(uuid.uuid4()),text=text),[self.agent])['state'],'rejected')
            self.assertEqual(len(calls),1)

    def test_codex_rename_requires_fresh_exact_index_metadata(self):
        from datetime import datetime,timezone
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent['capabilities']['commands']=['/rename']
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()),text='/rename Fixture name')
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server.codex_adapter,'ready',return_value=self.current),patch.object(server,'run',return_value={}):
            result=journal.send(payload,[self.agent]);self.assertEqual(result['state'],'submitted')
        index=self.home/'session_index.jsonl'
        index.write_text(json.dumps({'id':self.sid,'thread_name':'Fixture name','updated_at':'2000-01-01T00:00:00Z'})+'\n')
        self.assertEqual(journal.status(self.agent['id'])['state'],'submitted')
        index.write_text(json.dumps({'id':self.sid,'thread_name':'Wrong name','updated_at':datetime.now(timezone.utc).isoformat()})+'\n')
        self.assertNotIn('command_ack',journal.status(self.agent['id']))
        index.write_text(json.dumps({'id':self.sid,'thread_name':'Fixture name','updated_at':datetime.now(timezone.utc).isoformat()})+'\n')
        result=journal.status(self.agent['id']);self.assertEqual(result['state'],'observed')
        self.assertEqual(result['command_ack'],'Session renamed to: Fixture name')

    def test_codex_interrupt_requires_active_saved_turn_and_preserves_no_retry(self):
        journal=server.SubmissionJournal(Path(self.temp.name)/'state')
        self.agent['status']='working';self.agent['capabilities']['interrupt']=True
        payload=dict(thread=self.agent['id'],request_id=str(uuid.uuid4()))
        self.append(dict(type='event_msg',payload={'type':'task_started','turn_id':'turn'}))
        calls=[]
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server,'run',side_effect=lambda *args:calls.append(args) or {}):
            self.assertEqual(journal.interrupt(payload,[self.agent])['interrupt']['state'],'requested')
            self.assertEqual(journal.interrupt(payload,[self.agent])['interrupt']['state'],'requested')
        self.assertEqual(len(calls),1);self.assertEqual(calls[0][-1],'esc')
        self.append(dict(type='event_msg',payload={'type':'task_complete','turn_id':'turn'}))
        with journal.connect() as db:db.execute('UPDATE interrupts SET created_at=0')
        with patch.object(server.codex_adapter,'verified',return_value=self.current),patch.object(server,'run',side_effect=AssertionError('No key on finished turn')):
            self.assertEqual(journal.interrupt(dict(payload,request_id=str(uuid.uuid4())),[self.agent])['interrupt']['state'],'rejected')

    def test_direct_transcript_verification_bypasses_warm_response_index(self):
        self.append(self.answer('a', 'Fixture answer'))
        index = server.ResponseIndex()
        with patch.object(server.time, 'monotonic', return_value=100), \
             patch.object(adapter, 'verified', return_value=self.current) as verified:
            fingerprint = index.scan([self.agent])
            self.assertIn(self.agent['id'], fingerprint)
            self.assertEqual(verified.call_count, 1)
            self.assertEqual(server.transcript(self.agent), self.path)
            self.assertEqual(verified.call_count, 2)
            verified.side_effect = ValueError('live binding changed')
            self.assertEqual(index.scan([self.agent]), fingerprint)
            self.assertEqual(verified.call_count, 2, 'Display cache is still warm')
            with self.assertRaisesRegex(ValueError, 'live binding changed'):
                server.transcript(self.agent)
            self.assertEqual(verified.call_count, 3)

    def test_structured_search_and_exchange_exclude_context_and_revalidate_source(self):
        self.append(self.user('u','Search needle'),self.answer('a','Answer needle'))
        search=server.ConversationSearch(b'fixture-secret')
        with patch.object(server.codex_adapter,'verified',return_value=self.current):
            result=search.search([self.agent],'needle')
            self.assertTrue(result['coverage']['complete']);self.assertEqual(len(result['results']),2)
            exchange=search.exchange([self.agent],result['results'][1]['match_token'])
            self.assertEqual([m['text'] for m in exchange['messages']],['Search needle','Answer needle'])
        with patch.object(server.codex_adapter,'verified',side_effect=ValueError('changed')):
            self.assertFalse(search.search([self.agent],'needle')['coverage']['complete'])


class CodexHTTPTests(unittest.TestCase):
    def test_messages_and_send_reverify_even_with_warm_display_cache(self):
        from test_thread_registry import running_server
        registry_server = __import__('test_thread_registry').server
        sid = '11111111-1111-4111-8111-111111111111'
        agent = codex_agent()
        agent.update(conversation=sid, codex_home='/fixture/codex', codex_send=True, read_only=False,
                     capabilities={**adapter.CAPABILITIES, 'structured_messages': True})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rollout.jsonl'
            path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': sid}}) + '\n')
            info = path.stat()
            current = {'_codex_rollout_identity': (info.st_dev, info.st_ino)}
            index = registry_server.ResponseIndex()
            with patch.object(registry_server, 'ResponseIndex', return_value=index), \
                 patch.object(registry_server.codex_adapter, 'verified', return_value=current) as verified, \
                 patch.object(registry_server.codex_adapter, 'ready', return_value=current), \
                 patch.object(registry_server.codex_adapter, 'transcript', return_value=path) as rollout, \
                 patch.object(registry_server, 'run') as dispatch:
                with running_server(str(Path(directory) / 'state'), [agent], discover_all=True) as request:
                    self.assertEqual(request()[0], 200)
                    self.assertIn(agent['id'], index.codex_paths)
                    verified.reset_mock()
                    rollout.reset_mock()
                    self.assertEqual(request('/api/messages?thread=' + agent['id'])[0], 200)
                    self.assertEqual(rollout.call_count, 1, 'Messages resolve the exact rollout again')
                    self.assertEqual(verified.call_count, 2, 'Messages verify before and after reading')
                    verified.side_effect = ValueError('live binding changed')
                    self.assertEqual(index.scan([agent]), {agent['id']: None}, 'Display cache remains warm')
                    before = verified.call_count
                    self.assertEqual(request('/api/messages?thread=' + agent['id'])[0], 503)
                    self.assertEqual(verified.call_count, before + 1)
                    payload = dict(thread=agent['id'], request_id=str(uuid.uuid4()), text='Do not dispatch')
                    code, body = request('/api/send', method='POST', payload=payload)
                    self.assertEqual(code, 200)
                    self.assertEqual(body['submission']['state'], 'rejected')
                    self.assertEqual(verified.call_count, before + 2, 'Send performs uncached transcript verification')
                    dispatch.assert_not_called()

    def test_structured_http_messages_search_receipt_and_identity_revalidation(self):
        from test_thread_registry import running_server
        registry_server=__import__('test_thread_registry').server
        sid=str(uuid.uuid4())
        agent=codex_agent();agent.update(conversation=sid,codex_home='/fixture/codex',codex_send=True,read_only=False,
            capabilities={**adapter.CAPABILITIES,'structured_messages':True,'handsfree':True})
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'rollout.jsonl'
            rows=[dict(type='session_meta',payload={'id':sid}),dict(type='event_msg',payload={'type':'task_started','turn_id':'turn'}),
                dict(type='turn_context',payload={'model':'fixture-model','turn_id':'turn'}),
                dict(type='event_msg',payload=dict(type='item_completed',thread_id=sid,turn_id='turn',item=dict(type='UserMessage',id='u',content=[dict(type='text',text='Question needle')]))),
                dict(type='response_item',payload=dict(type='message',id='a',role='assistant',content=[dict(type='output_text',text='**Answer needle**')])),
                dict(type='event_msg',payload={'type':'task_complete','turn_id':'turn'})]
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            info=path.stat()
            with patch.object(registry_server.codex_adapter,'verified',return_value={'_codex_rollout_identity':(info.st_dev,info.st_ino)}) as verified,patch.object(registry_server.codex_adapter,'transcript',return_value=path):
                with running_server(str(Path(directory)/'state'),[agent],discover_all=True) as request:
                    status,listing=request();self.assertEqual(status,200)
                    thread=listing['threads'][0];self.assertNotIn('conversation',thread);self.assertNotIn('codex_home',thread)
                    status,result=request('/api/messages?thread='+agent['id']);self.assertEqual(status,200)
                    self.assertEqual([m['text'] for m in result['messages']],['Question needle','**Answer needle**'])
                    self.assertTrue(result['structured_messages']);self.assertEqual(result['turn']['user_ids'],['codex-u'])
                    self.assertTrue(result['turn']['complete']);self.assertEqual(result['model'],'fixture-model')
                    self.assertTrue(request('/api/messages?thread='+agent['id']+'&revision='+result['revision'])[1]['unchanged'])
                    self.assertEqual(request('/api/search?q=needle')[1]['coverage']['scanned_sessions'],1)
                    with patch.object(registry_server.codex_adapter,'verified',side_effect=ValueError('changed')):
                        self.assertEqual(request('/api/messages?thread='+agent['id'])[0],503)

    def test_send_http_capabilities_and_unavailable_operations(self):
        from test_thread_registry import running_server
        registry_server=__import__('test_thread_registry').server
        agent=codex_agent();agent.update(codex_send=True,read_only=False,capabilities=dict(adapter.CAPABILITIES))
        current=dict(agent='codex',pane_id=agent['pane'],terminal_id=agent['terminal'],cwd=agent['project'],agent_status='idle')
        dispatches=[]
        def query(*args):
            if 'prompt' in args: dispatches.append(args);return {}
            if 'process-info' in args:return {'process_info':{'pane_id':agent['pane'],'foreground_processes':[{'name':'codex','pid':123}]}}
            return {'agent':current}
        with tempfile.TemporaryDirectory() as directory,patch.object(registry_server.codex_adapter,'preview',return_value=('Preview',False)),patch.object(registry_server.codex_adapter,'process_identity',return_value='123:456'),patch.object(registry_server,'run',side_effect=query):
            with running_server(directory,[agent],discover_all=True) as request:
                self.assertEqual(request()[1]['threads'][0]['capabilities'],adapter.CAPABILITIES)
                messages=request('/api/messages?thread='+agent['id'])[1]
                self.assertFalse(messages['read_only']);self.assertIn('dictation',messages['notice'])
                payload=dict(thread=agent['id'],request_id=str(uuid.uuid4()),text='Synthetic HTTP prompt')
                self.assertEqual(request('/api/send',method='POST',payload=payload,authorized=False)[0],401)
                self.assertEqual(dispatches,[])
                for _ in range(2):
                    code,body=request('/api/send',method='POST',payload=payload)
                    self.assertEqual(code,200);self.assertEqual(body['submission']['state'],'accepted')
                self.assertEqual(len(dispatches),1)
                import base64
                from PIL import Image
                image=io.BytesIO();Image.new('RGB',(8,8),'red').save(image,format='PNG')
                upload=dict(thread=agent['id'],upload_id=str(uuid.uuid4()),mime='image/png',data_base64=base64.b64encode(image.getvalue()).decode())
                code,body=request('/api/attachments',method='POST',payload=upload)
                self.assertEqual(code,200);self.assertEqual(body['attachment_id'],upload['upload_id'])
                for action in ['model','interrupt','reconcile']:
                    self.assertEqual(request('/api/'+action,method='POST',payload={'thread':agent['id']})[0],403)
                current['agent_status']='working'
                payload.update(request_id=str(uuid.uuid4()))
                self.assertEqual(request('/api/send',method='POST',payload=payload)[1]['submission']['state'],'rejected')
                self.assertEqual(len(dispatches),1)

    def test_read_only_http_authorization_revalidation_and_no_mutations(self):
        from test_thread_registry import running_server
        registry_server=__import__('test_thread_registry').server
        agent=codex_agent()
        with tempfile.TemporaryDirectory() as directory, patch.object(registry_server.codex_adapter,'preview',return_value=('\x1b[31mSynthetic Codex text\x1b[0m',False)) as preview:
            with running_server(directory,[agent],discover_all=True) as request:
                status,listing=request();self.assertEqual(status,200)
                thread=listing['threads'][0]
                self.assertEqual(thread['cli'],'codex');self.assertNotIn('session',thread);self.assertNotIn('terminal',thread)
                endpoint='/api/messages?thread='+agent['id']
                self.assertEqual(request(endpoint,authorized=False)[0],401);preview.assert_not_called()
                status,messages=request(endpoint);self.assertEqual(status,200)
                self.assertEqual(messages['messages'],[]);self.assertEqual(messages['terminal_preview'],'Synthetic Codex text')
                self.assertTrue(messages['read_only']);self.assertIn('conversation id',messages['notice'].lower())
                self.assertTrue(request(endpoint+'&revision='+messages['revision'])[1]['unchanged'])
                self.assertEqual(request('/api/models?thread='+agent['id'])[1]['options'],[])
                self.assertIsNone(request('/api/submission?thread='+agent['id'])[1]['submission'])
                for action in ['model','interrupt','reconcile','attachments']:
                    status,body=request('/api/'+action,method='POST',payload={'thread':agent['id']})
                    self.assertEqual(status,403,(action,body))
                with patch.object(registry_server.codex_adapter,'preview',side_effect=ValueError('changed')):
                    self.assertEqual(request(endpoint)[0],503)
            with running_server(directory,[agent],allowed=[str(uuid.uuid4())]) as request:
                self.assertEqual(request()[1]['threads'],[],'Claude SID allowlists do not authorize Codex processes')
                self.assertEqual(request('/api/messages?thread='+agent['id'])[0],404)


if __name__=='__main__': unittest.main()
