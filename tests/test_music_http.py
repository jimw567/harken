"""Private server music endpoints with synthetic WAV bytes only."""
import contextlib
import http.client
import private_http
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
from urllib.parse import urlencode

spec = importlib.util.spec_from_file_location('music_http_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class MusicHTTPTests(unittest.TestCase):
    def test_authenticated_upload_settings_restart_and_audio_range(self):
        original = server.PrivateHTTPServer
        original_serve = original.serve_forever
        token = 'f' * 43
        raw = b'RIFF' + (64).to_bytes(4, 'little') + b'WAVE' + b'\0' * 60
        uid = str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as directory:
            for iteration in range(2):
                ready, captured = threading.Event(), []
                def factory(*args):
                    instance = private_http.listener(server, original, directory, *args); captured.append(instance); return instance
                def serving(instance):
                    ready.set(); original_serve(instance, poll_interval=0.01)
                with patch.object(server, 'PrivateHTTPServer', side_effect=factory), patch.object(original, 'serve_forever', serving), \
                     patch.object(server, 'discover', return_value=[]), patch.object(server, 'claude_integration_installed', return_value=True), \
                     patch.object(server.secrets, 'token_urlsafe', return_value=token), contextlib.redirect_stdout(io.StringIO()):
                    worker = threading.Thread(target=server.serve, args=(4317,set()), kwargs={'state_dir':directory})
                    worker.start(); self.assertTrue(ready.wait(5))
                    def request(method, path, body=None, auth=True, headers=None):
                        values = {'Authorization':'Bearer '+token} if auth else {}
                        values.update(headers or {})
                        conn = private_http.Connection(captured[0])
                        conn.request(method, path, body=body, headers=values)
                        response = conn.getresponse(); data=response.read(); code=response.status; result_headers=dict(response.getheaders());conn.close()
                        return code, data, result_headers
                    try:
                        for path in ('/api/music','/api/music/audio/'+uid):
                            self.assertEqual(request('GET',path,auth=False)[0],401)
                        if not iteration:
                            query = '/api/music/upload?'+urlencode({'upload_id':uid,'name':'Fixture.wav','mime':'audio/wav'})
                            for headers, code in [({'Origin':'https://foreign.example'},403),({'Sec-Fetch-Site':'cross-site'},403)]:
                                self.assertEqual(request('POST',query,raw,headers={'Content-Type':'application/octet-stream',**headers})[0],code)
                            code, body, _ = request('POST',query,raw,headers={'Content-Type':'application/octet-stream'})
                            self.assertEqual(code,200); result=json.loads(body);self.assertEqual(result['track']['id'],uid)
                            with patch.object(server.music_library, 'UPLOAD_SECONDS', 0):
                                self.assertEqual(request('POST',query,raw,headers={'Content-Type':'application/octet-stream'})[0],408)
                            # The timeout releases the sole slot; a fresh explicit
                            # retry is admitted and preserves idempotency.
                            self.assertEqual(request('POST',query,raw,headers={'Content-Type':'application/octet-stream'})[0],200)
                            code, body, _ = request('GET','/api/music'); self.assertEqual(code,200);library=json.loads(body)
                            settings={k:library[k] for k in ('revision','playlist','selected','volume','enabled')};settings.update(volume=0.25,enabled=True,saved_playlists=[{'id':'11111111-1111-4111-8111-111111111111','name':'Focus','tracks':[uid]}])
                            self.assertEqual(request('POST','/api/music/settings',json.dumps(settings),headers={'Content-Type':'application/json'})[0],200)
                            self.assertEqual(request('POST','/api/music/settings',json.dumps(settings),headers={'Content-Type':'application/json'})[0],409)
                        code, body, _ = request('GET','/api/music');self.assertEqual(code,200);library=json.loads(body)
                        self.assertTrue(library['enabled']);self.assertEqual(library['volume'],0.25);self.assertEqual(library['playlist'],[uid])
                        self.assertEqual(library['saved_playlists'],[{'id':'11111111-1111-4111-8111-111111111111','name':'Focus','tracks':[uid]}])
                        code, body, headers = request('GET','/api/music/audio/'+uid,headers={'Range':'bytes=4-11'})
                        self.assertEqual(code,206);self.assertEqual(body,raw[4:12]);self.assertEqual(headers['Content-Range'],f'bytes 4-11/{len(raw)}')
                        self.assertEqual(headers['Cache-Control'],'no-store');self.assertEqual(headers['Content-Type'],'audio/wav')
                        code, body, _ = request('GET','/api/music/audio/'+uid);self.assertEqual(code,200);self.assertEqual(body,raw)
                        self.assertEqual(request('GET','/api/music/audio/'+uid,headers={'Range':'bytes=9999-'})[0],416)
                        self.assertEqual(request('GET','/api/music/audio/../../auth-token')[0],404)
                        self.assertEqual(request('GET','/api/music/audio/'+uid+'?token=no')[0],400)
                        # Storage errors before audio headers must return HTTP,
                        # not silently close the connection.
                        with patch.object(server.music_library.Store, 'open_track', side_effect=server.music_library.StorageUnavailable('private details')):
                            code, body, _ = request('GET','/api/music/audio/'+uid)
                            self.assertEqual(code,503);self.assertNotIn(b'private details',body)
                        with patch.object(server.os, 'lseek', side_effect=OSError('stream failed after headers')):
                            with self.assertRaises(http.client.IncompleteRead):
                                request('GET','/api/music/audio/'+uid)
                        if iteration:
                            (Path(directory)/'music'/(uid+'.audio')).unlink()
                            self.assertEqual(request('GET','/api/music/audio/'+uid)[0],503)
                    finally:
                        captured[0].shutdown();worker.join(5);self.assertFalse(worker.is_alive())


if __name__ == '__main__':
    unittest.main()
