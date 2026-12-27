"""Synthetic Unix listeners only. Never use a real login's runtime directory."""
import contextlib
import importlib.util
import io
import json
import os
import private_http
from pathlib import Path
import socket
import stat
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('private_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class PrivateListenerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'harken-4317.sock'
        stub = patch.object(server, 'runtime_directory', return_value=self.root)
        stub.start()
        self.addCleanup(stub.stop)

    def start(self):
        return server.PrivateHTTPServer(4317, server.BaseHTTPRequestHandler)

    def test_socket_permissions_and_exclusive_start(self):
        with self.start() as first:
            self.assertEqual(first.socket.family, socket.AF_UNIX)
            self.assertEqual(first.server_address, str(self.path))
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            inode = self.path.stat().st_ino
            with self.assertRaises(ValueError):
                self.start()
            self.assertEqual(self.path.stat().st_ino, inode)
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(self.path))
        self.assertFalse(self.path.exists())
        with self.start():
            self.assertTrue(self.path.is_socket())

    def test_no_tcp_fallback_or_rotation_on_unsafe_runtime(self):
        state = self.root / 'state'
        state.mkdir(mode=0o700)
        store = server.auth_token.TokenStore(state)
        original = store.token
        store.close()
        self.root.chmod(0o750)
        with patch.object(server, 'claude_integration_installed', return_value=True), \
                patch.object(server.PrivateHTTPServer, 'serve_forever') as run, \
                self.assertRaises(ValueError):
            server.serve(4317, set(), state_dir=state, rotate_token=True)
        run.assert_not_called()
        self.assertEqual((state / 'auth-token').read_text().strip(), original)

    def test_refuse_symlink_directory_lock_and_endpoint(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root)
        with patch.object(server, 'runtime_directory', return_value=alias), self.assertRaises(ValueError):
            self.start()
        for path in (self.path.with_suffix('.sock.lock'), self.path):
            path.symlink_to(self.root / 'missing')
            with self.assertRaises(ValueError):
                self.start()
            self.assertTrue(path.is_symlink())
            path.unlink()

    def test_stale_socket_recovery_without_clobbering_other_listeners(self):
        with socket.socket(socket.AF_UNIX) as live:
            live.bind(str(self.path))
            live.listen()
            with self.assertRaises(ValueError):
                self.start()
            self.assertTrue(self.path.is_socket())
        with self.start():
            self.path.unlink()
            self.path.write_text('replacement')
        self.assertEqual(self.path.read_text(), 'replacement')
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(self.path.read_text(), 'replacement')

    def test_private_restart_preserves_grant_history_relay_and_bundle_guards(self):
        state = self.root / 'state'
        public = 'https://phone.example:8443'
        journal = server.SubmissionJournal(state)
        with contextlib.closing(journal.connect()) as db, db:
            db.execute("INSERT INTO requests(request_id,thread,state,payload) VALUES('old','thread','observed','history')")
        with contextlib.closing(server.auth_token.TokenStore(state)) as store:
            grant = store.token
        instances = []

        def check(listener):
            self.assertTrue((state / server.input_relay.NAME).is_socket())
            self.assertNotEqual(self.path.stat().st_ino, (state / server.input_relay.NAME).stat().st_ino)
            def call(path, revision=None):
                headers = {'Host': 'phone.example:8443', 'Origin': public, 'Authorization': 'Bearer ' + grant}
                if revision:
                    headers['X-Harken-UI-Bundle'] = revision
                with contextlib.closing(private_http.Connection(listener)) as conn:
                    conn.request('POST' if revision else 'GET', path, headers=headers)
                    listener.handle_request()
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
            status, health = call('/api/health')
            self.assertEqual(status, 200)
            status, listing = call('/api/threads')
            self.assertEqual(status, 200)
            self.assertTrue(listing['thread_names_enabled'])
            instances.append(listing['voice_instance'])
            self.assertEqual(call('/api/input', '0' * 64)[0], 409)
            self.assertEqual(call('/api/input', health['ui_bundle_revision'])[0], 400)

        with contextlib.redirect_stdout(io.StringIO()) as output, \
                patch.object(server, 'claude_integration_installed', return_value=True), \
                patch.object(server, 'discover', return_value=[]), \
                patch.object(server.subprocess, 'run', side_effect=AssertionError('No real CLI')), \
                patch.object(server.PrivateHTTPServer, 'serve_forever', check):
            for _ in range(2):
                server.serve(4317, set(), state_dir=state, public=public, relay_input=True)
                self.assertFalse(self.path.exists())
        self.assertNotIn(grant, output.getvalue())
        self.assertNotEqual(instances[0], instances[1])
        with contextlib.closing(journal.connect()) as db:
            self.assertEqual(db.execute("SELECT payload FROM requests WHERE request_id='old'").fetchone()[0], 'history')

    def test_private_desktop_code_is_explicit_and_only_for_default_socket(self):
        for port, show in [(4317, False), (4317, True), (4318, True)]:
            with contextlib.redirect_stdout(io.StringIO()) as output, \
                    patch.object(server, 'claude_integration_installed', return_value=True), \
                    patch.object(server.PrivateHTTPServer, 'serve_forever'):
                server.serve(port, set(), state_dir=self.root / 'state', show_token=show)
            secret = (self.root / 'state/auth-token').read_text().strip()
            self.assertEqual(secret in output.getvalue(), show)
            self.assertEqual(f'{os.getuid()}:{secret}' in output.getvalue(), show and port == 4317)
            self.assertFalse((self.root / f'harken-{port}.sock').exists())
