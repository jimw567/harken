"""One non-waiting Herdr agent.prompt over a local Linux Unix socket."""
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import time
import uuid


_TIMEOUT = 8
_MAX_REPLY = 256 * 1024


def _socket_path(session):
    # Mirror explicit --session, not the calling pane's HERDR_SOCKET_PATH.
    if (not isinstance(session, str) or session in ('.', '..')
            or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', session)):
        raise ValueError('Invalid Herdr session name')
    config = os.environ.get('XDG_CONFIG_HOME')
    base = Path(config) if config is not None else Path.home() / '.config'
    if not base.is_absolute() or '..' in base.parts:
        raise ValueError('Invalid Herdr configuration directory')
    directory = base
    components = ('herdr',) if session == 'default' else ('herdr', 'sessions', session)
    for component in components:
        directory /= component
        info = directory.lstat()
        # Herdr can create 0775 directories. A directory check alone cannot
        # authenticate the listener; verify the connected peer before writing.
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o002:
            raise PermissionError('Unsafe Herdr directory')
    return directory / 'herdr.sock'


def _verify_socket(path, uid):
    info = path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise PermissionError('Unsafe Herdr socket')
    return info


def _verify_peer(sock, uid):
    if not hasattr(socket, 'SO_PEERCRED'):
        raise PermissionError('Cannot verify Herdr peer')
    credentials = struct.Struct('iII')  # Linux struct ucred: pid, uid, gid
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, credentials.size)
    if len(data) != credentials.size or credentials.unpack(data)[1] != uid:
        raise PermissionError('Unverified Herdr peer')


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Herdr prompt timed out')
    return remaining


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate Herdr response key')
    return result


def _reply(sock, deadline, request_id, pane):
    line = bytearray()
    while len(line) < _MAX_REPLY:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(min(8192, _MAX_REPLY - len(line)))
        if not chunk:
            break
        line.extend(chunk)
        if b'\n' in chunk:
            if not line.endswith(b'\n') or line.count(b'\n') != 1:
                break
            response = json.loads(line.decode('utf-8'), object_pairs_hook=_unique)
            if (not isinstance(response, dict) or response.get('id') != request_id
                    or 'error' in response):
                break
            result = response.get('result')
            if (isinstance(result, dict) and result.get('type') == 'agent_prompted'
                    and isinstance(result.get('agent'), dict) and result['agent'].get('pane_id') == pane):
                return result
            break
    raise RuntimeError('Unconfirmed Herdr prompt')


def send(session, pane, text):
    """One attempt only. Never propagate peer-supplied text or retry on failure."""
    try:
        deadline = time.monotonic() + _TIMEOUT
        path = _socket_path(session)
        uid = os.geteuid()
        before = _verify_socket(path, uid)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(_remaining(deadline))
            sock.connect(str(path))
            _verify_peer(sock, uid)
            if not os.path.samestat(before, _verify_socket(path, uid)):
                raise PermissionError('Herdr socket changed')
            request_id = uuid.uuid4().hex
            request = {'id': request_id, 'method': 'agent.prompt', 'params': {'target': pane, 'text': text}}
            wire = json.dumps(request, ensure_ascii=False).encode('utf-8') + b'\n'
            sock.settimeout(_remaining(deadline))
            sock.sendall(wire)
            return _reply(sock, deadline, request_id, pane)
    except (OSError, ValueError, TypeError, RuntimeError):
        raise RuntimeError('Unconfirmed Herdr prompt') from None
