"""One live Claude hook per thread, connected over a private Linux socket.

The browser supplies only a decision and option indices. The hook keeps the
original stdin and constructs its own CLI output. No receipts or replay queue.
"""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import sys
import threading
import time
import unicodedata
import uuid

_spec = importlib.util.spec_from_file_location('relay_native', Path(__file__).with_name('loop_status.py'))
native = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(native)
io = native._io
MAX_PACKET = 65536
TTL = 120
NAME = 'input.sock'


def require(condition):
    if not condition:
        raise ValueError('Invalid or stale CLI input')


def text(value, limit=256):
    require(io._string(value, limit) and value.strip() == value)
    return value


def model_id(value):
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/\[\]-]*', text(value, 200)))
    return value


def display_key(label):
    # Refuse whitespace and Unicode compatibility collisions rather than risk
    # sending a different literal value from an indistinguishable label.
    return ' '.join(unicodedata.normalize('NFKC', label).split())


def questions(data):
    require(isinstance(data, dict) and set(data) == {'questions'})
    rows = data['questions']
    require(isinstance(rows, list) and 1 <= len(rows) <= 4)
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) <= {'question', 'header', 'multiSelect', 'options'})
        question = text(row['question'], 2000)
        require(question not in seen and question not in ('__proto__', 'constructor', 'prototype'))
        seen.add(question)
        text(row['header'], 40)
        multiple = row.get('multiSelect', False)
        options = row['options']
        require(type(multiple) is bool and isinstance(options, list) and 2 <= len(options) <= 4)
        labels = set()
        for option in options:
            require(isinstance(option, dict) and set(option) == {'label', 'description'})
            label = text(option['label'])
            text(option['description'], 2000)
            key = display_key(label)
            require(key not in labels and not (multiple and ',' in label))
            labels.add(key)
    return rows


def prompt(event):
    """Project only supported, complete decisions. No generic tool forwarding."""
    require(not event.get('agent_id') and not event.get('agent_transcript_path'))
    name = event['hook_event_name']
    if name == 'PreModelSwitch':
        require(event['prompt_cache_warm'] is True and event['from_model'] != event['to_model'])
        require(event['source'] in ('command', 'picker', 'sdk') and event['cache_ttl'] in ('5m', '1h'))
        require(event['pricing'] in ('catalog', 'configured', 'default'))
        tokens, cost = event['context_tokens'], event['estimated_cache_write_usd']
        require(type(tokens) is int and 0 <= tokens <= 2**53 - 1)
        require(type(cost) in (float, int) and 0 <= cost <= 10**9 and math.isfinite(cost))
        requested = event['requested_model']
        return dict(kind='model', previous=model_id(event['from_model']), target=model_id(event['to_model']),
                    requested=None if requested is None else model_id(requested), source=event['source'],
                    tokens=tokens, cost=cost, pricing=event['pricing'], ttl=event['cache_ttl'])
    if name == 'PreToolUse' and event['tool_name'] == 'AskUserQuestion':
        return dict(kind='questions', questions=questions(event['tool_input']))
    if name == 'PermissionRequest' and 'mcp_server' not in event:
        tool, args = event['tool_name'], event['tool_input']
        require(isinstance(args, dict))
        if tool == 'Bash':
            require(set(args) <= {'command', 'description'})
            command = text(args['command'], 4096)
            require(command.isascii())
            if 'description' in args:
                text(args['description'], 1000)
        elif tool == 'Read':
            require(set(args) == {'file_path'} and io._absolute(args['file_path']).isascii())
        else:
            raise ValueError('Unsupported permission')
        cwd = io._absolute(event['cwd'])
        require(cwd.isascii())
        return dict(kind='permission', tool=tool, cwd=cwd, arguments=args)
    if name == 'Elicitation':
        require(event.get('mode', 'form') == 'form' and 'url' not in event)
        schema = event['requested_schema']
        require(set(schema) == {'type', 'properties', 'required'} and schema['type'] == 'object')
        props = schema['properties']
        require(isinstance(props, dict) and len(props) == 1)
        key, field = next(iter(props.items()))
        require(re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,63}', key) and key not in ('constructor', 'prototype'))
        require(schema['required'] == [key] and set(field) <= {'type', 'title', 'enum'} and field['type'] == 'string')
        values = field['enum']
        require(isinstance(values, list) and 1 <= len(values) <= 12)
        options = [{'label': text(v)} for v in values]
        require(len({display_key(value) for value in values}) == len(values))
        return dict(kind='form', server=text(event['mcp_server_name']), field=key,
                    questions=[dict(header=text(field.get('title', key)), question=text(event['message'], 2000), options=options)])
    raise ValueError('Unsupported event')


def decision(event, answer):
    view = prompt(event)
    kind = view['kind']
    action = answer['action']
    if answer == {'action': 'terminal'}:
        return {}  # No hook decision: let the normal interactive CLI flow run.
    require(action == 'deny' or action == {'model': 'switch', 'permission': 'allow_once',
                                          'questions': 'answer', 'form': 'answer'}[kind])
    require(set(answer) == ({'action', 'choices'} if action == 'answer' else {'action'}))
    result = {'hookEventName': event['hook_event_name']}
    if action == 'answer':
        rows, choices = view['questions'], answer['choices']
        require(isinstance(choices, list) and len(choices) == len(rows))
        answers = {}
        for row, indices in zip(rows, choices):
            options = row['options']
            require(isinstance(indices, list) and 1 <= len(indices) <= (len(options) if row.get('multiSelect') else 1))
            require(all(type(i) is int and 0 <= i < len(options) for i in indices) and len(indices) == len(set(indices)))
            answers[row['question']] = ', '.join(options[i]['label'] for i in indices)
        if kind == 'form':
            result.update(action='accept', content={view['field']: answers[rows[0]['question']]})
        else:
            result.update(permissionDecision='allow', updatedInput=dict(questions=rows, answers=answers))
    elif kind == 'form':
        result.update(action='decline')
    elif kind == 'permission':
        result.update(decision={'behavior': 'allow'} if action == 'allow_once' else
                      {'behavior': 'deny', 'message': 'Not approved through Harken'})
    else:
        result.update(permissionDecision='deny' if action == 'deny' else 'allow',
                      permissionDecisionReason='Not approved through Harken' if action == 'deny' else 'Confirmed in Harken')
    return {'hookSpecificOutput': result}


def packet(data):
    raw = json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
    require(len(raw) <= MAX_PACKET)
    return raw


def receive(sock):
    data = sock.recv(MAX_PACKET + 1)
    require(0 < len(data) <= MAX_PACKET)
    return io._json(data)


def peer(sock):
    pid, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    require(pid > 0 and uid == os.getuid())
    return pid


def endpoint(sock, state_dir, *, listen=False):
    # Server holds the state directory's exclusive lifetime lock during bind.
    with io._directory(os.fspath(state_dir)) as fd:
        io._private(os.fstat(fd), directory=True)
        address = f'/proc/self/fd/{fd}/{NAME}'
        if listen:
            try:
                old = os.stat(NAME, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                require(stat.S_ISSOCK(old.st_mode) and old.st_uid == os.getuid())
                os.unlink(NAME, dir_fd=fd)
            sock.bind(address)
            os.chmod(NAME, 0o600, dir_fd=fd)
            sock.listen(16)
        else:
            sock.connect(address)
            peer(sock)


def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def identity(agent):
    return tuple(agent[k] for k in ('id', 'server', 'pane', 'terminal', 'session', 'cli', 'project'))


class Relay:
    def __init__(self, resolve):
        self.resolve = resolve
        self.lock = threading.Lock()
        self.pending = {}
        self.stop = threading.Event()
        self.slots = threading.BoundedSemaphore(32)
        self.listener = None

    def start(self, state_dir):
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        endpoint(self.listener, state_dir, listen=True)
        self.listener.settimeout(.5)
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.stop.set()
        if self.listener:
            self.listener.close()  # Stale socket removed under lifetime lock at next start.
        with self.lock:
            for item in self.pending.values():
                item['socket'].close()
            self.pending.clear()

    def _accept(self):
        while not self.stop.is_set():
            try:
                sock, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            if self.slots.acquire(blocking=False):
                threading.Thread(target=self._serve, args=(sock,), daemon=True).start()
            else:
                sock.close()

    def _verify(self, item):
        route = item['route']
        pid = item['pid']
        binding, order = native._native_binding(route, pid, '/proc')
        require((binding, order) == item['owner'])
        agent = self.resolve(item['event'], binding)
        require(native._native_binding(route, pid, '/proc') == item['owner'])
        return identity(agent)

    def _serve(self, sock):
        thread = item = None
        try:
            sock.settimeout(3)
            pid = peer(sock)
            data = receive(sock)
            event, route = data['event'], data['route']
            view = prompt(event)
            owner = native._native_binding(route, pid, '/proc')
            start = owner[1] / os.sysconf('SC_CLK_TCK')
            require(0 <= clock() - start < 15)
            item = dict(socket=sock, pid=pid, route=route, owner=owner, event=event, view=view,
                        request_id=str(uuid.uuid4()), deadline=start + TTL)
            item['identity'] = self._verify(item)
            thread = item['identity'][0]
            with self.lock:
                require(not self.stop.is_set() and thread not in self.pending and clock() < item['deadline'])
                sock.sendall(packet({'waiting': True}))
                self.pending[thread] = item
            while not self.stop.is_set() and clock() < item['deadline']:
                if select.select([sock], [], [], .25)[0]:
                    break  # Disconnect or unsolicited second request.
                with self.lock:
                    if self.pending.get(thread) is not item:
                        return
        except Exception:
            pass  # Never log CLI input or turn transport failure into consent.
        finally:
            with self.lock:
                if thread and self.pending.get(thread) is item:
                    del self.pending[thread]
                sock.close()
            self.slots.release()

    def waiting(self, thread):
        with self.lock:
            item = self.pending.get(thread)
            if item and clock() < item['deadline']:
                return item['request_id']

    def _current(self, thread, request_id):
        item = self.pending.get(thread)
        require(item and item['request_id'] == request_id and not self.stop.is_set()
                and clock() < item['deadline'] and not select.select([item['socket']], [], [], 0)[0])
        return item

    def handle(self, thread, request_id, answer=None):
        require(io._digest(thread) and io._uuid(request_id))
        with self.lock:
            item = self._current(thread, request_id)
        if answer is not None:
            decision(item['event'], answer)  # Validate before consuming the pending request.
        try:
            require(self._verify(item) == item['identity'])
        except Exception as exc:
            with self.lock:
                if self.pending.get(thread) is item:
                    del self.pending[thread]
                    item['socket'].close()
            raise ValueError('Session changed') from exc
        with self.lock:
            require(self._current(thread, request_id) is item)
            if answer is None:
                return dict(thread=thread, request_id=request_id, prompt=item['view'],
                            remaining_ms=max(0, int((item['deadline'] - clock()) * 1000)))
            del self.pending[thread]
            item['socket'].sendall(packet(answer), socket.MSG_DONTWAIT)
            return dict(thread=thread, request_id=request_id, state='forwarded')

    def reply(self, raw):
        payload = io._json(raw)
        thread, request_id = payload.pop('thread'), payload.pop('request_id')
        return self.handle(thread, request_id, payload)


def hook(event, state_dir):
    prompt(event)
    route = {k: os.environ.get(k) for k in native._ROUTE}
    owner = native._native_binding(route, os.getpid(), '/proc')
    deadline = owner[1] / os.sysconf('SC_CLK_TCK') + TTL
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(10)
        endpoint(sock, state_dir)
        sock.sendall(packet(dict(event=event, route=route)))
        require(receive(sock) == {'waiting': True})
        try:
            sock.settimeout(max(.1, deadline - clock()))
            answer = receive(sock)
            require(native._native_binding(route, os.getpid(), '/proc') == owner and clock() < deadline)
            return decision(event, answer)
        except Exception:
            return decision(event, {'action': 'deny'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_PACKET + 1)
        require(len(raw) <= MAX_PACKET)
        output = hook(io._json(raw), args.state_dir)
        print(json.dumps(output, allow_nan=False))
    except Exception:
        pass  # No supported/registered request: leave the original CLI flow alone.


if __name__ == '__main__':
    main()
