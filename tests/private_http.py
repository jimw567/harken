"""Test the actual Unix HTTP transport without touching a live runtime socket."""
import http.client
from pathlib import Path
import socket
from unittest.mock import patch


def listener(server, original, directory, *args):
    with patch.object(server, 'runtime_directory', return_value=Path(directory)):
        return original(*args)


class Connection(http.client.HTTPConnection):
    def __init__(self, server, timeout=5):
        super().__init__('127.0.0.1', server.server_port, timeout=timeout)
        self.path = server.server_address

    def _send_output(self, message_body=None, *, encode_chunked=False):
        # Send small fixture bodies with the headers. A rejected Host or Origin
        # closes the socket immediately, before a separate body write can finish.
        if isinstance(message_body, bytes) and len(message_body) <= 8192 and not encode_chunked:
            packet = b'\r\n'.join(self._buffer) + b'\r\n\r\n' + message_body
            self._buffer.clear()
            self.send(packet)
        else:
            super()._send_output(message_body, encode_chunked=encode_chunked)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)
