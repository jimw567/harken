"""Display-only activity with synthetic transcripts and loopback HTTP."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('activity_http_fixture', Path(__file__).with_name('test_thread_registry.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


class ActivityHTTPTests(unittest.TestCase):
    def test_shared_read_state_exact_response_no_rearm_and_new_reply(self):
        row = fixture.agent(status='done')
        rows = [row]
        data = {'messages':[{'id':'reply-one','role':'assistant','text':'First saved answer','timestamp':'2026-12-21T00:00:00Z'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.jsonl'
            path.write_text('first')
            with patch.object(server, 'transcript', return_value=path), patch.object(server.Path, 'glob', return_value=[path]), patch.object(server, 'recent', side_effect=lambda *a, **k:dict(data)), \
                 fixture.running_server(directory, rows, discover_all=True) as request:
                def listing():
                    code, body = request()
                    self.assertEqual(code, 200)
                    return body['threads'][0]
                initial = listing()
                self.assertTrue(initial['unread_response'])
                self.assertFalse(initial['unread_response_recent'])
                self.assertNotIn('response_token', initial)
                code, messages = request('/api/messages?thread='+row['id'])
                self.assertEqual(code,200)
                token = messages['response_token']
                self.assertRegex(token, r'^[a-f0-9]{64}$')
                payload = {'thread':row['id'],'response_token':token,'visited':True}
                self.assertEqual(request('/api/thread-activity', method='POST', payload=payload)[0],200)
                self.assertFalse(listing()['unread_response'])
                self.assertIsNotNone(listing()['last_visited_at'])
                rows[0] = dict(row, status='idle')
                self.assertFalse(listing()['unread_response'])
                rows[0] = dict(row, status='done')
                self.assertFalse(listing()['unread_response'], 'Raw Herdr done does not rearm unread')
                data['messages'].append({'id':'user-two','role':'user','text':'Another instruction'})
                path.write_text('second - user change')
                self.assertFalse(listing()['unread_response'], 'User text is not an unread response')
                data['messages'].append({'id':'reply-two','role':'assistant','text':'A new answer'})
                path.write_text('third - answer change')
                self.assertTrue(listing()['unread_response'])
                self.assertEqual(request('/api/thread-activity', method='POST', payload=payload)[0],200)
                self.assertTrue(listing()['unread_response'], 'Late old response ack cannot consume new answer')
                new_token = request('/api/messages?thread='+row['id'])[1]['response_token']
                self.assertNotEqual(new_token,token)
                payload['response_token'] = new_token
                self.assertEqual(request('/api/thread-activity', method='POST', payload=payload)[0],200)
                self.assertFalse(listing()['unread_response'])
            with patch.object(server, 'transcript', return_value=path), patch.object(server.Path, 'glob', return_value=[path]), patch.object(server, 'recent', side_effect=lambda *a, **k:dict(data)), \
                 fixture.running_server(directory, rows, discover_all=True) as request:
                self.assertFalse(request()[1]['threads'][0]['unread_response'], 'Read state survives server restart')

    def test_auth_origin_schema_unknown_and_session_replacement(self):
        rows = [fixture.agent()]
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), fixture.running_server(directory, rows, discover_all=True) as request:
                request()
                payload = {'thread':rows[0]['id'],'response_token':None,'visited':True}
                endpoint = '/api/thread-activity'
                self.assertEqual(request(endpoint, False, method='POST', payload=payload)[0],401)
                for headers in ({'Host':'foreign.example'},{'Origin':'https://foreign.example'},{'Sec-Fetch-Site':'cross-site'}):
                    self.assertEqual(request(endpoint, method='POST', payload=payload,headers=headers)[0],403)
                for bad in ({}, dict(payload,extra=True),dict(payload,thread='1'),dict(payload,visited=1),dict(payload,response_token='bad'),dict(payload,visited=False)):
                    self.assertEqual(request(endpoint,method='POST',payload=bad)[0],400)
                raw = json.dumps(payload)[:-1]+',"visited":true}'
                self.assertEqual(request(endpoint,method='POST',raw=raw)[0],400)
                self.assertEqual(request(endpoint,method='POST',payload=dict(payload,thread='f'*64))[0],404)
                self.assertEqual(request(endpoint,method='POST',payload=payload)[0],200)
                rows[0] = dict(rows[0], session='replaced-session')
                self.assertEqual(request(endpoint,method='POST',payload=payload)[0],400)
                current = request()[1]['threads'][0]
                self.assertIsNone(current['last_visited_at'])
                rows.clear()
                self.assertEqual(request(endpoint,method='POST',payload=payload)[0],404)

    def test_real_bounded_parser_and_index_only_follow_assistant_prose(self):
        row = fixture.agent(status='done')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.jsonl'
            records = [
                {'uuid':'user-one','parentUuid':None,'type':'user','message':{'content':'Instruction'}},
                {'uuid':'reply-one','parentUuid':'user-one','type':'assistant','message':{'content':[{'type':'text','text':'Actual saved answer'}]}}]
            def publish():
                path.write_text(''.join(json.dumps(record)+'\n' for record in records))
            publish()
            index = server.ResponseIndex()
            with patch.object(server, 'transcript', return_value=path), patch.object(server, 'recent', wraps=server.recent) as parser:
                first = index.scan([row])[row['id']]
                self.assertIsNotNone(first)
                self.assertEqual(index.scan([row])[row['id']],first)
                self.assertEqual(parser.call_count,1,'Unchanged transcripts reuse fingerprint without parsing')
                records.append({'uuid':'tool-two','parentUuid':'reply-one','type':'assistant','message':{'content':[{'type':'tool_use','name':'Read','input':{'file':'fixture'}}]}})
                publish()
                self.assertEqual(index.scan([row])[row['id']],first,'Tool metadata is not a new response')
                records.append({'uuid':'reply-two','parentUuid':'tool-two','type':'assistant','message':{'content':[{'type':'text','text':'Second actual answer'}]}})
                publish()
                self.assertNotEqual(index.scan([row])[row['id']],first)
                with patch.object(server, 'transcript', side_effect=ValueError('Unavailable')):
                    self.assertNotIn(row['id'],index.scan([row]),'Unavailable evidence is omitted, never a false empty response')

    def test_codex_summary_verification_ttl_binding_stat_and_failure(self):
        row = fixture.agent(cli='codex', conversation='fixture-conversation', codex_home='/fixture',
                            capabilities={'structured_messages':True})
        data = {'messages':[{'id':'answer','role':'assistant','text':'Saved answer'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'rollout.jsonl'; path.write_text('first')
            index = server.ResponseIndex()
            with patch.object(server, 'transcript', return_value=path) as verify, \
                 patch.object(server.codex_adapter, 'recent', return_value=data) as parse, \
                 patch.object(server.time, 'monotonic', return_value=10) as clock:
                expected = index.scan([row])
                self.assertIsNotNone(expected[row['id']])
                for now in (10.1, 15, 24.9):
                    clock.return_value = now
                    self.assertEqual(index.scan([row]), expected)
                self.assertEqual(verify.call_count, 1)
                self.assertEqual(parse.call_count, 1)
                clock.return_value = 25
                self.assertEqual(index.scan([row]), expected)
                self.assertEqual(verify.call_count, 2, 'Hits do not renew the TTL')
                path.write_text('changed bytes')
                self.assertEqual(index.scan([row]), expected)
                self.assertEqual(verify.call_count, 3, 'Changed stat invalidates verification immediately')
                for key in ('server','pane','terminal','session','project','conversation','codex_home'):
                    before = verify.call_count
                    self.assertEqual(index.scan([dict(row, **{key:'changed'})]), expected)
                    self.assertEqual(verify.call_count, before+1, key)
                    index.scan([row])
                clock.return_value = 9
                index.scan([row])
                count = verify.call_count
                self.assertGreater(count, 3, 'Clock rollback is not a warm hit')
                clock.return_value = 40
                verify.side_effect = ValueError('Live identity changed')
                self.assertEqual(index.scan([row]), {})
                self.assertNotIn(row['id'], index.codex_paths)
                verify.side_effect = None
                index.scan([row]); count = verify.call_count
                index.scan([]); index.scan([row])
                self.assertEqual(verify.call_count, count+1, 'Removed bindings cannot retain verification')

    def test_codex_summary_cache_does_not_cache_authoritative_transcript(self):
        row = fixture.agent(cli='codex', conversation='fixture-conversation', codex_home='/fixture',
                            capabilities={'structured_messages':True})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'rollout.jsonl'; path.write_text('fixture')
            info = path.stat()
            current = {'_codex_rollout_identity':(info.st_dev,info.st_ino)}
            with patch.object(server.codex_adapter, 'verified', return_value=current) as verify, \
                 patch.object(server.codex_adapter, 'transcript', return_value=path), \
                 patch.object(server.codex_adapter, 'recent', return_value={'messages':[]}):
                index = server.ResponseIndex(); index.scan([row]); index.scan([row])
                self.assertEqual(verify.call_count, 1)
                verify.side_effect = ValueError('Session replaced')
                with self.assertRaises(ValueError):
                    server.transcript(row)
                self.assertEqual(verify.call_count, 2, 'Messages/send transcript checks bypass summary cache')

    def test_preview_codex_never_marks_terminal_output_unread(self):
        row = fixture.agent(cli='codex',capabilities={'structured_messages':False})
        with patch.object(server, 'transcript', side_effect=AssertionError('No preview read')):
            self.assertEqual(server.ResponseIndex().scan([row]),{})

    def test_response_timestamp_only_uses_matching_assistant_with_explicit_timezone(self):
        message={'id':'reply','role':'assistant','text':'Saved reply','timestamp':'2026-12-21T12:00:00Z'}
        from datetime import datetime, timezone
        expected=datetime(2026,12,21,12,tzinfo=timezone.utc).timestamp()
        with patch.object(server.time,'time',return_value=expected+5):
            self.assertEqual(server.response_timestamp({'messages':[message]}),expected)
            for stamp in ['2026-12-21T14:00:00+02:00','2026-12-21T05:00:00-07:00']:
                self.assertEqual(server.response_timestamp({'messages':[dict(message,timestamp=stamp)]}),expected)
            for stamp in [None,'invalid','2026-12-21T12:00:00','2099-01-01T00:00:00Z']:
                self.assertIsNone(server.response_timestamp({'messages':[dict(message,timestamp=stamp)]}))
            self.assertEqual(server.response_timestamp({'messages':[message,{'role':'user','text':'New input','timestamp':'2099-01-01T00:00:00Z'}]}),expected)
            self.assertIsNone(server.response_timestamp({'messages':[message,dict(message,id='new',timestamp=None)]}),'Do not borrow a prior answer timestamp')

    def test_http_recent_flag_ages_without_transcript_or_visit_change(self):
        row=fixture.agent();rows=[row]
        from datetime import datetime, timezone
        stamp=datetime(2026,12,21,12,tzinfo=timezone.utc).timestamp()
        data={'messages':[{'id':'answer','role':'assistant','text':'Current answer','timestamp':'2026-12-21T12:00:00Z'}]}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fixture.jsonl';path.write_text('fixture')
            with patch.object(server,'transcript',return_value=path),patch.object(server,'recent',return_value=data), \
                 fixture.running_server(directory,rows,discover_all=True) as request:
                with patch.object(server.time,'time',return_value=stamp+7199),patch.object(server.thread_activity.Store,'_now',return_value=stamp+7199):
                    current=request()[1]['threads'][0];self.assertTrue(current['unread_response_recent'])
                with patch.object(server.time,'time',return_value=stamp+7200),patch.object(server.thread_activity.Store,'_now',return_value=stamp+7200):
                    current=request()[1]['threads'][0];self.assertFalse(current['unread_response_recent']);self.assertTrue(current['unread_response'])

    def test_completion_from_the_terminal_restarts_quiet_after_an_old_visit(self):
        row = fixture.agent(status='done'); rows = [row]
        from datetime import datetime, timezone
        stamp = datetime(2026, 12, 21, 12, tzinfo=timezone.utc).timestamp()
        data = {'messages':[{'id':'old','role':'assistant','text':'Old answer','timestamp':'2026-12-21T06:00:00Z'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'fixture.jsonl'; path.write_text('old')
            with patch.object(server, 'transcript', return_value=path), patch.object(server, 'recent', side_effect=lambda *a, **k:dict(data)), \
                 fixture.running_server(directory, rows, discover_all=True) as request:
                def at(seconds, call):
                    with patch.object(server.time, 'time', return_value=stamp+seconds), \
                         patch.object(server.thread_activity.Store, '_now', return_value=stamp+seconds):
                        return call()
                def listing(seconds):
                    current = at(seconds, request)[1]['threads'][0]
                    return current['status'], current['quiet'], current['recently_completed'], current['unread_response']
                listing(-18000)
                visit = {'thread':row['id'], 'response_token':None, 'visited':True}
                self.assertEqual(at(-18000, lambda: request('/api/thread-activity', method='POST', payload=visit))[0], 200)
                rows[0] = dict(row, status='working')
                self.assertEqual(listing(-60)[:3], ('working', True, False))
                data['messages'] += [{'id':'ask','role':'user','text':'Terminal request','timestamp':'2026-12-21T11:59:00Z'},
                                     {'id':'new','role':'assistant','text':'Finished','timestamp':'2026-12-21T12:00:00Z'}]
                path.write_text('new answer'); rows[0] = dict(row, status='done')
                self.assertEqual(listing(1), ('done', False, True, True))
                self.assertEqual(listing(1799), ('done', False, True, True))
                self.assertEqual(listing(1800), ('done', True, False, True))

    def test_fingerprint_ignores_user_tools_and_empty_prose(self):
        first = {'id':'answer','role':'assistant','text':'Saved response'}
        fingerprint = server.response_fingerprint({'messages':[first]})
        for message in ({'id':'user','role':'user','text':'input'},{'id':'tool','role':'assistant','text':''},{'id':'command','role':'system','text':'/cost'}):
            self.assertEqual(server.response_fingerprint({'messages':[first,message]}),fingerprint)
        self.assertIsNone(server.response_fingerprint({'messages':[]}))


if __name__ == '__main__':
    unittest.main()
