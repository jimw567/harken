"""Isolated HTTP policy tests: no real Herdr, audio, or prompts."""
import argparse
import contextlib
import private_http
import importlib.util
import io
import json
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('mobile_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class OriginTests(unittest.TestCase):
    def test_cli_requires_private_state_and_has_no_read_only_mode(self):
        with patch.object(server, 'serve') as start, patch('sys.stderr', io.StringIO()):
            for args in (['harken-server', '--discover'],
                         ['harken-server', '--discover', '--state-dir', '/fixture/state', '--enable-send']):
                with self.subTest(args=args), patch('sys.argv', args), self.assertRaises(SystemExit) as error:
                    server.main()
                self.assertEqual(error.exception.code, 2)
            start.assert_not_called()
            for flags, enabled in (([], False), (['--input-relay'], True)):
                argv = ['harken-server', '--discover', '--state-dir', '/fixture/state', *flags]
                with self.subTest(flags=flags), patch('sys.argv', argv):
                    start.reset_mock()
                    server.main()
                    start.assert_called_once_with(
                        4317, set(), True, state_dir='/fixture/state', public=None, qr=False,
                        qr_file=None, connectors_config=None, rotate_token=False, show_token=False,
                        relay_input=enabled)

    def test_invalid_state_fails_before_binding_instead_of_read_only_fallback(self):
        with patch.object(server, 'PrivateHTTPServer') as listener:
            for directory in (None, '', 'relative-state'):
                with self.subTest(directory=directory), self.assertRaises(ValueError):
                    server.serve(4317, set(), state_dir=directory)
            listener.assert_not_called()

    def test_normalization(self):
        self.assertEqual(server.public_origin('https://Host.Example:443'), 'https://host.example')
        self.assertEqual(server.public_origin('https://[::1]:8443'), 'https://[::1]:8443')
        self.assertEqual(server.public_origin('https://192.0.2.1'), 'https://192.0.2.1')

    def test_invalid(self):
        for value in ['http://host', 'https://host/', 'https://host/x', 'https://host?', 'https://host#',
                      'https://u@host', 'https://u:p@host', 'https://*.example', 'https://host:0',
                      'https://host:65536', 'https://host:', 'https://host:abc', 'https://host%2eexample',
                      'https://host\\x', ' https://host', 'https://host\n', 'https://-host',
                      'https://a..b', 'https://127.1', 'https://[::1', 'https://[::1]junk', 'https://[::1]junk:443',
                      'https://host.', 'https://host/#token=x']:
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                server.public_origin(value)

    def test_qr_ascii_and_exact_private_url(self):
        from unittest.mock import Mock
        module = Mock()
        module.QRCode.return_value.get_matrix.return_value = [[False, True], [True, False]]
        url = 'https://phone.example:8443/#token=test-only-token'
        with contextlib.redirect_stdout(io.StringIO()) as output:
            server.terminal_qr(url, module)
        module.QRCode.assert_called_once_with(border=4)
        module.QRCode.return_value.add_data.assert_called_once_with(url)
        self.assertEqual(output.getvalue(), '  ##\n##  \n')
        self.assertTrue(output.getvalue().isascii())

    def test_qr_file_private_overwrite_and_symlink_rejected(self):
        import tempfile, pathlib, stat
        import qrcode
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / 'phone.svg'
            server.save_qr_svg('http://localhost:4317/#token=first-fixture', qrcode, path)
            first = path.read_text()
            server.save_qr_svg('http://localhost:4317/#token=second-fixture', qrcode, path)
            self.assertNotEqual(first, path.read_text())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            link = pathlib.Path(folder) / 'link.svg'; link.symlink_to(path)
            with self.assertRaises(ValueError):
                server.save_qr_svg('fixture', qrcode, link)

    def test_qr_prerequisites_before_binding(self):
        with patch.object(server, 'PrivateHTTPServer') as listener:
            with patch.dict('sys.modules', {'qrcode': None}):
                for public in (None, 'https://phone.example'):
                    with self.assertRaisesRegex(ValueError, 'optional harken-server'):
                        server.serve(4317, set(), state_dir='/unused/fixture', public=public, qr=True)
            listener.assert_not_called()

    def test_disconnected_response_is_not_replied_to_again(self):
        from unittest.mock import Mock
        captured = []
        def capture_handler(address, handler):
            captured.append(handler)
            raise RuntimeError('handler captured before binding')
        with tempfile.TemporaryDirectory() as directory, patch.object(server, 'PrivateHTTPServer', side_effect=capture_handler):
            with self.assertRaisesRegex(RuntimeError, 'handler captured'):
                server.serve(4317, set(), state_dir=directory)
        handler_type = captured[0]
        for stage in ('headers', 'body'):
            for error in (BrokenPipeError, ConnectionResetError, TimeoutError):
                with self.subTest(stage=stage, error=error):
                    handler = handler_type.__new__(handler_type)
                    handler.send_response = Mock()
                    handler.send_header = Mock()
                    handler.end_headers = Mock()
                    handler.wfile = Mock()
                    target = handler.end_headers if stage == 'headers' else handler.wfile.write
                    target.side_effect = error('client disconnected')
                    handler.reply(200, {'status': 'ok'})
                    self.assertTrue(handler.close_connection)
                    handler.send_response.assert_called_once_with(200)
                    target.assert_called_once()
                    if stage == 'headers':
                        handler.wfile.write.assert_not_called()

    def test_skill_policy_is_authenticated_server_configuration(self):
        original = server.PrivateHTTPServer
        original_serve = original.serve_forever
        ready = threading.Event()
        captured = []
        def factory(*args):
            instance = private_http.listener(server, original, directory, *args); captured.append(instance); return instance
        def serving(instance):
            ready.set(); original_serve(instance, poll_interval=0.01)
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.json'
            config.write_text('{"allowed_skills":["/pr","/plugin:review"]}'); config.chmod(0o600)
            with patch.object(server, 'PrivateHTTPServer', side_effect=factory), \
                 patch.object(original, 'serve_forever', serving), \
                 patch.object(server, 'discover', return_value=[]), \
                 patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43), \
                 patch.object(server, 'claude_integration_installed', return_value=True), \
                 patch.object(server.subprocess, 'run', side_effect=AssertionError('No real subprocess')), \
                 contextlib.redirect_stdout(io.StringIO()):
                worker = threading.Thread(target=server.serve, args=(4317, set()), kwargs={'state_dir':directory})
                worker.start(); self.assertTrue(ready.wait(5))
                port = captured[0].server_port
                try:
                    for authorized in (False, True):
                        connection = private_http.Connection(captured[0])
                        connection.request('GET', '/api/threads', headers={'Authorization':'Bearer ' + 'f' * 43} if authorized else {})
                        response = connection.getresponse(); body = response.read(); connection.close()
                        self.assertEqual(response.status, 200 if authorized else 401)
                        if authorized:
                            self.assertEqual(json.loads(body)['allowed_skills'], ['/plugin:review','/pr'])
                            for obsolete in ('send_enabled', 'interrupt_enabled', 'busy_send_enabled'):
                                self.assertNotIn(obsolete, json.loads(body))
                            self.assertTrue((Path(directory) / 'submissions.sqlite3').is_file())
                            self.assertEqual((Path(directory) / 'submissions.sqlite3').stat().st_mode & 0o777, 0o600)
                            self.assertNotIn('queue_enabled', json.loads(body))
                        else:
                            self.assertNotIn(b'/pr', body)
                    # Retired queue calls never read legacy payloads or dispatch.
                    for method in ('GET', 'POST'):
                        for auth, expected in ((False, 401), (True, 410)):
                            connection = private_http.Connection(captured[0])
                            connection.request(method, '/api/queue' + ('?thread=' + 'a'*64 if method == 'GET' else ''), headers={'Authorization':'Bearer ' + 'f' * 43} if auth else {})
                            response = connection.getresponse(); body = response.read(); connection.close()
                            self.assertEqual(response.status, expected)
                    for auth, origin, expected in [(False, None, 401), (True, 'https://foreign.example', 403), (True, f'http://127.0.0.1:{port}', 200)]:
                        connection = private_http.Connection(captured[0])
                        headers = {'Content-Type':'application/json'}
                        if auth:
                            headers['Authorization'] = 'Bearer ' + 'f' * 43
                        if origin:
                            headers['Origin'] = origin
                        payload = json.dumps({'thread':'a'*64,'request_id':'00000000-0000-4000-8000-000000000001'})
                        # Rejected requests must be answered from headers alone. Do not
                        # race a second write against the server closing the socket.
                        headers['Content-Length'] = str(len(payload))
                        connection.request('POST', '/api/interrupt', body=payload if expected == 200 else None, headers=headers)
                        response = connection.getresponse(); body = response.read(); connection.close()
                        self.assertEqual(response.status, expected)
                        if expected == 200:
                            self.assertEqual(json.loads(body)['interrupt']['state'], 'rejected')
                finally:
                    captured[0].shutdown(); worker.join(5)
                    self.assertFalse(worker.is_alive())

    def test_busy_direct_send_http_and_unknown_no_replay(self):
        import uuid
        original = server.PrivateHTTPServer
        original_serve = original.serve_forever
        ready, captured = threading.Event(), []
        agent = dict(id='a'*64, session=str(uuid.uuid4()), server='fixture', pane='p1', terminal='t1', status='working')
        current = dict(agent='claude', pane_id='p1', terminal_id='t1', agent_session={'kind':'id','value':agent['session']}, agent_status='working')
        attempts = []
        def query(*args):
            if 'prompt' in args:
                attempts.append(args)
                if args[-1] == 'Uncertain fixture':
                    raise server.subprocess.TimeoutExpired('fixture', 1)
            return {'agent':current}
        def factory(*args):
            instance = private_http.listener(server, original, directory, *args); captured.append(instance); return instance
        def serving(instance):
            ready.set(); original_serve(instance, poll_interval=0.01)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'fixture.jsonl'; source.write_text('')
            with patch.object(server, 'PrivateHTTPServer', side_effect=factory), \
                 patch.object(original, 'serve_forever', serving), \
                 patch.object(server, 'discover', return_value=[agent]), \
                 patch.object(server, 'transcript', return_value=source), \
                 patch.object(server, 'run', side_effect=query), \
                 patch.object(server.secrets, 'token_urlsafe', return_value='f' * 43), \
                 patch.object(server, 'claude_integration_installed', return_value=True), \
                 contextlib.redirect_stdout(io.StringIO()):
                worker = threading.Thread(target=server.serve, args=(4317, {agent['session']}), kwargs={'state_dir':directory})
                worker.start(); self.assertTrue(ready.wait(5))
                def send(payload):
                    connection = private_http.Connection(captured[0])
                    connection.request('POST', '/api/send', body=json.dumps(payload), headers={'Authorization':'Bearer ' + 'f' * 43,'Content-Type':'application/json'})
                    response = connection.getresponse(); body = json.loads(response.read()); connection.close()
                    self.assertEqual(response.status, 200)
                    return body['submission']['state']
                try:
                    first = dict(thread=agent['id'], request_id=str(uuid.uuid4()), text='First busy fixture')
                    self.assertEqual(send(first), 'accepted')
                    self.assertEqual(send(first), 'accepted')
                    self.assertEqual(send(dict(first, request_id=str(uuid.uuid4()), text='Second busy fixture')), 'accepted')
                    uncertain = dict(first, request_id=str(uuid.uuid4()), text='Uncertain fixture')
                    self.assertEqual(send(uncertain), 'unknown')
                    self.assertEqual(send(uncertain), 'unknown')
                    self.assertEqual(send(dict(first, request_id=str(uuid.uuid4()), text='Blocked by uncertainty')), 'rejected')
                    self.assertEqual(len(attempts), 3)
                    self.assertTrue(all(args[:5] == ('--session','fixture','agent','prompt','p1') for args in attempts))
                finally:
                    captured[0].shutdown(); worker.join(5)
                    self.assertFalse(worker.is_alive())

    def test_voice_gateway_is_explicit_and_speech_endpoint_keeps_http_policy(self):
        from email.message import Message
        from unittest.mock import Mock
        captured = []
        class FakeServer:
            server_port = 4317
            def __init__(self, address, handler):
                captured.append(handler)
            def serve_forever(self):
                pass
            def server_close(self):
                pass
        gateway = {'url': 'wss://gateway.example.com/v1/realtime', 'key': 'private-fixture-key', 'model': 'm-1'}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(server, 'PrivateHTTPServer', FakeServer), \
             patch.object(server, 'claude_integration_installed', return_value=True), \
             patch.object(server.subprocess, 'run', side_effect=AssertionError('No real subprocess')), \
             patch.object(server.dictation, '_gateway', None), \
             patch.object(server.dictation, 'speak') as speak, \
             contextlib.redirect_stdout(io.StringIO()):
            server.serve(4317, set(), state_dir=directory)
            self.assertIsNone(server.dictation._gateway)
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({'voice_gateway': gateway})); config.chmod(0o600)
            server.serve(4317, set(), state_dir=directory)
            self.assertEqual(server.dictation._gateway['url'], gateway['url'])
            self.assertEqual(server.dictation._gateway['model'], gateway['model'])
            token = (Path(directory) / 'auth-token').read_text().strip()
            def listing_instance():
                handler = captured[-1].__new__(captured[-1])
                handler.path = '/api/dictation/providers'
                handler.headers = Message()
                handler.headers['Host'] = 'localhost:4317'
                handler.headers['Authorization'] = 'Bearer ' + token
                handler.reply = lambda status, data: data
                return handler.do_GET()['voice_instance']
            instance = listing_instance()
            payload = {'provider': 'gateway', 'text': 'Synthetic read-back only'}
            encoded = json.dumps(dict(payload, voice_instance=instance)).encode()
            def request(auth=True, origin=None, body=encoded, content_type='application/json', path='/api/speech'):
                handler = captured[-1].__new__(captured[-1])
                handler.path = path
                handler.headers = Message()
                handler.headers['Host'] = 'localhost:4317'
                handler.headers['Content-Type'] = content_type
                handler.headers['Content-Length'] = str(len(body))
                if auth:
                    handler.headers['Authorization'] = 'Bearer ' + token
                if origin is not None:
                    handler.headers['Origin'] = origin
                handler.connection = Mock()
                handler.rfile = io.BytesIO(body)
                replies = []
                handler.reply = lambda status, data: replies.append((status, data))
                handler.do_POST()
                return replies[0]
            self.assertEqual(request(auth=False)[0], 401)
            self.assertEqual(request(origin='https://foreign.example')[0], 403)
            self.assertEqual(request(content_type='text/plain')[0], 400)
            self.assertEqual(request(body=b'x' * (server.dictation.SPEECH_MAX_BODY + 1))[0], 400)
            speak.assert_not_called()
            speak.return_value = {'provider': 'gateway', 'mime': 'audio/wav', 'audio_base64': 'fixture'}
            self.assertEqual(request(origin='http://localhost:4317'), (200, speak.return_value))
            speak.assert_called_once_with(payload)
            speak.side_effect = server.dictation.Unavailable('Private provider failure')
            status, data = request()
            self.assertEqual(status, 503)
            self.assertNotIn('Private provider failure', json.dumps(data))
            # Same account, token and provider ID, but a new server lifetime.
            server.serve(4317, set(), state_dir=directory)
            self.assertNotEqual(listing_instance(), instance)
            speak.reset_mock()
            with patch.object(server.dictation, 'transcribe') as transcribe:
                for path in ('/api/speech', '/api/dictation'):
                    for body in (encoded, json.dumps(payload).encode()):
                        self.assertEqual(request(path=path, body=body)[0], 409)
                transcribe.assert_not_called()
                speak.assert_not_called()
                transcribe.return_value = {'text': 'Synthetic'}
                clip = {'provider': 'gateway', 'audio_base64': 'AAAA'}
                current = json.dumps(dict(clip, voice_instance=listing_instance())).encode()
                self.assertEqual(request(path='/api/dictation', body=current)[0], 200)
                transcribe.assert_called_once_with(clip)
            config.unlink()
            server.serve(4317, set(), state_dir=directory)
            self.assertIsNone(server.dictation._gateway)

    def test_real_http(self):
        original = server.PrivateHTTPServer
        original_serve = original.serve_forever
        for public in [None, 'https://phone.example:8443']:
            ready = threading.Event()
            captured = []
            def factory(*args):
                instance = private_http.listener(server, original, directory, *args)
                captured.append(instance)
                return instance
            def serving(instance):
                ready.set()
                original_serve(instance, poll_interval=0.01)
            with tempfile.TemporaryDirectory() as directory, \
                 patch.object(server, 'PrivateHTTPServer', side_effect=factory), \
                 patch.object(original, 'serve_forever', serving), \
                 patch.object(server.secrets, 'token_urlsafe', return_value='t' * 43), \
                 patch.object(server, 'claude_integration_installed', return_value=True), \
                 patch.object(server.subprocess, 'run', side_effect=AssertionError('No real subprocess')), \
                 patch.object(server.dictation, 'transcribe', side_effect=AssertionError('No audio')), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                worker = threading.Thread(target=server.serve, args=(4317, set()), kwargs={'public': public, 'state_dir': directory})
                worker.start()
                self.assertTrue(ready.wait(5))
                port = captured[0].server_port
                def request(method, path, extra=None, auth=True):
                    headers = {'Authorization': 'Bearer ' + 't' * 43} if auth else {}
                    headers.update(extra or {})
                    conn = private_http.Connection(captured[0])
                    conn.request(method, path, headers=headers)
                    response = conn.getresponse()
                    result = response.status, dict(response.getheaders()), response.read()
                    conn.close()
                    return result
                try:
                    self.assertIn((public or f'http://127.0.0.1:{port}') + '/', output.getvalue())
                    self.assertNotIn('#token=', output.getvalue())
                    self.assertNotIn('t' * 43, output.getvalue())
                    for origin in [f'http://127.0.0.1:{port}', f'http://localhost:{port}'] + ([public] if public else []):
                        self.assertEqual(request('POST', '/api/send', {'Origin': origin})[0], 400)  # Allowed origin; missing bounded JSON body.
                        self.assertIn(b'Bounded JSON', request('POST', '/api/send', {'Origin': origin})[2])
                    for origin in ['null', '', 'https://evil.example', 'http://phone.example:8443',
                                   f'http://localhost:{port+1}', 'https://phone.example:8443/']:
                        self.assertIn(b'Cross-origin', request('POST', '/api/send', {'Origin': origin})[2])
                    self.assertIn(b'Bounded JSON', request('POST', '/api/send')[2])
                    self.assertIn(b'Cross-origin', request('POST', '/api/send', {'Sec-Fetch-Mode': 'cors'})[2])
                    self.assertEqual(request('POST', '/api/send', {'Origin': f'http://evil:{port}', 'Host': f'evil:{port}'})[0], 403)
                    self.assertEqual(request('GET', '/', {'Host': 'evil.example'})[0], 403)
                    self.assertEqual(request('GET', '/api/health?token=test-only-token', auth=False)[0], 401)
                    self.assertEqual(request('POST', '/api/send', auth=False)[0], 401)
                    status, headers, body = request('GET', '/api/health')
                    self.assertEqual(status, 200)
                    self.assertEqual(json.loads(body)['mode'], 'coordinated')
                    self.assertNotIn('capabilities', json.loads(body))
                    self.assertEqual(headers['Permissions-Policy'], 'microphone=(self), camera=(), geolocation=()')
                    self.assertNotIn('Strict-Transport-Security', headers)
                    self.assertNotIn('Access-Control-Allow-Origin', headers)
                    if public:
                        self.assertEqual(request('GET', '/api/health', {'Host': 'phone.example:8443'})[0], 200)
                    self.assertIn(b'Cross-origin', request('POST', '/api/send', {'Origin': 'https://evil.example', 'X-Forwarded-Proto': 'https'})[2])
                finally:
                    captured[0].shutdown()
                    worker.join(5)
                    self.assertFalse(worker.is_alive())


if __name__ == '__main__':
    unittest.main()
