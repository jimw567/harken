"""Maintainer smoke check for a trusted candidate. No startup, pairing or sends."""
import argparse
import base64
import contextlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('candidate_server', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
PHRASE = 'Please check the current build status and summarize the results.'


class Failure(Exception):
    """Only fixed, non-sensitive messages go to the terminal."""


def sample():
    audio = subprocess.check_output(['espeak-ng', '--stdout', '-v', 'en-us', '-s', '145', PHRASE],
                                    stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    return {'provider': 'local', 'audio_base64': base64.b64encode(audio).decode('ascii'),
            'mime': 'audio/wav', 'context': False, 'vocabulary': ''}


def check_voice(listing, expected, transcribe):
    local = [p for p in listing['providers'] if p['id'] == 'local']
    if (len(local) != 1 or local[0].get('configured') is not True or local[0].get('local') is not True
            or local[0].get('has_cost') is not False or local[0].get('model') != expected):
        raise Failure('Expected local Whisper provider or model unavailable')
    result = transcribe(sample())
    if result.get('provider') != 'local' or result.get('model') != expected or result.get('context') is not False:
        raise Failure('Unexpected transcription provider, model or context')
    if re.findall(r'\w+', result['text'].casefold()) != re.findall(r'\w+', PHRASE.casefold()):
        raise Failure('Synthetic transcript did not match the expected words')


class PrivateConnection(http.client.HTTPConnection):
    def connect(self):
        directory = server.runtime_directory()
        path = directory / f'harken-{self.port}.sock'
        for target, kind, mode in ((directory, stat.S_ISDIR, 0o700), (path, stat.S_ISSOCK, 0o600)):
            info = target.lstat()
            if not kind(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
                raise Failure('Unsafe private listener')
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(path))


def read_grant(stream):
    # Require direct redirection from the existing private file, not a pipe,
    # prompt, environment variable or command-line credential. Never open a store.
    info = os.fstat(stream.fileno())
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1 or info.st_size != 44):
        raise Failure('Redirect the existing private token file to stdin')
    data = stream.read(45).decode('ascii')
    if not data.endswith('\n') or not server.auth_token.TOKEN_PATTERN.fullmatch(data[:-1]):
        raise Failure('Invalid private token file')
    return data[:-1]


def check_running(port, grant, expected):
    revision, assets = server.capture_ui_bundle(ROOT / 'ui')
    if assets.keys() != server.UI_ASSETS.keys():
        raise Failure('Incomplete candidate UI')

    def request(route, payload=None, *, auth=True, status=200):
        headers = {'Authorization': 'Bearer ' + grant} if auth else {}
        if payload is not None:
            headers.update({'Content-Type': 'application/json', 'X-Harken-UI-Bundle': revision})
        with contextlib.closing(PrivateConnection('127.0.0.1', port, timeout=90)) as conn:
            conn.request('GET' if payload is None else 'POST', route,
                         None if payload is None else json.dumps(payload), headers)
            response = conn.getresponse()
            if response.status != status:
                raise Failure(f'Unexpected HTTP status {response.status} for {route.split("?")[0]}')
            if response.getheader('X-Harken-UI-Bundle') != revision:
                raise Failure('Running UI revision differs from the candidate')
            data = response.read(server.UI_ASSET_MAX_BYTES + 1)
            if len(data) > server.UI_ASSET_MAX_BYTES:
                raise Failure('Response exceeds check limit')
            return data

    request('/api/health', auth=False, status=401)
    health = json.loads(request('/api/health'))
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
    if (health.get('status') != 'ok' or health.get('server_version') != version
            or health.get('protocol_version') != 1 or health.get('ui_bundle_revision') != revision):
        raise Failure('Server health, version, protocol or UI revision mismatch')
    for route, (content, _) in assets.items():
        url = route if route == '/' else route + '?bundle=' + revision
        if request(url, auth=False) != content:
            raise Failure(f'Served bytes differ for {route}')
    listing = json.loads(request('/api/dictation/providers'))
    check_voice(listing, expected, lambda payload: json.loads(request('/api/dictation', payload)))
    after = json.loads(request('/api/dictation/providers'))
    if not listing.get('voice_instance') or after.get('voice_instance') != listing['voice_instance']:
        raise Failure('Server instance changed during check')
    return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['offline', 'running'])
    parser.add_argument('--expect-model', required=True, help='exact expected local model display label')
    parser.add_argument('--port', type=int, help='running mode only: private socket suffix (default 4317)')
    args = parser.parse_args()
    if args.port is not None and (args.mode != 'running' or not 1 <= args.port <= 65535):
        parser.error('Use --port 1..65535 only with running')
    try:
        if args.mode == 'offline':
            os.environ['HF_HUB_OFFLINE'] = '1'
            check_voice(server.dictation.providers(), args.expect_model, server.dictation.transcribe)
            print('PASS: offline local synthetic transcription (not a running server check)')
        else:
            revision = check_running(args.port or 4317, read_grant(sys.stdin.buffer), args.expect_model)
            print(f'PASS: private listener, authentication, UI {revision} and local synthetic transcription')
    except Failure as exc:
        sys.exit(f'FAIL: {exc}')
    except Exception:
        sys.exit('FAIL: check the candidate, listener, private input, espeak-ng and local model setup')


if __name__ == '__main__':
    main()
