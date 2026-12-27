"""Startup-only UI snapshots with fake listeners; no live server or CLI calls."""
from email.message import Message
from html.parser import HTMLParser
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location('ui_bundle_fixture', Path(__file__).with_name('test_connectors.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
server = fixture.server


class IndexAssets(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.urls = []
        self.revisions = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'link'):
            value = attrs.get('src' if tag == 'script' else 'href')
            if value:
                self.urls.append(value)
        if tag == 'meta' and attrs.get('name') == 'harken-ui-bundle':
            self.revisions.append(attrs.get('content'))


class UIBundleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.ConnectorTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root / 'installed'
        self.ui = self.root / 'ui'
        (self.ui / 'vendor').mkdir(parents=True)
        for route, (name, _) in server.UI_ASSETS.items():
            content = ('synthetic ' + route).encode()
            if route == '/':
                content = ('<!doctype html><html><head><meta charset="utf-8">'
                           + ''.join('<script src="./' + filename + '"></script>'
                                     if filename.endswith('.js') else '<link href="./' + filename + '">'
                                     for filename, _ in server.UI_ASSETS.values() if filename != 'index.html')
                           + '</head><body>synthetic</body></html>').encode()
            (self.ui / name).write_bytes(content)

    def handler(self):
        with patch.object(server, 'ROOT', self.root), \
             patch.object(server, 'claude_integration_installed', return_value=True):
            return self.fixture.handler()

    def request(self, handler, path, *, headers=None, authorized=True, host='localhost:4317'):
        request = object.__new__(handler)
        request.path = path
        request.headers = Message()
        request.headers['Host'] = host
        if authorized:
            request.headers['Authorization'] = 'Bearer ' + 'f' * 43
        for name, value in (headers or {}).items():
            request.headers[name] = value
        request.wfile = io.BytesIO()
        status, sent = [], {}
        request.send_response = lambda value: status.append(value)
        request.send_header = lambda name, value: sent.__setitem__(name, value)
        request.end_headers = lambda: None
        request.do_GET()
        body = request.wfile.getvalue()
        self.assertEqual(sent['Content-Length'], str(len(body)))
        self.assertEqual(sent['Cache-Control'], 'no-store')
        self.assertEqual(sent['X-Content-Type-Options'], 'nosniff')
        self.assertIn("script-src 'self'", sent['Content-Security-Policy'])
        return status[0], sent, body

    def health(self, handler):
        status, headers, raw = self.request(handler, '/api/health')
        self.assertEqual(status, 200)
        health = json.loads(raw)
        self.assertEqual(headers['X-Harken-UI-Bundle'], health['ui_bundle_revision'])
        return health

    def test_running_snapshot_survives_disk_edits_deletes_and_new_assets(self):
        handler = self.handler()
        before = {route: self.request(handler, route) for route in server.UI_ASSETS}
        revision = self.health(handler)['ui_bundle_revision']
        for _, (name, _) in server.UI_ASSETS.items():
            (self.ui / name).unlink()
        (self.ui / 'app.js').write_bytes(b'new development edit')
        (self.ui / 'unlisted.js').write_bytes(b'not an installed route')
        with patch.object(server.os, 'open', side_effect=AssertionError('No request-time file reads')), \
             patch.object(Path, 'read_bytes', side_effect=AssertionError('No request-time file reads')):
            for route in server.UI_ASSETS:
                self.assertEqual(self.request(handler, route), before[route])
            self.assertEqual(self.health(handler)['ui_bundle_revision'], revision)
            self.assertEqual(self.request(handler, '/unlisted.js')[0], 404)
        fresh = self.handler()
        self.assertNotEqual(self.health(fresh)['ui_bundle_revision'], revision)
        self.assertEqual(self.request(fresh, '/app.js')[2], b'new development edit')
        self.assertEqual(self.request(fresh, '/style.css')[0], 404)

    def test_index_assets_share_revision_and_conditional_requests_never_mix_cache(self):
        handler = self.handler()
        health = self.health(handler)
        revision = health['ui_bundle_revision']
        self.assertRegex(revision, r'^[a-f0-9]{64}$')
        self.assertEqual(health['server_version'], '0.4.0')
        self.assertEqual(health['protocol_version'], 1)
        _, _, index = self.request(handler, '/')
        parsed = IndexAssets(index.decode())
        self.assertEqual(parsed.revisions, [revision])
        self.assertEqual(len(parsed.urls), len(server.UI_ASSETS) - 1)
        for route, (_, kind) in server.UI_ASSETS.items():
            with self.subTest(route=route):
                status, headers, raw = self.request(handler, route + '?bundle=' + revision,
                    headers={'If-None-Match': '"stale"', 'If-Modified-Since': 'Wed, 01 Jan 2031 00:00:00 GMT'})
                self.assertEqual(status, 200)
                self.assertEqual(headers['X-Harken-UI-Bundle'], revision)
                self.assertEqual(headers['Content-Type'], kind)
                self.assertNotIn('ETag', headers)
                self.assertNotIn('Last-Modified', headers)
                if route != '/':
                    self.assertEqual(raw, (self.ui / server.UI_ASSETS[route][0]).read_bytes())
        for url in parsed.urls:
            self.assertTrue(url.endswith('?bundle=' + revision))
            self.assertEqual(self.request(handler, '/' + url.removeprefix('./'))[0], 200)

    def test_revision_mismatch_missing_files_and_exact_route_allowlist(self):
        (self.ui / 'code-viewer.js').unlink()
        handler = self.handler()
        revision = self.health(handler)['ui_bundle_revision']
        self.assertEqual(self.request(handler, '/code-viewer.js')[0], 404)
        (self.ui / 'code-viewer.js').write_bytes(b'late install cannot hotreload')
        self.assertEqual(self.request(handler, '/code-viewer.js?bundle=' + revision)[0], 404)
        for route in server.UI_ASSETS:
            if route == '/code-viewer.js':
                continue
            with self.subTest(route=route):
                status, headers, raw = self.request(handler, route + '?bundle=' + '0' * 64)
                self.assertEqual(status, 409)
                self.assertEqual(headers['X-Harken-UI-Bundle'], revision)
                self.assertIn('Reload', json.loads(raw)['error'])
        for query in ('?bundle=', '?bundle=bad', '?bundle=' + revision + 'x'):
            self.assertEqual(self.request(handler, '/app.js' + query)[0], 409)
        for query in ('?bundle=' + revision + '&bundle=' + revision, '?other=x',
                      '?bundle=' + revision + '&other=x', '?bundle', '#fragment'):
            self.assertEqual(self.request(handler, '/app.js' + query)[0], 400)
        for path in ('/index.html', '/server.py', '/vendor/', '/vendor/../app.js', '/../app.js',
                     '/%2e%2e/app.js', '/vendor/%2e%2e/app.js', '/APP.js', '//app.js', '/app.js/extra'):
            self.assertEqual(self.request(handler, path)[0], 404, path)
        self.assertEqual(self.request(handler, '/', authorized=False)[0], 200)
        self.assertEqual(self.request(handler, '/api/health', authorized=False)[0], 401)
        self.assertEqual(self.request(handler, '/', host='foreign.example')[0], 403)

    def post(self, handler, path, revisions=(), *, authorized=True, host='localhost:4317', origin=None):
        request = object.__new__(handler)
        request.path = path
        request.headers = Message()
        request.headers['Host'] = host
        if authorized:
            request.headers['Authorization'] = 'Bearer ' + 'f' * 43
        if origin is not None:
            request.headers['Origin'] = origin
        for revision in revisions:
            request.headers['X-Harken-UI-Bundle'] = revision
        request.headers['Content-Type'] = 'application/json'
        request.headers['Content-Length'] = '2'
        request.rfile = Mock()
        request.rfile.read.return_value = b'{}'
        request.connection = Mock()
        request.wfile = io.BytesIO()
        status, headers = [], {}
        request.send_response = lambda value: status.append(value)
        request.send_header = lambda name, value: headers.__setitem__(name, value)
        request.end_headers = lambda: None
        request.do_POST()
        return status[0], headers, json.loads(request.wfile.getvalue()), request

    def test_stale_or_ambiguous_post_header_refuses_before_any_body_or_side_effect(self):
        handler = self.handler()
        revision = self.health(handler)['ui_bundle_revision']
        invalid = [('0' * 64,), ('',), ('bad',), (revision.upper(),), (' ' + revision,),
                   (revision + ' ',), (revision + ', ' + revision,), (revision, revision),
                   (revision, '0' * 64)]
        routes = ['/api/send', '/api/model', '/api/interrupt', '/api/reconcile',
                  '/api/project-prs/action', '/api/thread-name', '/api/thread-activity',
                  '/api/thread-order', '/api/music/settings', '/api/music/upload',
                  '/api/dictation', '/api/speech', '/api/attachments', '/api/queue']
        def private_bytes():
            return {str(path.relative_to(self.fixture.root)): path.read_bytes()
                    for path in self.fixture.root.rglob('*') if path.is_file()}
        before = private_bytes()
        with patch.object(server, 'discover', side_effect=AssertionError('No discovery')), \
             patch.object(server, 'run', side_effect=AssertionError('No CLI dispatch')), \
             patch.object(server.subprocess, 'run', side_effect=AssertionError('No subprocess')), \
             patch.object(server.SubmissionJournal, 'connect', side_effect=AssertionError('No journal writes')), \
             patch.object(server.connector_views.Store, 'acknowledge_action', side_effect=AssertionError('No action ack')), \
             patch.object(server.music_library.Store, 'update', side_effect=AssertionError('No settings write')), \
             patch.object(server.music_library.Store, 'upload', side_effect=AssertionError('No upload')):
            for route in routes:
                for values in invalid:
                    with self.subTest(route=route, values=values):
                        status, headers, body, request = self.post(handler, route, values)
                        self.assertEqual(status, 409)
                        self.assertEqual(headers['X-Harken-UI-Bundle'], revision)
                        self.assertEqual(headers['Cache-Control'], 'no-store')
                        self.assertIn('Reload', body['error'])
                        self.assertTrue(request.close_connection)
                        request.rfile.read.assert_not_called()
                        request.connection.settimeout.assert_not_called()
        self.assertEqual(private_bytes(), before)

    def test_post_matching_or_legacy_header_preserves_existing_auth_and_dispatch_gates(self):
        handler = self.handler()
        revision = self.health(handler)['ui_bundle_revision']
        for values in ((), (revision,)):
            with self.subTest(values=values), \
                 patch.object(server, 'discover', return_value=[]), \
                 patch.object(server.SubmissionJournal, 'send', return_value={'state': 'fixture'}) as send:
                status, _, body, request = self.post(handler, '/api/send', values)
                self.assertEqual(status, 200)
                self.assertEqual(body, {'submission': {'state': 'fixture'}})
                request.rfile.read.assert_called_once_with(2)
                send.assert_called_once()
        for arguments, expected in (({'authorized': False}, 401), ({'host': 'foreign.example'}, 403),
                                    ({'origin': 'https://foreign.example'}, 403)):
            status, _, _, request = self.post(handler, '/api/send', ('0' * 64,), **arguments)
            self.assertEqual(status, expected)
            request.rfile.read.assert_not_called()

    def test_capture_revision_is_deterministic_raw_content_bound_and_immutable(self):
        revision, assets = server.capture_ui_bundle(self.ui)
        self.assertEqual(server.capture_ui_bundle(self.ui), (revision, assets))
        with self.assertRaises(TypeError):
            assets['/app.js'] = (b'client edit', 'text/javascript')
        (self.ui / 'app.js').write_bytes(b'changed app')
        changed, _ = server.capture_ui_bundle(self.ui)
        self.assertNotEqual(changed, revision)
        (self.ui / 'favicon.png').unlink()
        missing, _ = server.capture_ui_bundle(self.ui)
        self.assertNotEqual(missing, changed)
        self.assertEqual(assets['/app.js'][0], b'synthetic /app.js')

    def test_capture_caps_and_changed_files_fail_startup(self):
        with patch.object(server, 'UI_ASSET_MAX_BYTES', 2):
            with self.assertRaisesRegex(ValueError, 'size limit'):
                server.capture_ui_bundle(self.ui)
        with patch.object(server, 'UI_BUNDLE_MAX_BYTES', 2):
            with self.assertRaisesRegex(ValueError, 'size limit'):
                server.capture_ui_bundle(self.ui)
        original = server.os.open
        def edit_during_capture(path, flags, *args, **kwargs):
            if Path(path).name == 'app.js':
                (self.ui / 'index.html').write_bytes(b'concurrent development edit')
            return original(path, flags, *args, **kwargs)
        with patch.object(server.os, 'open', side_effect=edit_during_capture):
            with self.assertRaisesRegex(ValueError, 'changed during startup'):
                server.capture_ui_bundle(self.ui)

    def test_repository_index_references_are_all_captured_and_revision_pinned(self):
        revision, assets = server.capture_ui_bundle(server.ROOT / 'ui')
        parsed = IndexAssets(assets['/'][0].decode())
        self.assertEqual(parsed.revisions, [revision])
        for url in parsed.urls:
            route, separator, query = url.removeprefix('./').partition('?')
            self.assertIn('/' + route, assets, url)
            self.assertEqual((separator, query), ('?', 'bundle=' + revision), url)


if __name__ == '__main__':
    unittest.main()
