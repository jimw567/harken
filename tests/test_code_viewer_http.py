"""Authenticated route tests with fake listeners and synthetic private inboxes."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('code_http_fixture', Path(__file__).with_name('test_connectors.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server
code = server.code_viewer


class CodeViewerHTTPTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.ConnectorTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.path = self.fixture.project / 'code.json'
        self.agent = dict(id='a' * 64, session='fixture', project='/work/example',
                          server='fixture', pane='p1', terminal='t1', cli='claude')
        self.source = dict(path='src/example.py', revision='b' * 40, language='python',
                           text='first\nsecond\n', start_line=1, total_lines=2, complete=True, pr_number=42)
        self.source['id'] = code.source_id(self.source)
        self.text = 'Final review of `src/example.py:2`.'
        self.message = dict(id='answer-1', role='assistant', text=self.text,
                            timestamp='2026-12-22T00:00:00Z', response_status={})
        self.reference = dict(message_id='answer-1', text_sha256=hashlib.sha256(self.text.encode('utf-8')).hexdigest(),
                              label='src/example.py:2', line=2, source=self.source['id'])
        self.blob = dict(schema_version=1, repository='github.com/example/project',
                         sources=[self.source], references=[self.reference])
        self.route = '/api/code?thread=' + self.agent['id'] + '&source=' + self.source['id']
        self.handler = self.fixture.handler()

    def publish(self):
        temporary = self.path.with_name('next-code.json')
        temporary.write_text(json.dumps(self.blob))
        temporary.chmod(0o600)
        os.replace(temporary, self.path)

    def request(self, route=None, **kwargs):
        return self.fixture.request(self.handler, self.route if route is None else route, **kwargs)

    def test_auth_host_exact_query_id_only_and_no_inline_text_index(self):
        self.publish()
        with patch.object(server, 'discover', return_value=[self.agent]), \
             patch.object(server.subprocess, 'run', side_effect=AssertionError('No subprocess')):
            self.assertEqual(self.request(authorized=False)[0], 401)
            self.assertEqual(self.request(host='foreign.example')[0], 403)
            status, body = self.request()
            self.assertEqual(status, 200)
            self.assertEqual(body, self.source)
            for query in ['', '?thread=' + self.agent['id'], '?thread=../file&source=' + self.source['id'],
                          '?thread=' + self.agent['id'] + '&source=../file',
                          '?thread=' + self.agent['id'] + '&source=' + self.source['id'] + '&path=src/example.py',
                          '?thread=' + self.agent['id'] + '&source=' + self.source['id'] + '&revision=' + 'b' * 40,
                          '?thread=' + self.agent['id'] + '&source=' + self.source['id'] + '&source=' + self.source['id'],
                          '?thread=' + self.agent['id'] + '&source=' + self.source['id'] + '#fragment',
                          '?thread=&source=' + self.source['id'],
                          '?thread=' + self.agent['id'] + '&source=' + 'B' * 64]:
                with self.subTest(query=query):
                    self.assertEqual(self.request('/api/code' + query)[0], 400)
            self.assertEqual(self.request(self.route.replace('a' * 64, 'c' * 64))[0], 404)
            self.assertEqual(self.request(self.route.replace(self.source['id'], 'd' * 64))[0], 404)
            self.assertNotIn(str(self.root), json.dumps(body))
            body['text'] = 'client edit'
            self.assertEqual(self.request()[1]['text'], self.source['text'])

    def test_unavailable_disabled_unmapped_replaced_id_and_no_cached_fallback(self):
        with patch.object(server, 'discover', return_value=[self.agent]):
            self.assertEqual(self.request()[0], 404)
            self.publish()
            self.assertEqual(self.request()[0], 200)
            self.path.chmod(0o644)
            status, body = self.request()
            self.assertEqual(status, 404)
            self.assertNotIn(str(self.root), json.dumps(body))
            self.path.chmod(0o600)
            replacement = dict(self.source, text='replacement\n', total_lines=1)
            replacement['id'] = code.source_id(replacement)
            self.blob.update(sources=[replacement], references=[])
            self.publish()
            self.assertEqual(self.request()[0], 404)
            self.assertEqual(self.request(self.route.replace(self.source['id'], replacement['id']))[0], 200)
            self.path.unlink()
            self.assertEqual(self.request()[0], 404)
        self.publish()
        with patch.object(server, 'discover', return_value=[dict(self.agent, project='/work/unmapped')]):
            self.assertEqual(self.request()[0], 404)
        disabled = self.fixture.handler(configured=False)
        with patch.object(server, 'discover', return_value=[self.agent]):
            self.assertEqual(self.fixture.request(disabled, self.route)[0], 404)

    def test_full_live_binding_rechecked_for_code_and_pr_routes(self):
        self.publish()
        for field, value in [('id', 'f' * 64), ('session', 'other'), ('server', 'other'),
                             ('pane', 'p2'), ('terminal', 't2'), ('project', '/work/example/subdir')]:
            for route in [self.route, '/api/project-prs?thread=' + self.agent['id']]:
                with self.subTest(field=field, route=route), \
                     patch.object(server, 'discover', side_effect=[[self.agent], [dict(self.agent, **{field: value})]]):
                    self.assertEqual(self.request(route)[0], 404)
        with patch.object(server, 'discover', side_effect=[[self.agent], []]):
            self.assertEqual(self.request()[0], 404)

    def test_code_export_change_between_source_read_and_final_check_refuses(self):
        self.publish()
        original = code.Store.read_source
        def changed(store, snapshot, identity):
            result = original(store, snapshot, identity)
            self.publish()
            return result
        with patch.object(server, 'discover', return_value=[self.agent]), \
             patch.object(code.Store, 'read_source', changed):
            self.assertEqual(self.request()[0], 404)

    def test_pr_origin_exact_current_head_number_repository_metadata_only(self):
        self.publish()
        self.fixture.blob['items'][0]['head_sha'] = self.source['revision']
        self.fixture.publish()
        route = '/api/project-prs?thread=' + self.agent['id']
        with patch.object(server, 'discover', return_value=[self.agent]):
            row = self.request(route)[1]['items'][0]
            self.assertEqual(row['code_sources'], [{key: value for key, value in self.source.items()
                                                   if key not in ('text', 'pr_number')}])
            self.assertNotIn('text', row['code_sources'][0])
            self.fixture.blob['items'][0]['head_sha'] = 'c' * 40
            self.fixture.publish()
            self.assertNotIn('code_sources', self.request(route)[1]['items'][0])
            # An old review's source stays content-pinned for conversation links.
            self.assertEqual(self.request()[0], 200)
            self.fixture.blob['items'][0]['head_sha'] = self.source['revision']
            self.fixture.publish()
            original = code.Store.decorate_prs
            def changed(store, snapshot, result):
                decorated = original(store, snapshot, result)
                self.path.unlink()
                return decorated
            with patch.object(code.Store, 'decorate_prs', changed):
                self.assertNotIn('code_sources', self.request(route)[1]['items'][0])

    def test_late_metadata_invalidates_message_revision_not_prose_or_unread_fingerprint(self):
        transcript = self.root / 'fixture.jsonl'
        transcript.write_text('synthetic transcript, never parsed by this fixture')
        route = '/api/messages?thread=' + self.agent['id']
        result = dict(messages=[self.message], model='fixture', activity=None, bounded=False, notice='saved')
        with patch.object(server, 'discover', return_value=[self.agent]), \
             patch.object(server.Path, 'glob', return_value=[transcript]), \
             patch.object(server, 'recent', side_effect=lambda *_: copy.deepcopy(result)), \
             patch.object(server.time, 'time', return_value=1800000000):
            status, before = self.request(route)
            self.assertEqual(status, 200)
            self.assertNotIn('code_references', before['messages'][0])
            self.assertTrue(self.request(route + '&revision=' + before['revision'])[1]['unchanged'])
            original_transcript = transcript.read_bytes()
            original_manifest_files = sorted(p.name for p in self.fixture.project.iterdir())
            self.publish()
            code_bytes = self.path.read_bytes()
            status, after = self.request(route + '&revision=' + before['revision'])
            self.assertEqual(status, 200)
            self.assertNotIn('unchanged', after)
            self.assertNotEqual(before['revision'], after['revision'])
            self.assertEqual(after['messages'][0]['code_references'][0]['source'], self.source['id'])
            self.assertEqual(before['messages'][0]['text'], after['messages'][0]['text'])
            self.assertEqual(before['messages'][0]['response_status'], after['messages'][0]['response_status'])
            self.assertEqual(before['response_token'], after['response_token'])
            self.assertEqual(server.response_fingerprint(before), server.response_fingerprint(after))
            self.assertEqual(transcript.read_bytes(), original_transcript)
            self.assertEqual(self.path.read_bytes(), code_bytes)
            self.assertEqual(sorted(p.name for p in self.fixture.project.iterdir()), sorted(original_manifest_files + ['code.json']))
            self.assertTrue(self.request(route + '&revision=' + after['revision'])[1]['unchanged'])
            self.path.chmod(0o644)
            status, unavailable = self.request(route + '&revision=' + after['revision'])
            self.assertEqual(status, 200)
            self.assertNotIn('unchanged', unavailable)
            self.assertNotIn('code_references', unavailable['messages'][0])

    def test_message_binding_recheck_even_on_unchanged_and_raced_metadata_stripped(self):
        self.publish()
        transcript = self.root / 'fixture.jsonl'
        transcript.write_text('synthetic')
        route = '/api/messages?thread=' + self.agent['id']
        result = dict(messages=[self.message], model=None, activity=None, bounded=False, notice='saved')
        with patch.object(server.Path, 'glob', return_value=[transcript]), \
             patch.object(server, 'recent', side_effect=lambda *_: copy.deepcopy(result)), \
             patch.object(server.time, 'time', return_value=1800000000):
            with patch.object(server, 'discover', return_value=[self.agent]):
                before = self.request(route)[1]
            for suffix in ['', '&revision=' + before['revision']]:
                with patch.object(server, 'discover', side_effect=[[self.agent], [dict(self.agent, terminal='other')]]):
                    self.assertEqual(self.request(route + suffix)[0], 404)
            original = code.Store.decorate_messages
            def changed(store, snapshot, messages):
                decorated = original(store, snapshot, messages)
                self.publish()
                return decorated
            with patch.object(server, 'discover', return_value=[self.agent]), \
                 patch.object(code.Store, 'decorate_messages', changed):
                status, body = self.request(route)
                self.assertEqual(status, 200)
                self.assertNotIn('revision', body)
                self.assertNotIn('code_references', body['messages'][0])


if __name__ == '__main__':
    unittest.main()
