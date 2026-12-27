"""Synthetic private token files and mocked server lifecycle only."""
import importlib.util
import io
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('token_server_test', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
Store = server.auth_token.TokenStore


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'auth-token'
        integration = patch.object(server, 'claude_integration_installed', return_value=True)
        integration.start()
        self.addCleanup(integration.stop)

    def test_create_reuse_rotate_and_private_modes(self):
        first = Store(self.root)
        token = first.token
        self.assertRegex(token, r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(self.path.read_text(), token + '\n')
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.root / 'auth-token.lock').stat().st_mode), 0o600)
        with self.assertRaises(ValueError):
            Store(self.root, rotate=True)
        self.assertEqual(self.path.read_text(), token + '\n')
        first.close()
        with patch.object(server.auth_token.secrets, 'token_urlsafe', side_effect=AssertionError('No generation on restart')):
            second = Store(self.root)
        self.assertEqual(second.token, token)
        second.close()
        third = Store(self.root, rotate=True)
        self.assertNotEqual(third.token, token)
        self.assertEqual(self.path.read_text(), third.token + '\n')
        third.close()
        self.assertFalse(list(self.root.glob('.auth-token-*')))

    def test_invalid_or_unsafe_existing_credential_fails_closed_even_rotate(self):
        for content in ('', 'short\n', 'x' * 44 + '\n', 'a' * 43, 'a' * 43 + '\nextra', 'a' * 42 + '!' + '\n'):
            self.path.write_text(content); self.path.chmod(0o600)
            for rotate in (False, True):
                with self.subTest(content_length=len(content), rotate=rotate), self.assertRaises(ValueError):
                    Store(self.root, rotate=rotate)
                self.assertEqual(self.path.read_text(), content)
        self.path.unlink()
        sentinel = self.root / 'sentinel'
        sentinel.write_text('z' * 43 + '\n'); sentinel.chmod(0o600)
        for kind in ('symlink', 'hardlink', 'fifo', 'directory', 'public-mode'):
            if kind == 'symlink': self.path.symlink_to(sentinel)
            elif kind == 'hardlink': os.link(sentinel, self.path)
            elif kind == 'fifo': os.mkfifo(self.path, 0o600)
            elif kind == 'directory': self.path.mkdir()
            else: self.path.write_text('x' * 43 + '\n'); self.path.chmod(0o644)
            with self.subTest(kind=kind), self.assertRaises(ValueError): Store(self.root)
            self.assertEqual(sentinel.read_text(), 'z' * 43 + '\n')
            if self.path.is_dir(): self.path.rmdir()
            else: self.path.unlink()

    def test_invalid_parent_and_lock_rejected(self):
        for root in ('relative', self.root / 'absent', Path.home()):
            with self.subTest(root=str(root)), self.assertRaises(ValueError): Store(root)
        self.root.chmod(0o750)
        with self.assertRaises(ValueError): Store(self.root)
        self.root.chmod(0o700)
        lock = self.root / 'auth-token.lock'; lock.symlink_to(self.root / 'absent')
        with self.assertRaises(ValueError): Store(self.root)
        self.assertFalse(self.path.exists())

    def fake_server(self):
        captured = {}
        class FakeServer:
            server_port = 4317
            def __init__(self, address, handler): captured['handler'] = handler
            def serve_forever(self): pass
            def server_close(self): captured['closed'] = True
        return FakeServer, captured

    def test_bind_failure_cannot_create_or_rotate_token(self):
        old = Store(self.root); token = old.token; old.close()
        with patch.object(server, 'PrivateHTTPServer', side_effect=OSError('port occupied')):
            with self.assertRaises(OSError): server.serve(4317, set(), state_dir=self.root, rotate_token=True)
        self.assertEqual(self.path.read_text(), token + '\n')

    def test_startup_output_and_explicit_pairing_and_lock_release(self):
        fake, captured = self.fake_server()
        with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()) as output:
            server.serve(4317, set(), state_dir=self.root)
        token = self.path.read_text().strip()
        self.assertIn('http://127.0.0.1:4317/', output.getvalue())
        self.assertNotIn(token, output.getvalue())
        self.assertNotIn('#token=', output.getvalue())
        self.assertIn('persistent token grants coordinated session control', output.getvalue())
        self.assertIn('no read-only mode', output.getvalue())
        self.assertIn('Restart does not revoke it', output.getvalue())
        self.assertIn('--rotate-token', output.getvalue())
        with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()) as output:
            server.serve(4317, set(), state_dir=self.root, show_token=True)
        self.assertIn('/#token=' + token, output.getvalue())
        self.assertTrue(captured['closed'])
        store = Store(self.root); store.close()

    def test_same_state_directory_second_server_cannot_rotate_on_another_port(self):
        fake, captured = self.fake_server()
        owner = Store(self.root); before = owner.token
        try:
            with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()):
                with self.assertRaises(ValueError):
                    server.serve(4318, set(), state_dir=self.root, rotate_token=True)
            self.assertTrue(captured['closed'])
            self.assertEqual(self.path.read_text(), before + '\n')
        finally:
            owner.close()

    def test_rotation_failure_preserves_credential_and_releases_lock(self):
        owner = Store(self.root); before = owner.token; owner.close()
        with patch.object(server.auth_token.os, 'replace', side_effect=OSError('fixture failure')):
            with self.assertRaises(ValueError): Store(self.root, rotate=True)
        self.assertEqual(self.path.read_text(), before + '\n')
        self.assertFalse(list(self.root.glob('.auth-token-*')))
        owner = Store(self.root); owner.close()

    def test_qr_cannot_replace_credentials_or_locks_before_rotation(self):
        owner = Store(self.root); before = self.path.read_bytes()
        lock_inode = (self.root / 'auth-token.lock').stat().st_ino
        try:
            for name in ('auth-token', 'auth-token.lock', 'config.json', 'submissions.sqlite3', 'thread-registry.sqlite3', 'thread-map.json'):
                with self.subTest(name=name), patch.object(server, 'PrivateHTTPServer') as listener:
                    with self.assertRaisesRegex(ValueError, 'not a credential'):
                        server.serve(4318, set(), state_dir=self.root, rotate_token=True, qr_file=self.root / name)
                    listener.assert_not_called()
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual((self.root / 'auth-token.lock').stat().st_ino, lock_inode)
            with self.assertRaises(ValueError): Store(self.root, rotate=True)
        finally:
            owner.close()

    def test_post_replace_flush_failure_reports_installed_credential(self):
        owner = Store(self.root); old = owner.token; owner.close()
        original = server.auth_token.os.fsync
        def flush(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('fixture directory flush')
            return original(fd)
        with patch.object(server.auth_token.os, 'fsync', side_effect=flush):
            with self.assertRaisesRegex(server.auth_token.TokenDurabilityError, 'new authentication token was installed'):
                Store(self.root, rotate=True)
        installed = self.path.read_text().strip()
        self.assertNotEqual(installed, old)
        self.assertFalse(list(self.root.glob('.auth-token-*')))
        owner = Store(self.root); self.assertEqual(owner.token, installed); owner.close()

    def test_startup_output_failure_releases_listener_and_credential_lock(self):
        fake, captured = self.fake_server()
        with patch.object(server, 'PrivateHTTPServer', fake), patch.object(server, 'print', side_effect=BrokenPipeError('fixture')):
            with self.assertRaises(BrokenPipeError): server.serve(4317, set(), state_dir=self.root)
        self.assertTrue(captured['closed'])
        owner = Store(self.root); owner.close()

    def test_cli_rotation_and_pairing_flags_are_explicit(self):
        import sys
        with patch.object(server, 'serve') as start, patch.object(sys, 'argv', ['harken-server', '--discover', '--state-dir', '/fixture/state', '--rotate-token', '--show-token']):
            server.main()
        self.assertTrue(start.call_args.kwargs['rotate_token'])
        self.assertTrue(start.call_args.kwargs['show_token'])

    def test_rotation_authenticates_only_new_token_and_restart_keeps_it(self):
        from email.message import Message
        fake, captured = self.fake_server()
        with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()):
            server.serve(4317, set(), state_dir=self.root)
        old = self.path.read_text().strip()
        with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()):
            server.serve(4317, set(), state_dir=self.root, rotate_token=True)
        new = self.path.read_text().strip()
        self.assertNotEqual(old, new)
        def health(token):
            request = object.__new__(captured['handler']); request.path = '/api/health'
            request.headers = Message(); request.headers['Host'] = 'localhost:4317'
            if token is not None: request.headers['Authorization'] = 'Bearer ' + token
            replies = []; request.reply = lambda status, data: replies.append((status, data))
            request.do_GET(); return replies[0][0]
        self.assertEqual(health(old), 401)
        self.assertEqual(health(None), 401)
        self.assertEqual(health(new), 200)
        with patch.object(server, 'PrivateHTTPServer', fake), patch('sys.stdout', io.StringIO()):
            server.serve(4317, set(), state_dir=self.root)
        self.assertEqual(health(new), 200)


if __name__ == '__main__':
    unittest.main()
