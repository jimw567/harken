"""Display-name preferences through the real authenticated loopback handler."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('names_http_fixture', Path(__file__).with_name('test_thread_registry.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


class NamesHTTPTests(unittest.TestCase):
    def test_auto_pin_shared_cas_export_unpin_and_restart(self):
        rows = [fixture.agent(title='Native topic one'), fixture.agent(2)]
        with tempfile.TemporaryDirectory() as directory, patch.object(server.ResponseIndex, 'scan', return_value=({}, {})):
            with fixture.running_server(directory, rows, discover_all=True) as request:
                code, listing = request()
                self.assertEqual(code, 200)
                self.assertTrue(listing['thread_names_enabled'])
                auto = listing['threads'][0]
                self.assertEqual(auto['title_mode'], 'auto')
                self.assertIsNone(auto['pinned_title'])
                order = listing['order_revision']
                payload = dict(thread=auto['id'], mode='pinned', title='Keep this label', revision=auto['title_revision'])
                code, changed = request('/api/thread-name', method='POST', payload=payload)
                self.assertEqual(code, 200)
                pinned = changed['threads'][0]
                self.assertEqual(pinned['title'], 'Keep this label')
                self.assertEqual(pinned['title_mode'], 'pinned')
                self.assertNotEqual(pinned['title_revision'], auto['title_revision'])
                self.assertEqual(changed['order_revision'], order)
                self.assertEqual([(t['id'], t['number']) for t in changed['threads']], [(t['id'], t['number']) for t in listing['threads']])
                self.assertEqual(request('/api/thread-name', method='POST', payload=payload)[0], 409)
                shared = request()[1]['threads'][0]
                self.assertEqual(shared, pinned)
                for secret in ('session', 'terminal', 'conversation', 'response_token'):
                    self.assertNotIn(secret, shared)
                exported = json.loads((Path(directory) / 'thread-map.json').read_text())
                self.assertEqual(exported['threads'][0]['title'], 'Keep this label')
                self.assertEqual(exported['order_revision'], order)
                rows[0] = dict(rows[0], title='Native topic two')
                self.assertEqual(request()[1]['threads'][0]['title'], 'Keep this label')
            with fixture.running_server(directory, rows, discover_all=True) as request:
                pinned = request()[1]['threads'][0]
                self.assertEqual(pinned['title'], 'Keep this label')
                payload = dict(thread=pinned['id'], mode='auto', title=None, revision=pinned['title_revision'])
                code, changed = request('/api/thread-name', method='POST', payload=payload)
                self.assertEqual(code, 200)
                self.assertEqual(changed['threads'][0]['title'], 'Native topic two')
                rows[0] = dict(rows[0], title='Native topic three')
                self.assertEqual(request()[1]['threads'][0]['title'], 'Native topic three')
                self.assertEqual(request()[1]['order_revision'], order)

    def test_auto_tracks_observed_title_changes_not_status(self):
        rows = [fixture.agent(title='Native', _native_title='Native', _herdr_title='Initial')]
        with tempfile.TemporaryDirectory() as directory, patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), \
             fixture.running_server(directory, rows, discover_all=True) as request:
            def poll(expected, **changes):
                rows[0].update(changes)
                if '_native_title' in changes:
                    rows[0]['title'] = changes['_native_title'] or 'Saved fallback'
                code, data = request()
                self.assertEqual(code, 200)
                thread = data['threads'][0]
                self.assertEqual(thread['title'], expected)
                self.assertFalse({'_native_title','_herdr_title'} & thread.keys())
                exported = json.loads((Path(directory)/'thread-map.json').read_text())
                self.assertEqual(exported['threads'][0]['title'], expected)
                return thread
            def save(thread, title):
                payload = dict(thread=thread['id'], mode='pinned' if title else 'auto', title=title,
                               revision=thread['title_revision'])
                code, data = request('/api/thread-name', method='POST', payload=payload)
                self.assertEqual(code, 200)
                return data['threads'][0]
            original = poll('Initial')  # An existing label is used on first sight.
            poll('Initial', status='working')
            poll('Renamed', _native_title='Renamed')
            poll('Native', _native_title='Native', _herdr_title=None)
            poll('Temporary', _herdr_title='Temporary')
            poll('Temporary', status='working')
            poll('Temporary', _native_title=None)
            poll('Temporary', _native_title='Native')
            poll('New topic', _native_title='New topic')
            poll('New topic', status='idle')
            poll('Second', _herdr_title='Second')
            poll('New topic', _herdr_title=None)
            poll('Second', _herdr_title='Second')
            current = poll('Both', _native_title='Both', _herdr_title='Changed together')
            self.assertEqual(original['title_revision'], current['title_revision'])
            pinned = save(current, 'Pinned')
            poll('Pinned', _herdr_title='While pinned')
            self.assertEqual(save(pinned, None)['title'], 'While pinned')
            poll('Both', session='00000000-0000-4000-8000-999999999999')
            poll('New display', _herdr_title='New display')
            poll('Both', terminal='replacement')

    def test_restart_keeps_existing_label_until_a_native_change(self):
        rows = [fixture.agent(title='Native', _native_title='Native', _herdr_title='Label')]
        with tempfile.TemporaryDirectory() as directory, patch.object(server.ResponseIndex, 'scan', return_value=({}, {})):
            for changes, expected in (({}, 'Label'), ({}, 'Label'), ({'_native_title':'Later', 'title':'Later'}, 'Later')):
                with fixture.running_server(directory, rows, discover_all=True) as request:
                    self.assertEqual(request()[1]['threads'][0]['title'], 'Label')
                    rows[0].update(changes)
                    self.assertEqual(request()[1]['threads'][0]['title'], expected)
                    rows[0]['_herdr_title'] = None
                    self.assertEqual(request()[1]['threads'][0]['title'], rows[0]['_native_title'])
                    rows[0]['_herdr_title'] = 'Label'
            with fixture.running_server(directory, rows, discover_all=True) as request:
                thread = request()[1]['threads'][0]
                payload = dict(thread=thread['id'], mode='pinned', title='Pinned', revision=thread['title_revision'])
                self.assertEqual(request('/api/thread-name', method='POST', payload=payload)[0], 200)
            with fixture.running_server(directory, rows, discover_all=True) as request:
                self.assertEqual(request()[1]['threads'][0]['title'], 'Pinned')

    def test_replacement_session_does_not_inherit_the_pane_label(self):
        titles = server.thread_names.AutoTitles()
        def observe(*agents, complete=True):
            rows = [dict(a, title=a['_native_title']) for a in agents]
            titles.observe(rows, complete)
            return [row['title'] for row in rows]
        old = fixture.agent(_native_title='Old', _herdr_title='Label')
        new = dict(old, id='e'*64, session='00000000-0000-4000-8000-999999999999', _native_title='New')
        self.assertEqual(observe(old), ['Label'])
        self.assertEqual(observe(new), ['New'])  # Discovery gives a new session a new thread ID.
        self.assertEqual(observe(dict(new, _herdr_title='New label')), ['New label'])
        for complete in (True, False):
            titles = server.thread_names.AutoTitles()
            self.assertEqual(observe(old), ['Label'])
            self.assertEqual(observe(complete=complete), [])
            self.assertEqual(observe(new), ['New'])  # Even after the pane was briefly empty.
        titles = server.thread_names.AutoTitles()
        observe(old); observe()
        self.assertEqual(observe(old), ['Label'])  # The same session returned.
        self.assertEqual(observe(old, dict(new, pane='other')), ['Label', 'Label'])

    def test_auth_origin_schema_unknown_and_changed_binding(self):
        rows = [fixture.agent()]
        with tempfile.TemporaryDirectory() as directory, patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), \
             fixture.running_server(directory, rows, discover_all=True) as request:
            original = request()[1]['threads'][0]
            payload = dict(thread=original['id'], mode='pinned', title='Pinned', revision=original['title_revision'])
            endpoint = '/api/thread-name'
            self.assertEqual(request(endpoint, False, method='POST', payload=payload)[0], 401)
            for headers in ({'Host':'foreign.example'}, {'Origin':'https://foreign.example'}, {'Sec-Fetch-Site':'cross-site'}):
                self.assertEqual(request(endpoint, method='POST', payload=payload, headers=headers)[0], 403)
            for bad in ({}, dict(payload, extra=True), dict(payload, title=''), dict(payload, title=' bad'),
                        dict(payload, mode='auto'), dict(payload, revision='bad'), dict(payload, title='x'*121), dict(payload, title='a\u200bb')):
                self.assertEqual(request(endpoint, method='POST', payload=bad)[0], 400, bad)
            raw = json.dumps(payload)[:-1] + ',"mode":"pinned"}'
            self.assertEqual(request(endpoint, method='POST', raw=raw)[0], 400)
            for headers in ({'Content-Type':'text/plain'}, {'Transfer-Encoding':'chunked'}, {'Content-Length':'2048'}):
                self.assertEqual(request(endpoint, method='POST', payload=payload, headers=headers)[0], 400)
            self.assertEqual(request(endpoint, method='POST', payload=dict(payload, thread='f'*64))[0], 404)
            code, listing = request(endpoint, method='POST', payload=payload)
            self.assertEqual(code, 200)
            saved = listing['threads'][0]
            rows[0] = dict(rows[0], session='00000000-0000-4000-8000-999999999999', title='Replacement')
            self.assertEqual(request(endpoint, method='POST', payload=dict(payload, revision=saved['title_revision']))[0], 409)
            replacement = request()[1]['threads'][0]
            self.assertEqual(replacement['title_mode'], 'auto')
            self.assertEqual(replacement['title'], 'Replacement')
            self.assertNotEqual(replacement['title_revision'], saved['title_revision'])
            rows.clear()
            self.assertEqual(request(endpoint, method='POST', payload=payload)[0], 404)

    def test_unauthorized_and_ended_agents_are_not_name_targets(self):
        one, two = fixture.agent(), fixture.agent(2, status='ended')
        rows = [one, two]
        with tempfile.TemporaryDirectory() as directory, patch.object(server.ResponseIndex, 'scan', return_value=({}, {})), \
             fixture.running_server(directory, rows, [one['session']]) as request:
            current = request()[1]['threads'][0]
            for row in (two, fixture.agent(3)):
                payload = dict(thread=row['id'], mode='pinned', title='No', revision=current['title_revision'])
                self.assertEqual(request('/api/thread-name', method='POST', payload=payload)[0], 404)


if __name__ == '__main__':
    unittest.main()
