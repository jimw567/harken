"""Release probes against disposable listeners, not a login's server or audio."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('voice_check', ROOT / 'scripts/check_local_voice.py')
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
server = check.server
LABEL = 'Whisper test / CPU int8'
LOCAL = dict(id='local', model=LABEL, configured=True, local=True, has_cost=False)
RESULT = dict(provider='local', model=LABEL, context=False, text=check.PHRASE)


class VoiceCheckTests(unittest.TestCase):
    def test_missing_wrong_paid_and_ambiguous_provider_never_get_audio(self):
        for providers in ([], [dict(LOCAL, configured=False)], [dict(LOCAL, model='other')],
                          [dict(LOCAL, id='gateway')], [dict(LOCAL, local=False)],
                          [dict(LOCAL, has_cost=True)], [LOCAL, LOCAL]):
            with self.subTest(providers=providers), patch.object(check, 'sample') as generate:
                with self.assertRaisesRegex(check.Failure, 'unavailable'):
                    check.check_voice({'providers': providers}, LABEL, self.fail)
                generate.assert_not_called()

    def test_wrong_transcript_or_route_does_not_count_as_success(self):
        with patch.object(check, 'sample', return_value={}):
            for changes in ({'provider': 'gateway'}, {'context': True}, {'model': 'other'},
                            {'text': ''}, {'text': 'please check'}, {'text': check.PHRASE + ' extra'}):
                with self.subTest(changes=changes), self.assertRaises(check.Failure):
                    check.check_voice({'providers': [LOCAL]}, LABEL, lambda _: dict(RESULT, **changes))

    def test_private_input_is_read_only_and_requires_private_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grant'
            path.write_bytes(b'z' * 43 + b'\n')
            for mode in (0o644, 0o600):
                path.chmod(mode)
                with path.open('rb') as stream:
                    if mode == 0o644:
                        with self.assertRaises(check.Failure):
                            check.read_grant(stream)
                    else:
                        self.assertTrue(check.read_grant(stream) == 'z' * 43)

    def test_restart_detects_lost_model_even_when_health_and_bundle_are_good(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            state = Path(tmp) / 'state'
            state.mkdir(mode=0o700)
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(server, 'runtime_directory', return_value=Path(tmp)))
            stack.enter_context(patch.object(server, 'claude_integration_installed', return_value=True))
            stack.enter_context(patch.object(server, 'discover', side_effect=AssertionError('No CLI')))
            model_dir = Path(tmp) / 'model'
            model_dir.mkdir()
            for name in ('model.bin', 'tokenizer.json', 'config.json'):
                (model_dir / name).write_text('{}')
            expected = 'Whisper local / CPU int8'
            find_spec = importlib.util.find_spec
            stack.enter_context(patch.object(importlib.util, 'find_spec', side_effect=lambda name:
                                             object() if name == 'faster_whisper' else find_spec(name)))
            synth = stack.enter_context(patch.object(check.subprocess, 'check_output', return_value=b'fixture'))
            decode = stack.enter_context(patch.object(server.dictation, 'transcribe_local',
                                                      return_value=dict(RESULT, model=expected)))
            with contextlib.closing(server.auth_token.TokenStore(state)) as store:
                grant = store.token
            serve = server.PrivateHTTPServer.serve_forever
            capture = server.capture_ui_bundle
            revision, assets = capture(ROOT / 'ui')

            def exercise(listener):
                thread = threading.Thread(target=serve, args=(listener, 0.01), daemon=True)
                thread.start()
                try:
                    if not os.environ['HARKEN_WHISPER_MODEL_DIR']:
                        with self.assertRaisesRegex(check.Failure, 'provider or model unavailable'):
                            check.check_running(4317, grant, expected)
                        return
                    with self.assertRaisesRegex(check.Failure, '401 for /api/health'):
                        check.check_running(4317, 'invalid', expected)
                    with patch.object(server, 'capture_ui_bundle', return_value=('0' * 64, assets)):
                        with self.assertRaisesRegex(check.Failure, 'revision differs'):
                            check.check_running(4317, grant, expected)
                    changed = dict(assets, **{'/app.js': (b'wrong', 'text/javascript')})
                    with patch.object(server, 'capture_ui_bundle', return_value=(revision, changed)):
                        with self.assertRaisesRegex(check.Failure, 'bytes differ'):
                            check.check_running(4317, grant, expected)
                    self.assertEqual(check.check_running(4317, grant, expected), revision)
                finally:
                    listener.shutdown()
                    thread.join(5)
                    self.assertFalse(thread.is_alive())

            with patch.object(server.PrivateHTTPServer, 'serve_forever', exercise):
                for model in (str(model_dir), ''):
                    with patch.dict(os.environ, HARKEN_WHISPER_MODEL_DIR=model):
                        server.serve(4317, set(), state_dir=state)
            synth.assert_called_once()
            decode.assert_called_once_with(b'fixture', '', False)
            self.assertTrue((state / 'auth-token').read_text().strip() == grant)
