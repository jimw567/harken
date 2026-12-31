"""Harken server: authenticated, coordinated control of existing live CLI sessions."""
import argparse
import base64
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sqlite3
import stat
import sys
import threading
import uuid
import time
from types import MappingProxyType
import fcntl
import socket
import socketserver
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
# Explicit local loading also works under Python -I.
import importlib.util
_dictation_spec = importlib.util.spec_from_file_location('harken_dictation', ROOT / 'dictation.py')
dictation = importlib.util.module_from_spec(_dictation_spec)
_dictation_spec.loader.exec_module(dictation)
_attachment_spec = importlib.util.spec_from_file_location('harken_attachments', ROOT / 'attachments.py')
attachments = importlib.util.module_from_spec(_attachment_spec)
_attachment_spec.loader.exec_module(attachments)
_connector_spec = importlib.util.spec_from_file_location('harken_connectors', ROOT / 'connectors.py')
connectors = importlib.util.module_from_spec(_connector_spec)
_connector_spec.loader.exec_module(connectors)
_registry_spec = importlib.util.spec_from_file_location('harken_thread_registry', ROOT / 'thread_registry.py')
thread_registry = importlib.util.module_from_spec(_registry_spec)
_registry_spec.loader.exec_module(thread_registry)
_token_spec = importlib.util.spec_from_file_location('harken_auth_token', ROOT / 'auth_token.py')
auth_token = importlib.util.module_from_spec(_token_spec)
_token_spec.loader.exec_module(auth_token)
_codex_spec = importlib.util.spec_from_file_location('harken_codex', ROOT / 'codex_adapter.py')
codex_adapter = importlib.util.module_from_spec(_codex_spec)
_codex_spec.loader.exec_module(codex_adapter)
_music_spec = importlib.util.spec_from_file_location('harken_music', ROOT / 'music_library.py')
music_library = importlib.util.module_from_spec(_music_spec)
_music_spec.loader.exec_module(music_library)
_activity_spec = importlib.util.spec_from_file_location('harken_thread_activity', ROOT / 'thread_activity.py')
thread_activity = importlib.util.module_from_spec(_activity_spec)
_activity_spec.loader.exec_module(thread_activity)
_views_spec = importlib.util.spec_from_file_location('harken_connector_views', ROOT / 'connector_views.py')
connector_views = importlib.util.module_from_spec(_views_spec)
_views_spec.loader.exec_module(connector_views)
_names_spec = importlib.util.spec_from_file_location('harken_thread_names', ROOT / 'thread_names.py')
thread_names = importlib.util.module_from_spec(_names_spec)
_names_spec.loader.exec_module(thread_names)
_colors_spec = importlib.util.spec_from_file_location('harken_project_colors', ROOT / 'project_colors.py')
project_colors = importlib.util.module_from_spec(_colors_spec)
_colors_spec.loader.exec_module(project_colors)
_status_spec = importlib.util.spec_from_file_location('harken_response_status', ROOT / 'response_status.py')
response_status = importlib.util.module_from_spec(_status_spec)
_status_spec.loader.exec_module(response_status)
_loop_spec = importlib.util.spec_from_file_location('harken_loop_status', ROOT / 'loop_status.py')
loop_status = importlib.util.module_from_spec(_loop_spec)
_loop_spec.loader.exec_module(loop_status)
_input_spec = importlib.util.spec_from_file_location('harken_input_relay', ROOT / 'input_relay.py')
input_relay = importlib.util.module_from_spec(_input_spec)
_input_spec.loader.exec_module(input_relay)
_code_spec = importlib.util.spec_from_file_location('harken_code_viewer', ROOT / 'code_viewer.py')
code_viewer = importlib.util.module_from_spec(_code_spec)
_code_spec.loader.exec_module(code_viewer)
_prompt_spec = importlib.util.spec_from_file_location('harken_herdr_prompt', ROOT / 'herdr_prompt.py')
herdr_prompt = importlib.util.module_from_spec(_prompt_spec)
_prompt_spec.loader.exec_module(herdr_prompt)
# Built-in commands keep their dedicated argument rules, without extra approval.
SAFE_COMMANDS = frozenset(('/cost', '/context', '/clear', '/compact'))
ENVELOPE_ONLY_COMMANDS = frozenset(('/compact',))
SKILL_NAME = re.compile(r'/[A-Za-z0-9][A-Za-z0-9_-]*(?::[A-Za-z0-9][A-Za-z0-9_-]*)*')
# Personal skills must not turn terminal lifecycle/configuration controls into
# unrestricted commands. Names are matched case-insensitively for reservation.
RESERVED_COMMANDS = frozenset(('clear', 'compact', 'cost', 'context', 'rename', 'model',
    'exit', 'quit', 'help', 'status', 'config', 'settings', 'permissions', 'permission',
    'allowed-tools', 'add-dir', 'agents', 'mcp', 'plugin', 'plugins', 'hooks', 'init',
    'login', 'logout', 'ide', 'terminal-setup', 'vim', 'sandbox', 'resume', 'fork',
    'rewind', 'reset', 'restore', 'teleport', 'remote-control', 'remote-env', 'export',
    'feedback', 'bug', 'doctor', 'release-notes', 'theme', 'output-style', 'memory',
    'plan', 'fast', 'voice', 'tasks', 'todos', 'usage', 'upgrade', 'install-github-app',
    'install-slack-app', 'keybindings', 'keybindings-help', 'desktop', 'mobile'))


def validate_allowed_skills(values):
    if not isinstance(values, (list, tuple, set, frozenset)) or len(values) > 64:
        raise ValueError('Allow at most 64 exact personal skill names')
    for name in values:
        if (not isinstance(name, str) or len(name) > 81 or not SKILL_NAME.fullmatch(name)
                or name[1:].lower() in RESERVED_COMMANDS):
            raise ValueError('Use an exact personal skill name such as /review or /plugin:review; built-in commands and wildcards cannot be whitelisted')
    return frozenset(values)


CONFIG_ERROR = 'Invalid state-dir/config.json: use an owner-only JSON object with an allowed_skills list of at most 64 exact personal skill names (built-in commands/wildcards are forbidden) and an optional voice_gateway object (16 KiB maximum)'


def read_config(directory):
    """Optional owner-only config; None when absent. Startup fails closed on unsafe/invalid files."""
    path = Path(directory) / 'config.json'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError('Cannot read state-dir/config.json safely') from None
    try:
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError('state-dir/config.json must be an owner-only regular file with mode 0600')
            data = stream.read(16385)
        if len(data) > 16384:
            raise ValueError('state-dir/config.json exceeds 16 KiB')
        def unique_keys(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('Duplicate config key')
                result[key] = value
            return result
        config = json.loads(data, object_pairs_hook=unique_keys)
        if not isinstance(config, dict) or set(config) - {'allowed_skills', 'voice_gateway'} or not isinstance(config.get('allowed_skills', []), list):
            raise ValueError('Expected allowed_skills list')
        return config
    except (ValueError, UnicodeError, OSError):
        raise ValueError(CONFIG_ERROR) from None


def load_allowed_skills(directory):
    config = read_config(directory)
    if config is None:
        return frozenset()
    try:
        return validate_allowed_skills(config.get('allowed_skills', []))
    except ValueError:
        raise ValueError(CONFIG_ERROR) from None


def load_voice_gateway(directory):
    """The optional voice_gateway settings (URL, key, models) from state-dir/config.json, or None."""
    config = read_config(directory)
    if config is None or 'voice_gateway' not in config:
        return None
    try:
        return config['voice_gateway'] if dictation.validate_gateway(config['voice_gateway']) else None
    except ValueError as error:
        raise ValueError('Invalid voice_gateway in state-dir/config.json: ' + str(error)) from None


def skill_invocation(text, allowed_skills):
    """One exact slash token plus optional literal, single-line arguments."""
    if (not isinstance(text, str) or text != text.strip()
            or any(ord(c) < 32 or 127 <= ord(c) < 160 or ord(c) in (0x2028, 0x2029) for c in text)):
        return None
    name, separator, arguments = text.partition(' ')
    if name not in allowed_skills or (separator and (not arguments or arguments != arguments.strip())):
        return None
    return name, arguments


MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,199}')


def model_catalog(agent):
    """Configured picker rows, not a provider availability or billing probe."""
    if agent.get('cli') == 'codex':
        return codex_adapter.model_catalog(agent)
    paths = [Path.home() / '.claude/settings.json']
    project = agent.get('project')
    if isinstance(project, str) and Path(project).is_absolute():
        paths.extend(Path(project) / '.claude' / name for name in ('settings.json', 'settings.local.json'))
    picker = None
    try:
        for path in paths:
            if not path.exists():
                continue
            with path.open('rb') as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError('Settings too large')
            settings = json.loads(raw)
            if not isinstance(settings, dict):
                raise ValueError('Invalid settings')
            if 'modelPicker' in settings:
                picker = settings['modelPicker']
        if not isinstance(picker, dict) or not isinstance(picker.get('options'), list) or len(picker['options']) > 200:
            raise ValueError('No configured picker')
        options, seen = [], set()
        for row in picker['options']:
            if not isinstance(row, dict) or not isinstance(row.get('model'), str) or not MODEL_ID.fullmatch(row['model']):
                raise ValueError('Invalid model row')
            if row['model'] in seen:
                continue
            seen.add(row['model'])
            options.append({'model': row['model'], 'label': str(row.get('label') or row['model'])[:200],
                            'description': str(row.get('description') or '')[:1000]})
        return {'options': options, 'source': 'configured-cli-picker',
                'replaces_builtins': picker.get('replaceBuiltInOptions') is True,
                'notice': 'Configured CLI models; availability and live session selection are not verified. Managed settings, CLI flags, or remote-host settings may differ.'}
    except (OSError, ValueError, TypeError):
        return {'options': [], 'source': None, 'replaces_builtins': False,
                'notice': 'No valid configured CLI model picker is available; no default catalog is invented.'}


def rename_argument(text):
    if not isinstance(text, str) or not text.startswith('/rename '):
        return None
    name = text[len('/rename '):]
    if not name or name != name.strip() or len(name.encode('utf-8')) > 120 or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in name):
        return None
    return name


def parse_command_envelope(content):
    """One complete CLI envelope, exactly one of each tag, in either CLI order."""
    if not isinstance(content, str):
        return None
    fields, cursor = {}, 0
    for match in re.finditer(r'<(command-name|command-message|command-args)>([^<]*)</\1>', content):
        if content[cursor:match.start()].strip() or match[1] in fields:
            return None
        fields[match[1]] = match[2]
        cursor = match.end()
    if (set(fields) != {'command-name', 'command-message', 'command-args'}
            or content[cursor:].strip()
            or not re.fullmatch(r'/[A-Za-z0-9][A-Za-z0-9_:-]*', fields['command-name'])):
        return None
    return fields


def command_envelope(content, expected, allowed_skills=frozenset()):
    fields = parse_command_envelope(content)
    if not fields:
        return False
    command, arguments = fields['command-name'], fields['command-args']
    skill = skill_invocation(expected, allowed_skills)
    if skill:
        return (command, arguments) == skill
    if isinstance(expected, str) and expected.startswith('/model ') and MODEL_ID.fullmatch(expected[7:]):
        return command == '/model' and fields['command-message'] == 'model' and arguments == expected[7:]
    name = rename_argument(expected)
    if name is not None:
        return command == '/rename' and fields['command-message'] == 'rename' and arguments == name
    return expected in SAFE_COMMANDS and command == expected and not arguments.strip()



def run(*args):
    # Keep the existing adapter boundary, but never turn a prompt into argv.
    match args:
        case ('--session', name, 'agent', 'prompt', pane, text):
            return herdr_prompt.send(name, pane, text)
        case ('--session', _, 'agent', 'list') | ('--session', _, 'agent' | 'pane', 'get', _):
            pass
        case ('--session', _, 'pane', 'process-info', '--pane', _) | ('--session', _, 'agent', 'send-keys', _, 'esc'):
            pass
        case _:
            raise RuntimeError('Unsupported Herdr operation')
    result = subprocess.run(['herdr', *args], capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError('Herdr query failed')
    return json.loads(result.stdout)['result']


def claude_integration_installed():
    """True/False from `herdr integration status`; None when it cannot be determined."""
    try:
        result = subprocess.run(['herdr', 'integration', 'status'], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    for line in result.stdout.splitlines():
        name, _, state = line.partition(':')
        if name.strip() == 'claude':
            return not state.strip().startswith('not installed')
    return None


TITLE_WINDOW_BYTES = 256 * 1024


@lru_cache(maxsize=256)
def saved_session_title(path, session, stamp):
    """Display metadata only, bounded and cached by exact source identity/stat."""
    try:
        with Path(path).open('rb') as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != stamp:
                return None
            titles = {}
            # Names are normally repeated near the tail. Include the head for
            # sessions whose original title precedes a large tool-heavy turn.
            starts = [0] if info.st_size <= 2 * TITLE_WINDOW_BYTES else [0, info.st_size - TITLE_WINDOW_BYTES]
            for start in starts:
                stream.seek(start)
                if start:
                    stream.readline(TITLE_WINDOW_BYTES)  # Drop a partial record.
                data = stream.read(2 * TITLE_WINDOW_BYTES if len(starts) == 1 else TITLE_WINDOW_BYTES)
                for line in data.splitlines(keepends=True):
                    if not line.endswith(b'\n'):
                        continue
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(row, dict) or row.get('sessionId') != session or row.get('isSidechain'):
                        continue
                    kind = row.get('type')
                    field = {'custom-title': 'customTitle', 'ai-title': 'aiTitle'}.get(kind) if isinstance(kind, str) else None
                    value = row.get(field) if field else None
                    if isinstance(value, str) and value.strip() and len(value.encode('utf-8')) <= 4096:
                        title = display_text(value).strip()
                        if title:
                            titles[field] = title
            after = os.fstat(stream.fileno())
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) != stamp:
                return None
            return titles.get('customTitle') or titles.get('aiTitle')
    except (OSError, ValueError):
        return None


def claude_session_title(agent, session):
    """Prefer live title; never recover by cwd, tab label or another session."""
    title = agent.get('terminal_title_stripped')
    if isinstance(title, str) and title.strip():
        return title
    if not isinstance(session, str) or not re.fullmatch(r'[a-f0-9-]{36}', session):
        return 'Untitled session'
    try:
        paths = list((Path.home() / '.claude/projects').glob('*/' + session + '.jsonl'))
        if len(paths) == 1:
            info = paths[0].stat()
            stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            title = saved_session_title(str(paths[0]), session, stamp)
            if title:
                return title
    except (OSError, ValueError):
        pass
    return 'Untitled session'


def _live_title(value):
    if not isinstance(value, str) or len(value) > 4096:
        return None
    title = display_text(value).strip()
    if title and title.isprintable() and len(title.encode('utf-8')) <= 4096:
        return title
    return None


def _title_sources(agent):
    return {'_native_title': _live_title(agent.get('terminal_title_stripped')),
            '_herdr_title': _live_title(agent.get('title'))}


def discover():
    result = subprocess.run(['herdr', 'session', 'list'], capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError('Herdr discovery failed')
    agents = thread_registry.Discovery()
    for line in result.stdout.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 2 or fields[1] != 'running':
            continue
        server = fields[0]
        try:
            listed = run('--session', server, 'agent', 'list')['agents']
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
            agents.complete = False
            continue  # Show available servers without pruning the saved order.
        for agent in listed:
            if agent.get('agent') == 'codex':
                try:
                    pane, terminal = agent['pane_id'], agent['terminal_id']
                    session, current = codex_adapter.binding(run, server, pane, terminal)
                    key = '\0'.join([server, pane, terminal, session])
                    conversation = current.get('_codex_conversation')
                    capabilities = dict(codex_adapter.CAPABILITIES)
                    if conversation:
                        try:
                            rollout = codex_adapter.transcript(conversation, current.get('_codex_home'))
                            info = rollout.stat()
                            if current.get('_codex_rollout_identity') != (info.st_dev, info.st_ino):
                                raise ValueError('Codex open rollout and saved conversation differ')
                            capabilities.update(structured_messages=True, handsfree=True, commands=['/rename', '/compact', '/clear'], interrupt=True, send_while_busy=True)
                            capabilities['change_model'] = bool(codex_adapter.model_catalog({'conversation': conversation, 'codex_home': current.get('_codex_home')})['options'])
                        except (OSError, ValueError):
                            pass  # A verified hook can precede rollout creation.
                    agents.append({'id': hashlib.sha256(key.encode()).hexdigest(),
                                   'server': server, 'pane': pane, 'terminal': terminal, 'session': session,
                                   'project': current.get('cwd') or '(unknown)',
                                   'title': current.get('terminal_title_stripped') or 'Codex session', **_title_sources(current),
                                   'status': current.get('agent_status', 'unknown'), 'cli': 'codex', 'model': None,
                                   'capabilities': capabilities,
                                   'conversation': conversation, 'codex_home': current.get('_codex_home'),
                                   'read_only': False, 'codex_send': True,
                                   'model_notice': 'Codex model is shown only when recorded by the verified conversation.'})
                except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                    agents.complete = False
                continue
            identity = agent.get('agent_session') or {}
            sid = identity.get('value', '')
            if agent.get('agent') != 'claude' or identity.get('kind') != 'id' or not re.fullmatch(r'[a-f0-9-]{36}', sid):
                continue
            key = '\0'.join([server, agent['pane_id'], agent['terminal_id'], sid])
            agents.append({'id': hashlib.sha256(key.encode()).hexdigest(),
                           'server': server, 'pane': agent['pane_id'], 'terminal': agent['terminal_id'], 'session': sid,
                           'project': agent.get('cwd') or '(unknown)',
                           'title': claude_session_title(agent, sid), **_title_sources(agent),
                           'status': agent.get('agent_status', 'unknown'),
                           'cli': 'claude', 'model': None,
                           'capabilities': {'change_cli': False, 'change_model': False},
                           'model_notice': 'Live model is not exposed by the current Herdr adapter.'})
    return agents


def display_text(text):
    """Plain display text, not a terminal emulator or an input/receipt normalizer.

    Drop CSI, OSC and other terminal control strings (including unfinished
    streaming tails) in one pass. Preserve literal escaped examples and Unicode.
    """
    if not re.search(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', text):
        return text
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    output, index = [], 0
    while index < len(text):
        code = ord(text[index])
        index += 1
        if code == 0x1b:
            if index == len(text):
                break
            code = ord(text[index])
            index += 1
            if code not in (0x5b, 0x5d, 0x50, 0x58, 0x5e, 0x5f):
                while 0x20 <= code <= 0x2f and index < len(text):
                    code = ord(text[index])
                    index += 1
                if not 0x30 <= code <= 0x7e:
                    index -= 1  # Preserve non-sequence text, including newlines.
                continue
            mode = 'csi' if code == 0x5b else 'osc' if code == 0x5d else 'string'
        elif code == 0x9b:
            mode = 'csi'
        elif code in (0x90, 0x98, 0x9d, 0x9e, 0x9f):
            mode = 'osc' if code == 0x9d else 'string'
        else:
            if code >= 0x20 and not 0x7f <= code <= 0x9f or code in (9, 10):
                output.append(chr(code))
            continue
        if mode == 'csi':
            while index < len(text):
                code = ord(text[index])
                if code in (0x18, 0x1a):  # CAN/SUB cancel the sequence.
                    index += 1
                    break
                if code == 0x1b:  # A new escape starts another sequence.
                    break
                if 0x40 <= code <= 0x7e:
                    index += 1
                    break
                if code in (9, 10) or code >= 0x80:
                    break  # Preserve layout/Unicode after malformed CSI.
                index += 1
        else:
            while index < len(text):
                # BEL terminates OSC only; CAN/SUB cancel every string type.
                if text[index] in ('\x18', '\x1a', '\x9c') or (mode == 'osc' and text[index] == '\x07'):
                    index += 1
                    break
                if text.startswith('\x1b\\', index):
                    index += 2
                    break
                index += 1
    return ''.join(output)


def _review_agent_launch(row, parent, prompt):
    """Bind a native async launch to an Agent call inside the verified turn."""
    result = row.get('toolUseResult')
    if (not isinstance(result, dict) or result.get('isAsync') is not True
            or result.get('status') != 'async_launched' or not parent
            or parent.get('type') != 'assistant' or parent.get('isMeta') or parent.get('isCompactSummary')
            or row.get('sourceToolAssistantUUID') != parent['uuid'] or row['message'].get('role') != 'user'
            or not isinstance(prompt.get('promptId'), str) or not prompt['promptId']
            or row.get('promptId') != prompt['promptId'] or not prompt.get('sessionId')
            or row.get('sessionId') != prompt['sessionId'] or parent.get('sessionId') != prompt['sessionId']):
        return None
    task, output = result.get('agentId'), result.get('outputFile')
    if (not isinstance(task, str) or not re.fullmatch(r'a[0-9a-f]{16}', task)
            or not isinstance(output, str) or not output or re.search(r'[<>\r\n]', output)):
        return None
    blocks = row['message']['content']
    message = parent.get('message') or {}
    calls = message.get('content')
    if (message.get('role') != 'assistant' or len(blocks) != 1 or blocks[0].get('is_error')
            or not isinstance(blocks[0].get('tool_use_id'), str) or not blocks[0]['tool_use_id']
            or not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict)
            or calls[0].get('type') != 'tool_use' or calls[0].get('name') != 'Agent'
            or calls[0].get('id') != blocks[0]['tool_use_id']):
        return None
    return task, output, blocks[0]['tool_use_id']


def _native_completion(row, prompt):
    # A pasted notification cannot supply native row provenance.
    origin = row.get('origin')
    if (not isinstance(origin, dict) or origin.get('kind') != 'task-notification'
            or origin.get('producer') != 'session-task' or not isinstance(origin.get('runId'), str)
            or not origin['runId'] or row.get('promptSource') != 'system' or row.get('rowSource') != 'recorded'
            or row.get('turnOrigin') != 'task_notification' or row.get('queueSkipAttachments') is not True
            or not isinstance(row.get('promptId'), str) or not row['promptId'] or row.get('turnPromptId') != row['promptId']
            or row['promptId'] == prompt.get('promptId') or row.get('sessionId') != prompt.get('sessionId')
            or not isinstance(row.get('message'), dict) or row['message'].get('role') != 'user'):
        return None
    text = row['message'].get('content')
    return text if isinstance(text, str) else None


def _consume_review_completion(row, prompt, pending):
    # Never infer a launch from the notification or open its path.
    text = _native_completion(row, prompt) if pending else None
    if not text:
        return False
    match = re.match(r'<task-notification>\n<task-id>(a[0-9a-f]{16})</task-id>\n'
                     r'(?:<tool-use-id>([^<>\r\n]+)</tool-use-id>\n)?'
                     r'<output-file>([^<>\r\n]+)</output-file>\n<status>completed</status>\n', text)
    if (not match or not text.endswith('\n</task-notification>') or text.count('</task-notification>') != 1
            or text.count('<task-notification>') != 1):
        return False
    task, tool_id, output = match.groups()
    launch = pending.get(task)
    # Older notifications omit the tool ID. A supplied ID must occur once in
    # the header and agree with the original Agent call and its tool result.
    if launch is None:
        return False
    expected_output, expected_tool_id = launch
    if (output != expected_output or (tool_id is not None and tool_id != expected_tool_id)
            or text.find('<tool-use-id>', match.end()) != -1 or text.find('</tool-use-id>', match.end()) != -1):
        return False
    pending[task] = None  # A duplicate launch or completion cannot re-arm it.
    return True


def _unchanged_bytes(path, source_info, start, end):
    """Read part of the exact transcript version already on screen."""
    def unchanged(stream):
        current = os.fstat(stream.fileno())
        return all(getattr(current, field) == getattr(source_info, field)
                   for field in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns'))

    try:
        with path.open('rb') as stream:
            if not unchanged(stream):
                return None
            stream.seek(start)
            data = stream.read(end - start)
            return data if len(data) == end - start and unchanged(stream) else None
    except OSError:
        return None


def _cleared_launch_id(path, source_info):
    """The process launch ID that native rows keep after /clear, or None.

    /clear starts a new session file in the same process. Its rows then name
    the new session in sessionId and the launch in session_id. Accept that one
    ID only when this file opens with the native command, before any input or
    reply, and the launch session's own transcript is beside it.
    """
    data = _unchanged_bytes(path, source_info, 0, min(source_info.st_size, 1024 * 1024))
    cleared = False
    for line in (data or b'').splitlines(keepends=True):
        if not line.endswith(b'\n'):
            return None
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(row, dict) or row.get('sessionId', path.stem) != path.stem:
            return None
        if 'session_id' in row:
            launch = row['session_id']
            try:
                return (launch if cleared and response_status._uuid(launch) and launch != path.stem
                        and path.with_name(launch + '.jsonl').is_file() else None)
            except OSError:
                return None
        if cleared:
            continue
        if row.get('type') == 'assistant':
            return None
        if row.get('type') == 'user' and not row.get('isMeta'):
            message = row.get('message')
            command = parse_command_envelope(message.get('content')) if isinstance(message, dict) else None
            if (not command or command['command-name'] != '/clear' or command['command-args'].strip()
                    or message.get('role') != 'user' or row.get('isSidechain')):
                return None
            cleared = True
    return None


def _transcript_rows(data, data_offset):
    rows, offsets, counts = [], {}, {}
    complete_tail = True
    offset = data_offset
    for line in data.splitlines(keepends=True):
        line_offset, offset = offset, offset + len(line)
        if not line.endswith(b'\n'):
            complete_tail = False
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            complete_tail = False
            continue
        if (not isinstance(row, dict) or (row.get('type') in ('user', 'assistant')
                and not (isinstance(row.get('uuid'), str) and row['uuid']))):
            complete_tail = False
        if isinstance(row, dict) and isinstance(row.get('uuid'), str) and row['uuid']:
            uid = row['uuid']
            counts[uid] = counts.get(uid, 0) + 1
            if not row.get('isSidechain'):
                rows.append(row)
                offsets[uid] = line_offset
    return rows, offsets, counts, complete_tail


def _request_bookkeeping(row):
    """UUID-less context snapshots are not new turns or live tool results."""
    kind = row.get('type')
    if 'uuid' in row or 'parentUuid' in row or 'sourceToolAssistantUUID' in row:
        return False
    if 'message' not in row:
        return kind in ('api-request', 'api-request-blob', 'file-history-snapshot', 'last-prompt',
                        'custom-title', 'ai-title', 'agent-name', 'mode', 'permission-mode',
                        'atis-latch', 'pr-link', 'api-request-route')
    message = row['message']
    if (kind != 'api-request-blob' or not response_status._digest(row.get('hash'))
            or not isinstance(message, dict) or message.get('role') not in ('assistant', 'user')):
        return False
    blocks = message.get('content')
    allowed = ('tool_use',) if message['role'] == 'assistant' else ('text', 'tool_result')
    return (isinstance(blocks, list) and bool(blocks)
            and all(isinstance(b, dict) and b.get('type') in allowed for b in blocks))


def _no_output_recovery(row, turn):
    message = row.get('message')
    return (row.get('type') == 'user' and row.get('isMeta') is True and row.get('turnCompanion') is True
            and row.get('promptId') == turn and 'turnOrigin' not in row and 'sourceToolAssistantUUID' not in row
            and isinstance(message, dict) and message.get('role') == 'user' and isinstance(message.get('content'), str)
            and re.fullmatch(r'(?:(<system-reminder>)\s*)?\[Your previous response had no visible output\. '
                             r'Please continue and produce a user-visible response\.\]'
                             r'(?(1)\s*</system-reminder>)', message['content'].strip()))


def _silent_work(records, segment, counts, session):
    """Return 'empty' or 'tools' only for a complete, linked request sequence.

    Parallel results branch off their own calls, not necessarily off the
    preceding row. Check every physical record, including those siblings.
    """
    prompt, stop = segment[0], segment[-2]
    turn = prompt['promptId']
    calls, pending, started = {}, {}, {}
    previous = None
    requested = recovery = False
    for row in records:
        kind = row.get('type')
        default = session if kind == 'file-history-snapshot' else None
        if (row.get('sessionId', default) != session or row.get('session_id', session) != session
                or row.get('turnPromptId', turn) != turn or row.get('promptId', turn) != turn
                or row.get('isSidechain') or row.get('isCompactSummary') or row.get('isApiErrorMessage')
                or row.get('error') or row.get('interrupted') or 'sourceToolUseID' in row):
            return None
        if 'uuid' not in row:
            if kind == 'call-started':
                tool = row.get('toolUseId')
                if (not requested or recovery or not isinstance(tool, str) or tool in started
                        or 'message' in row or 'sourceToolAssistantUUID' in row or 'parentUuid' in row):
                    return None
                started[tool] = (row.get('name'), row.get('input'))
            elif not _request_bookkeeping(row):
                return None
            elif kind == 'api-request':
                if requested or pending or row.get('querySource', 'repl_main_thread') != 'repl_main_thread':
                    return None
                requested = True
            continue
        uid = row['uuid']
        if not response_status._uuid(uid) or counts.get(uid) != 1:
            return None
        if previous is None:
            if row != prompt or 'sourceToolAssistantUUID' in row:
                return None
            previous = uid
            continue
        source = row.get('sourceToolAssistantUUID')
        if 'sourceToolAssistantUUID' in row:
            if not isinstance(source, str) or source not in pending or row.get('parentUuid') != source:
                return None
        elif row.get('parentUuid') != previous:
            return None
        previous = uid
        if row == stop:
            if (not requested or pending or (calls and not recovery)
                    or any(calls.get(key) != value for key, value in started.items())):
                return None
            return 'tools' if calls else 'empty'
        if recovery:
            return None
        message = row.get('message')
        if kind == 'attachment':
            attachment = row.get('attachment')
            if not requested or source or 'message' in row or not isinstance(attachment, dict):
                return None
            if attachment.get('type') == 'hook_success':
                tool = attachment.get('toolUseID')
                if (attachment.get('hookEvent') != 'PreToolUse' or attachment.get('exitCode') != 0
                        or not isinstance(tool, str) or tool not in calls):
                    return None
            elif attachment.get('type') != 'deferred_tools_record':
                return None
            continue
        if not requested or not isinstance(message, dict) or message.get('role') != kind:
            return None
        if _no_output_recovery(row, turn):
            if pending:
                return None
            requested, recovery = False, True
            continue
        blocks = message.get('content')
        if (row.get('isMeta') or row.get('turnCompanion') or not isinstance(blocks, list)
                or len(blocks) != 1 or not isinstance(blocks[0], dict)):
            return None
        block = blocks[0]
        if kind == 'assistant' and not source and message.get('stop_reason') == 'tool_use':
            tool, name, args = block.get('id'), block.get('name'), block.get('input')
            if (block.get('type') != 'tool_use' or not isinstance(tool, str) or not tool or tool in calls
                    or not isinstance(name, str) or not name or not isinstance(args, dict)
                    or args.get('run_in_background', False) is not False
                    or name in ('Agent', 'Task', 'Monitor', 'CronCreate', 'Workflow', 'ScheduleWakeup')):
                return None
            calls[tool] = (name, args)
            pending[uid] = tool
        elif kind == 'user' and source and row.get('promptId') == turn:
            result = row.get('toolUseResult')
            if (block.get('type') != 'tool_result' or block.get('is_error', False) is not False
                    or block.get('tool_use_id') != pending[source]
                    or not isinstance(result, (dict, list)) or isinstance(result, dict) and
                    (result.get('interrupted') or result.get('error') or 'backgroundTaskId' in result
                     or 'backgroundOutputPath' in result)):
                return None
            del pending[source]
            if not pending:
                requested = False
        else:
            return None
    return None


def _silent_turns(data, start, chain, counts, offsets, session, receipts, latest_interrupt, settle):
    """Prove a stopped turn from the active chain and physical records."""
    def consistent(row):
        # File history is the only supported record without a session ID.
        default = session if row.get('type') == 'file-history-snapshot' else None
        return (row.get('sessionId', default) == session and row.get('session_id', session) == session
                and not row.get('isSidechain') and not row.get('isCompactSummary')
                and not row.get('isApiErrorMessage') and not row.get('error') and not row.get('interrupted')
                and 'sourceToolUseID' not in row and 'sourceToolAssistantUUID' not in row)

    def human(row):
        return (row.get('type') == 'user' and row.get('turnOrigin') == 'human' and consistent(row)
                and not row.get('isMeta') and not row.get('turnCompanion') and response_status._uuid(row['uuid'])
                and response_status._uuid(row.get('promptId')) and row.get('turnPromptId') == row['promptId']
                and isinstance(row.get('message'), dict) and row['message'].get('role') == 'user'
                and isinstance(row['message'].get('content'), str) and row['message']['content'].strip()
                and not row['message']['content'].lstrip().startswith(('<', '[Request interrupted by user')))

    def peer(row):
        origin = row.get('origin')
        message = row.get('message')
        return (row.get('type') == 'user' and consistent(row) and row.get('isMeta') is True
                and row.get('turnOrigin') == 'peer' and row.get('promptSource') == 'system'
                and row.get('queueSkipSlashCommands') is True and row.get('queueSkipAttachments') is True
                and response_status._uuid(row.get('promptId')) and row.get('turnPromptId') == row['promptId']
                and isinstance(origin, dict) and origin.get('verifiedLocal') is True and origin.get('kind') == 'peer'
                and response_status._uuid(origin.get('msg_id')) and isinstance(origin.get('body'), str)
                and origin['body'].strip() and isinstance(message, dict) and message.get('role') == 'user'
                and isinstance(message.get('content'), str) and origin['body'] in message['content'])

    if not response_status._uuid(session):
        return
    # Walk back from a clean stop. Only the newest turn can carry an
    # unreceipted peer status. Never attach it to visible history.
    for j, end in enumerate(chain):
        if end.get('subtype') != 'turn_duration' or j + 2 >= len(chain):
            continue
        stop = chain[j + 1]
        i = j + 2
        # Do not reparse completed answers. Tool turns must end in the
        # CLI's own recovery attempt; an idle session alone proves nothing.
        if chain[i].get('type') != 'user':
            continue
        if chain[i].get('turnCompanion') is True:
            i += 1
            while i < len(chain) and (chain[i].get('type') in ('assistant', 'attachment')
                                      or 'sourceToolAssistantUUID' in chain[i]):
                i += 1
        if i == len(chain):
            continue
        prompt = chain[i]
        uid = prompt['uuid']
        is_peer = peer(prompt)
        if is_peer:
            arrival = connectors.explicit_stamp(prompt.get('timestamp'))
            if uid in receipts or (latest_interrupt is not None and
                                   (not arrival or latest_interrupt >= arrival.timestamp())):
                continue
            rid, interrupted = prompt['origin']['msg_id'], None
        elif uid in receipts and human(prompt):
            rid, thread, digest, baseline, interrupted = receipts[uid]
            text = prompt['message']['content']
            encoded = json.dumps(dict(request_id=rid, thread=thread, text=text), sort_keys=True)
            if (not start <= baseline <= offsets[uid] or len(text) > 32768 or text.lstrip().startswith(('/', '<'))
                    or digest != hashlib.sha256(encoded.encode()).hexdigest()):
                continue
        else:
            continue
        turn = prompt['promptId']
        if (stop.get('type') != 'system' or stop.get('subtype') != 'stop_hook_summary'
                or stop.get('preventedContinuation') is not False or stop.get('hasOutput') is not False
                or stop.get('hookErrors') != [] or stop.get('failedHookErrorIndexes') != [] or stop.get('stopReason')
                or end.get('type') != 'system' or end.get('subtype') != 'turn_duration'
                or type(end.get('durationMs')) is not int or end['durationMs'] <= 0):
            continue
        if interrupted is not None:
            finished = connectors.stamp(end.get('timestamp'))
            if not finished or interrupted <= finished.timestamp():
                continue
        # Only a distinct, linked human prompt seals a historical boundary.
        # A late answer, attachment, task notification or fork cannot do so.
        after = j
        if after and chain[after - 1].get('subtype') == 'away_summary':
            recap = chain[after - 1]
            if (recap.get('type') != 'system' or recap.get('isMeta') is not False
                    or 'preventedContinuation' in recap or offsets[recap['uuid']] <= offsets[end['uuid']]
                    or not isinstance(recap.get('content'), str) or not recap['content'].strip()):
                continue
            after -= 1
        later = chain[after - 1] if after else None
        if later and (is_peer or not human(later) or later['promptId'] == turn
                      or counts[later['uuid']] != 1 or offsets[later['uuid']] <= offsets[end['uuid']]):
            continue
        segment = chain[j:i + 1][::-1]
        tail = chain[after:j + 2][::-1]
        if any(not consistent(r) or r.get('promptId', turn) != turn or r.get('turnPromptId', turn) != turn
               or counts[r['uuid']] != 1 or not response_status._uuid(r['uuid']) or 'message' in r
               or type(r.get('isMeta', False)) is not bool for r in tail):
            continue
        # _silent_work checks uniqueness for the whole physical span, not
        # just the winning branch. Reject a chain that runs back in the file.
        if any(offsets[a['uuid']] >= offsets[b['uuid']] for a, b in zip(segment, segment[1:])):
            continue
        finish = offsets[later['uuid']] - start if later else len(data)
        raw = data[offsets[uid] - start:finish]
        try:
            records = settle([response_status._json(line) for line in raw.splitlines()])
        except (ValueError, RecursionError):
            continue
        if not records or records[0] != prompt or records[-len(tail):] != tail:
            continue
        work = _silent_work(records, segment, counts, session)
        if work and (not is_peer or work == 'tools'):
            # Include the duration itself, but not a subsequent idle recap.
            boundary = offsets[tail[2]['uuid']] - offsets[uid] if len(tail) == 3 else len(raw)
            proof = (rid, hashlib.sha256(raw[:boundary]).digest())
            yield uid, proof, bool(later), 'peer' if is_peer else work


class SilentTurnTracker:
    """Two independent stable reads, separated by a settling interval.

    Keep only proof hashes, never prompts. Pending reads cannot use the
    unchanged-response shortcut. A later turn cannot claim an earlier reply.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.seen = {}

    def decorate(self, binding, messages, candidates, ready):
        with self.lock:
            now = time.monotonic()
            prior = self.seen.pop(binding, {})
            current, confirmed = {}, {}
            for uid, proof, historical, kind in candidates:
                key = (uid, proof)
                since, settled = prior.get(key, (now, False))
                if not ready and not (historical and settled):
                    continue
                current[key] = (since, settled or now - since >= 1)
                if current[key][1]:
                    confirmed[uid] = kind
            if current:
                self.seen[binding] = current
                if len(self.seen) > 128:
                    self.seen.pop(next(iter(self.seen)))
            for message in messages:
                if message['role'] == 'user' and message['id'] in confirmed:
                    message['silent_turn'] = True
                    if confirmed[message['id']] == 'tools':
                        message['silent_after_tools'] = True
            return len(current) != len(confirmed), 'peer' in confirmed.values()


def _input_queued(before, tail, truncated=False):
    """Whether saved input is still waiting after the reply that starts this tail.

    before is the retained transcript up to that reply. A removal names only
    text, so identical text queued earlier is assumed to be the copy removed.
    When older history is missing, that earlier copy may be out of sight.
    """
    queued, earlier, unseen = [], None, False
    for line in tail.splitlines()[1:]:
        if b'queue-operation' in line:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                return True
            if isinstance(row, dict) and row.get('type') == 'queue-operation':
                operation, item = row.get('operation'), row.get('content')
                if operation == 'enqueue':
                    queued.append(item)
                elif operation == 'remove':
                    if earlier is None:
                        earlier, known = _queued_before(before)
                        unseen = truncated and not known
                    if item in earlier:
                        earlier.remove(item)
                    elif item in queued and not unseen:
                        queued.remove(item)
                elif operation == 'popAll':
                    queued, earlier, unseen = [], [], False
                else:
                    # A dequeue starts a new turn and never names its item.
                    return True
    return bool(queued)


def _queued_before(data):
    """Items that may still wait, and whether the queue was once seen empty.

    A dequeue names nothing, so it clears nothing.
    """
    items, known = [], False
    for line in data.splitlines():
        if b'queue-operation' in line:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict) and row.get('type') == 'queue-operation':
                operation, item = row.get('operation'), row.get('content')
                if operation == 'enqueue':
                    items.append(item)
                elif operation == 'remove' and item in items:
                    items.remove(item)
                elif operation == 'popAll':
                    items, known = [], True
    return items, known


def recent(path, limit=None, max_bytes=2 * 1024 * 1024, *, review_origins=(),
           silent_receipts=None, silent_candidates=None, latest_interrupt=None):
    """Bounded active-chain tail, with optional exact receipt-backed review origins."""
    from datetime import datetime, timedelta, timezone
    with path.open('rb') as stream:
        size = stream.seek(0, 2)
        start = max(0, size - max_bytes)
        stream.seek(start)
        if start:
            stream.readline(max_bytes)  # Oversized partial records stay bounded.
        data_offset = stream.tell()
        source_info = os.fstat(stream.fileno())
        data = stream.read(max_bytes)
        after_read = os.fstat(stream.fileno())
    rows, offsets, counts, complete_tail = _transcript_rows(data, data_offset)
    by_id = {r['uuid']: r for r in rows}
    chain, seen = [], set()
    current = rows[-1] if rows else None
    while current and current['uuid'] not in seen:
        seen.add(current['uuid'])
        chain.append(current)
        parent = current.get('parentUuid')
        current = by_id.get(parent) if isinstance(parent, str) else None
    active_chain = list(chain)

    def raw_user_text(row):
        message = row.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, str):
            return content
        if (isinstance(content, list) and content and all(isinstance(block, dict)
                and block.get('type') == 'text' and isinstance(block.get('text'), str) for block in content)):
            return '\n'.join(block['text'] for block in content)
        return None

    # Receipt candidates are private journal data, never transcript annotations.
    # Recheck the actual open file and raw saved turn before adding any provenance.
    verified, sessions = {}, set()
    stable = ((source_info.st_dev, source_info.st_ino, source_info.st_size, source_info.st_mtime_ns, source_info.st_ctime_ns)
              == (after_read.st_dev, after_read.st_ino, after_read.st_size, after_read.st_mtime_ns, after_read.st_ctime_ns))
    launch_id = []

    def settle(records):
        """Read a proven launch ID as this session; leave any other ID to fail."""
        foreign = [r for r in records if isinstance(r, dict) and r.get('session_id', path.stem) != path.stem]
        if foreign and not launch_id:
            launch_id.append(_cleared_launch_id(path, source_info))
        for r in foreign:
            if launch_id[0] and r['session_id'] == launch_id[0]:
                r['session_id'] = path.stem
        return records

    if (silent_receipts is not None and silent_candidates is not None and stable and complete_tail
            and data_offset + len(data) == source_info.st_size
            and active_chain and active_chain[-1].get('parentUuid') not in seen):
        settle(rows)
        silent_candidates.extend(_silent_turns(data, data_offset, active_chain, counts, offsets,
                                               path.stem, silent_receipts, latest_interrupt, settle))
    for receipt in review_origins if stable else ():
        uid = receipt['observed_uuid']
        row = by_id.get(uid)
        if (not row or counts[uid] != 1 or row.get('type') != 'user' or row.get('isMeta')
                or row.get('isCompactSummary') or row.get('isSidechain')
                or receipt['source'] != str(path) or receipt['dev'] != source_info.st_dev
                or receipt['inode'] != source_info.st_ino or not 0 <= receipt['offset'] <= offsets[uid]
                or row.get('sessionId', receipt['session_key']) != receipt['session_key']):
            continue
        text = raw_user_text(row)
        if text != receipt['text']:
            # Native paste transport may add whitespace outside the envelope.
            # Its LF delimiters and exact body remain part of the proof grammar.
            pasted = re.fullmatch(r'\s*<pasted_content id="([A-Za-z0-9_-]{1,64})">\n([\s\S]*)\n</pasted_content id="\1">\s*', text or '')
            if not pasted or pasted.group(2) != receipt['text']:
                continue
        verified[uid] = {'schema_version': 1, 'request_id': receipt['request_id'],
                         'action': receipt['action'], 'prompt_id': uid}
        sessions.add(receipt['session_key'])

    def safe_node(row):
        return (counts[row['uuid']] == 1 and not row.get('isSidechain')
                and ('sessionId' not in row or row['sessionId'] in sessions))

    def safe_edge(child, parent):
        return safe_node(parent) and offsets[parent['uuid']] < offsets[child['uuid']]

    safe_chain = (len(sessions) == 1 and all(safe_node(row) for row in chain)
                  and all(safe_edge(child, parent) for child, parent in zip(chain, chain[1:]))
                  and (not chain or chain[-1].get('parentUuid') not in seen))
    if not safe_chain:
        verified = {}
    if verified and chain:
        # Only exact CLI compaction edges may bridge segments. Build the entire
        # extension transactionally: no receipt reached means no restored rows.
        extension, bridge_seen, hops = [], set(seen), 0
        proof_reached = any(row['uuid'] in verified for row in chain)
        cursor = chain[-1]
        while True:
            parent_id = cursor.get('parentUuid')
            logical_edge = parent_id is None
            if parent_id is None:
                if cursor.get('type') == 'system' and cursor.get('subtype') == 'compact_boundary':
                    if ('parentUuid' not in cursor or cursor.get('isMeta') or cursor.get('isCompactSummary')
                            or hops >= 8):
                        verified = {}
                        break
                    parent_id = cursor.get('logicalParentUuid')
                    hops += 1
                else:
                    # A normal root completes the validated walk. Keep every
                    # receipt origin, so overlapping requests cannot disappear
                    # from a fresh client's ambiguity checks.
                    if proof_reached:
                        chain.extend(extension)
                    break
            parent = by_id.get(parent_id) if isinstance(parent_id, str) else None
            if (parent is None and start and not logical_edge and isinstance(parent_id, str)
                    and proof_reached and parent_id not in counts):
                # An ordinary parent can be beyond the existing byte tail. This
                # is not permission to skip a missing logical compaction edge.
                chain.extend(extension)
                break
            if not parent or parent_id in bridge_seen or not safe_edge(cursor, parent):
                verified = {}
                break
            extension.append(parent)
            bridge_seen.add(parent_id)
            if parent_id in verified:
                proof_reached = True
            cursor = parent
    model = None
    model_timestamp = None
    for row in active_chain:
        message = row.get('message') or {}
        candidate = message.get('model') if isinstance(message, dict) else None
        if row.get('type') == 'assistant' and isinstance(candidate, str) and candidate.strip() and candidate != '<synthetic>':
            model = candidate
            model_timestamp = row.get('timestamp')
            break
    activity = None
    for row in active_chain:
        if row.get('isCompactSummary'):
            continue
        content = (row.get('message') or {}).get('content', [])
        if row.get('type') == 'assistant' and isinstance(content, list):
            tools = [b for b in content if isinstance(b, dict) and b.get('type') == 'tool_use']
            if tools:
                tool = tools[-1]
                inputs = tool.get('input') or {}
                description = inputs.get('description') if isinstance(inputs, dict) else None
                activity = {'id': row['uuid'], 'text': display_text('Tool: ' + str(tool.get('name', 'unknown')) + (' - ' + description if isinstance(description, str) else ''))[:200], 'timestamp': row.get('timestamp')}
                break
            texts = [b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text']
            if any(texts):
                activity = {'id': row['uuid'], 'text': 'Assistant update: ' + display_text(' '.join(texts))[:180], 'timestamp': row.get('timestamp')}
                break
    messages = []
    turn_origin = None
    interrupted_review = False
    pending_agents = {}
    for row in reversed(chain):
        if row.get('type') not in ('user', 'assistant') or row.get('isMeta') or row.get('isCompactSummary'):
            continue
        content = (row.get('message') or {}).get('content', [])
        if row['type'] == 'user':
            tool_reply = isinstance(content, list) and content and all(
                isinstance(block, dict) and block.get('type') == 'tool_result' for block in content)
            prompt = by_id[turn_origin['prompt_id']] if turn_origin else None
            if tool_reply:
                if prompt:
                    launch = _review_agent_launch(row, by_id.get(row.get('parentUuid')), prompt)
                    if launch:
                        task, output, tool_id = launch
                        pending_agents[task] = None if task in pending_agents else (output, tool_id)
            elif prompt and _consume_review_completion(row, prompt, pending_agents):
                continue  # Bookkeeping only: retain, never create or restore, the current origin.
            else:
                # Real input, including hidden commands and lookalikes, ends the turn.
                pending_agents.clear()
                interrupted_review = interrupted_review or turn_origin is not None
                turn_origin = verified.get(row['uuid'])
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = '\n'.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text')
        else:
            continue
        # Presentation only: the transcript and receipt matcher keep raw text.
        text = display_text(text)
        # Expose only an exact rename confirmation paired with its preceding
        # user command. Other local stdout stays hidden (including hook output).
        if row.get('type') == 'user' and messages:
            previous = messages[-1]
            name = rename_argument(previous['text']) if previous.get('kind') == 'command' else None
            if (name is not None and by_id.get(previous['id'], {}).get('type') == 'user'
                    and text.strip() == '<local-command-stdout>Session renamed to: ' + name + '</local-command-stdout>'
                    and row.get('parentUuid') == previous['id']):
                previous['command_ack'] = 'Session renamed to: ' + name
                continue
        # Only native user records establish command provenance. Assistant
        # examples remain assistant prose even when the whole envelope matches.
        command = parse_command_envelope(text) if row['type'] == 'user' else None
        if command:
            interrupted_review = False
            name, arguments = command['command-name'], command['command-args']
            messages.append({'id': row['uuid'], 'role': 'system', 'kind': 'command',
                             'text': name + (' ' + arguments.strip() if arguments.strip() else ''),
                             'timestamp': row.get('timestamp')})
            continue
        if text.strip() and not text.lstrip().startswith(('<task-notification>', '<system-reminder>',
                                                        '<local-command-stdout>', '<local-command-caveat>')):
            visible = {'id': row['uuid'], 'role': row['type'], 'text': text[:64000],
                       'timestamp': row.get('timestamp') if isinstance(row.get('timestamp'), str) else None}
            # Final saved prose, not a tool/intermediate update or idle heuristic.
            # Native status snapshots may enrich only this explicitly final row.
            native = row.get('message')
            if (row['type'] == 'assistant' and isinstance(native, dict)
                    and native.get('stop_reason') == 'end_turn'
                    and isinstance(content, list)
                    and not any(isinstance(block, dict) and block.get('type') == 'tool_use' for block in content)):
                fields = response_status.public_fields({'model': native.get('model'),
                    'context_input_tokens': response_status.input_context_tokens(native.get('usage'))})
                visible['response_status'] = fields
            if row['type'] == 'user':
                interrupted_review = False
            if turn_origin is not None:
                visible['harken_pr_origin'] = dict(turn_origin)
            elif interrupted_review:
                # Keep hidden input private but distinguish it from a missing
                # receipt on a duplicate in the same visible review turn.
                visible['harken_pr_interrupted'] = True
            messages.append(visible)
    if limit is not None:
        selected = messages[-limit:]
        pruned = len(messages) > limit
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

        def within_day(message):
            value = message.get('timestamp')
            if not isinstance(value, str):
                return False
            value = value.strip()
            if not re.match(r'^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}', value):
                return False
            try:
                stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                return stamp.astimezone(timezone.utc) >= cutoff
            except (ValueError, OverflowError):
                return False

        anchors = [i for i, message in enumerate(messages)
                   if (message['role'] == 'user' and message.get('kind') != 'command')
                   or (message.get('kind') == 'command' and
                       re.fullmatch(r'/pr (?:(?:review|rereview) [^\r\n]+|address-comments https://[A-Za-z0-9.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]{0,9})', message.get('text', '')))]
        if not anchors:
            # A bounded tail can begin after its prompt. Preserve the newest
            # 20 assistant updates and their trailing commands in that case.
            anchors = [i for i, message in enumerate(messages) if message['role'] == 'assistant']
        if not anchors:
            anchors = list(range(len(messages)))  # Command-only history.
        protected = set(anchors[-20:])
        boundaries = ([0] if anchors and anchors[0] else []) + anchors + [len(messages)]
        selected = []
        for first, last in zip(boundaries, boundaries[1:]):
            group = messages[first:last]
            if first in protected or any(within_day(message) for message in group):
                selected.extend(group)
        pruned = len(selected) < len(messages)
    if pruned and verified:
        # Retention must not erase an older, potentially overlapping review and
        # thereby make a later saved result look uniquely attributable. Detect
        # these boundaries only to withhold assistant proof, never to grant it.
        def review_target(message):
            text = message['text']
            if message.get('kind') == 'command':
                target = re.match(r'^/pr (?:review|rereview) ([^\s]+)(?:\s|$)', text)
                if not target:
                    return None
                value = target.group(1)
                if re.fullmatch(r'#?[1-9][0-9]{0,9}', value):
                    return (None, int(value.lstrip('#')))
            elif message['role'] == 'user':
                pasted = re.fullmatch(r'\s*<pasted_content id="([A-Za-z0-9_-]{1,64})">\n([\s\S]*)\n</pasted_content id="\1">\s*', text)
                if pasted:
                    text = pasted.group(2)
                target = re.match(r'^(?:Review|Re-review) (https://[^\s]+) using the PR skill and a read-only subagent\.', text)
                if not target:
                    return None
                value = target.group(1)
            else:
                return None
            canonical = re.fullmatch(r'https://([A-Za-z0-9.-]+)(/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]{0,9})', value)
            if canonical:
                return (canonical.group(1).lower() + canonical.group(2), int(canonical.group(3)))
            return None

        retained = {message['id'] for message in selected}
        removed, ambiguous = set(), set()
        for message in messages:
            target = review_target(message)
            if target is not None:
                if message['id'] not in retained:
                    removed.add(target)
                elif message.get('harken_pr_origin') and (target in removed or (None, target[1]) in removed):
                    ambiguous.add(message['harken_pr_origin']['prompt_id'])
            origin = message.get('harken_pr_origin')
            if message['role'] == 'assistant' and origin and origin['prompt_id'] in ambiguous:
                message.pop('harken_pr_origin', None)
    # The last *visible* message may predate hidden input, tools or an
    # incomplete write. Only skip known, linked end-of-turn bookkeeping.
    final = None
    if stable and complete_tail and selected and 'response_status' in selected[-1]:
        for index, row in enumerate(active_chain, 1):
            uid = row['uuid']
            if rows[-index] is not row or counts[uid] != 1 or row.get('sessionId', path.stem) != path.stem:
                break
            if uid == selected[-1]['id']:
                content = row['message']['content']
                prose = [block for block in content if not isinstance(block, dict)
                         or block.get('type') not in ('thinking', 'redacted_thinking')]
                if (not row.get('isApiErrorMessage') and all(isinstance(block, dict)
                        and block.get('type') == 'text' and isinstance(block.get('text'), str) for block in prose)
                        and '\n'.join(block['text'] for block in prose) == selected[-1]['text']):
                    final = uid
                    # The end of this reply has all the context an action needs,
                    # whatever started the turn. Newer queued input still wins.
                    if (any(marker in selected[-1]['text'] for marker in ('Next:', RESTART_LINE, RAISE_PR_LINE))
                            and _input_queued(data[:offsets[uid] - data_offset], data[offsets[uid] - data_offset:],
                                              truncated=data_offset > 0)):
                        final = None
                break
            if row.get('type') != 'system':
                break
            if row.get('subtype') == 'away_summary':
                # Native idle recap, never a new answer. Require the same linked
                # tail as duration/stop records, with no embedded message or stop.
                if (row.get('sessionId') != path.stem or row.get('isMeta') is not False
                        or not isinstance(row.get('content'), str) or not row['content'].strip()
                        or 'message' in row or 'preventedContinuation' in row or row.get('isCompactSummary')):
                    break
            elif not (row.get('subtype') == 'turn_duration' or
                      (row.get('subtype') == 'stop_hook_summary' and row.get('preventedContinuation') is False)):
                break
    return {'messages': selected, 'activity': activity, 'model': model, 'model_timestamp': model_timestamp,
            **({'final_response': final} if final else {}),
            'model_source': 'last-assistant-response' if model else None,
            'bounded': bool(start or pruned),
            'notice': 'Recent saved messages; token streaming is not yet supported.'}


PROCEED_TEXT = 'Proceed with the suggested next step in your preceding response.'
RESTART_LINE = 'Authorization required: Reply rhs to restart the Harken backend with its existing settings.'
RESTART_TEXT = 'Restart only the existing Harken backend once with its current settings. Verify the intended changes and preserve authentication, state and native sessions. Stop if unsafe or unrelated changes would go live. Verify service and session continuity afterward.'


RAISE_PR_TEXT = 'raise PR'
RAISE_PR_LINE = 'Authorization required: Reply "raise PR" to commit, push and raise the prepared PR against the specified fork using the PR skill.'


def raise_pr_scope(text):
    """Require a literal pair of repository:branch pins, not free-form instructions."""
    parts = text.split('\n\n')
    if (len(parts) < 2 or parts[-1] != RAISE_PR_LINE or text.count('PR scope:') != 1
            or not parts[-2].startswith('PR scope: ') or len(parts[-2]) > 1024
            or re.search(r'(?m)^ {0,3}(?:```|~~~)', text)):
        return None
    endpoints = parts[-2][len('PR scope: '):].split(' -> ')
    if len(endpoints) != 2:
        return None
    pins = []
    for endpoint in endpoints:
        repo, _, ref = endpoint.partition(':')
        if not re.fullmatch(r'[A-Za-z0-9_./-]+', ref) or not connectors.safe_base_ref(ref):
            return None
        try:
            pins.append((connectors.repository(repo), ref))
        except ValueError:
            return None
    if pins[0] == pins[1] or pins[0][0].split('/')[0] != pins[1][0].split('/')[0]:
        return None
    return parts[-2]


def proceed_id(agent, result):
    return follow_up_id(agent, result, PROCEED_TEXT)


def follow_up_id(agent, result, action):
    """One stable journal key per recommendation, not a bearer credential.

    UUIDv8 is application-defined. Existing transports carry it unchanged;
    ordinary sends use random v4 IDs. Only the client parses Markdown, but
    the server independently requires the fixed prompt and current final turn.
    """
    messages = result.get('messages', [])
    if not messages or not result.get('final_response') or result.get('terminal_preview') or result.get('read_only'):
        return None
    last = messages[-1]
    text = last['text'].replace('\r\n', '\n').rstrip()
    if action == RESTART_TEXT:
        # Only the CLI in this server checkout may receive a restart request.
        # It still owns preflight and execution; Harken never runs a launcher.
        if (agent.get('project') != str(ROOT) or last.get('kind')
                or text.split('\n\n')[-1] != RESTART_LINE):
            return None
    elif action == RAISE_PR_TEXT:
        if (not agent.get('project') or last.get('kind') or not raise_pr_scope(text)
                or sum(m.get('id') == last['id'] for m in messages) != 1):
            return None
    elif action != PROCEED_TEXT or not re.search(r'(?:\A|\n\n)(?:Next:|\*\*Next:\*\*) [^\s][^\n]*\Z', text):
        return None
    if (last['role'] != 'assistant' or last['id'] != result['final_response'] or len(last['text']) >= 64000
            or last.get('harken_pr_origin') or last.get('harken_pr_interrupted') or 'harken-pr-' in text
            or re.search(r'(?m)^(?:\*\*)?Status:', text)
            or len(re.findall(r'(?m)^(?:\*\*)?(?:Next:|Your turn:|Authorization required:)', text)) != 1):
        return None
    # Bind the reply, never the prompt: a peer or background job may have started
    # the turn. The user's own click or confirmation is the consent.
    binding = [agent['id'], agent['session'], agent.get('conversation'), agent.get('project'),
               None, response_fingerprint(result)]
    if action != PROCEED_TEXT:
        binding.append(action)
    raw = bytearray(hashlib.sha256(json.dumps(binding).encode()).digest()[:16])
    raw[6] = 0x80 | (raw[6] & 0x0f)
    raw[8] = 0x80 | (raw[8] & 0x3f)
    return str(uuid.UUID(bytes=bytes(raw)))


def response_fingerprint(result):
    """Only saved assistant prose marks unread; user/tool/status writes do not."""
    for message in reversed(result.get('messages', [])):
        if (message.get('role') == 'assistant' and message.get('kind') != 'command'
                and isinstance(message.get('text'), str) and message['text'].strip()):
            raw = json.dumps([message.get('id'), message['text'], message.get('timestamp')],
                             ensure_ascii=True, separators=(',', ':')).encode()
            return hashlib.sha256(raw).hexdigest()
    return None


def response_timestamp(result):
    """Age of the same saved assistant prose used by response_fingerprint()."""
    from datetime import datetime
    for message in reversed(result.get('messages', [])):
        if (message.get('role') != 'assistant' or message.get('kind') == 'command'
                or not isinstance(message.get('text'), str) or not message['text'].strip()):
            continue
        value = message.get('timestamp')
        if not isinstance(value, str):
            return None
        try:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                return None
            seconds = stamp.timestamp()
            return seconds if 0 <= seconds <= time.time() else None
        except (ValueError, OverflowError, OSError):
            return None
    return None


def background_shell_count(text):
    """Best-effort current Claude footer only, never prose/history or tool output."""
    if not isinstance(text, str) or len(text.encode('utf-8')) > 32768:
        return None
    lines = [line.strip() for line in display_text(text).splitlines() if line.strip()]
    if not lines:
        return None
    footer = lines[-1]
    if not re.match(r'^(?:\u23f5\u23f5 (?:bypass permissions on|accept edits on)|'
                    r'\u23f8 plan mode on|\? for shortcuts)(?:\s|$)', footer):
        return None
    matches = [re.fullmatch(r'([1-9][0-9]{0,2}) shells?', part.strip())
               for part in footer.split('\u00b7')]
    counts = [int(match[1]) for match in matches if match]
    return counts[0] if len(counts) == 1 else None


def live_background_shell_count(agent):
    """Identity-check around a bounded visible footer read; display evidence only."""
    if (not re.fullmatch(r'w[0-9]+:p[0-9]+', agent.get('pane', ''))
            or not re.fullmatch(r'term_[a-f0-9]+', agent.get('terminal', ''))
            or not re.fullmatch(r'[a-f0-9-]{36}', agent.get('session', ''))):
        return None

    def same(current):
        identity = current.get('agent_session') or {}
        return (current.get('agent') == 'claude' and current.get('pane_id') == agent['pane']
                and current.get('terminal_id') == agent['terminal']
                and identity.get('kind') == 'id' and identity.get('value') == agent['session']
                and type(current.get('scroll', {}).get('offset_from_bottom')) is int
                and current['scroll']['offset_from_bottom'] == 0)

    if not same(run('--session', agent['server'], 'pane', 'get', agent['pane'])['pane']):
        return None
    result = subprocess.run(['herdr', '--session', agent['server'], 'agent', 'read', agent['pane'],
                             '--source', 'visible', '--lines', '8', '--format', 'text'],
                            capture_output=True, text=True, timeout=1)
    if result.returncode or not same(run('--session', agent['server'], 'pane', 'get', agent['pane'])['pane']):
        return None
    return background_shell_count(result.stdout)


def resolve_input(event, binding, agents):
    """Require a unique authorized session and the hook's actual native parent."""
    sid = event['session_id']
    if not response_status._uuid(sid) or not getattr(agents, 'complete', True):
        raise ValueError('Incomplete native input identity')
    agent, = [a for a in agents if a['session'] == sid]
    if (agent.get('cli') != 'claude' or agent.get('read_only') or not agent.get('terminal')
            or agent['status'] not in ('idle', 'done', 'blocked', 'working', 'running', 'unknown')
            or (agent['server'], agent['pane']) != (binding['server'], binding['pane'])
            or event['transcript_path'] != str(transcript(agent))
            or SubmissionJournal.process_generation(agent) != f"{binding['pid']}:{binding['start']}"):
        raise ValueError('Unverified native input')
    current = run('--session', agent['server'], 'agent', 'get', agent['pane'])['agent']
    session = current.get('agent_session') or {}
    if (current.get('agent') != 'claude' or current.get('pane_id') != agent['pane']
            or current.get('terminal_id') != agent['terminal'] or session.get('kind') != 'id'
            or session.get('value') != sid):
        raise ValueError('Replaced native input')
    return agent


def live_loop_status(agent, state_dir, owner=None):
    """Read scheduler evidence, distinguishing unknown from verified owner reset."""
    def result(state='unknown', fields=None, current_owner=owner):
        return {'state': state, 'fields': fields or {}, 'owner': current_owner}

    if agent.get('cli') != 'claude':
        return result('reset', current_owner=None)
    if owner is None and not loop_status.has_snapshot(agent.get('session'), state_dir):
        return result()

    def current():
        value = run('--session', agent['server'], 'agent', 'get', agent['pane'])['agent']
        identity = value.get('agent_session') or {}
        # Missing fields mean unavailable, not a proven replacement.
        required = ('agent', 'pane_id', 'terminal_id', 'agent_session')
        if not all(key in value for key in required) or not identity.get('value'):
            return None
        return (value['agent'] == 'claude' and value['pane_id'] == agent['pane']
                and value['terminal_id'] == agent['terminal'] and identity.get('kind') == 'id'
                and identity['value'] == agent['session'])

    def started(native_pid):
        raw = Path('/proc', str(native_pid), 'stat').read_text().rsplit(')', 1)[1].split()
        return None if raw[0] in ('Z', 'X', 'x') else int(raw[19])

    if owner is not None:
        try:
            if started(owner[0]) != owner[1]:
                return result('reset', current_owner=None)
        except FileNotFoundError:
            return result('reset', current_owner=None)
    matched = current()
    if matched is not True:
        return result('reset' if matched is False else 'unknown', current_owner=None if matched is False else owner)
    info = run('--session', agent['server'], 'pane', 'process-info', '--pane', agent['pane'])['process_info']
    processes = [p for p in info.get('foreground_processes', []) if p.get('name') == 'claude']
    if info.get('pane_id') != agent['pane'] or len(processes) != 1:
        return result()
    pid = processes[0].get('pid')
    if type(pid) is not int or pid <= 0:
        return result()
    before = started(pid)
    if type(before) is not int or before <= 0:
        return result('reset', current_owner=None)
    # Read the live process's routing environment, not another session's ambient
    # socket. Only the three binding values are retained by this private helper.
    native = loop_status._proc(pid, '/proc')
    route = native['route']
    if (not native['native'] or native['start'] != before
            or route.get('HERDR_SESSION') != agent['server'] or route.get('HERDR_PANE_ID') != agent['pane']
            or not route.get('HERDR_SOCKET_PATH')):
        return result('reset', current_owner=None)
    current_owner = (pid, before)
    if owner is not None and owner != current_owner:
        return result('reset', current_owner=current_owner)
    try:
        source = transcript(agent)
    except (OSError, ValueError):
        source = None  # A lifecycle tombstone must clear even if its file is gone.
    observation = loop_status.read_loop_observation(agent, pid, started, state_dir=state_dir,
                                                    transcript_path=source,
                                                    socket_path=route['HERDR_SOCKET_PATH'])
    matched = current()
    if matched is False or started(pid) != before:
        return result('reset', current_owner=None)
    if matched is None:
        return result(current_owner=current_owner)
    return result(observation['state'], observation['fields'], current_owner)


class LoopStatusIndex:
    """Last-known scheduler work survives uncertainty, never owner replacement."""
    def __init__(self, state_dir):
        self.state_dir = state_dir
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='harken-loop')
        self.pending = {}
        self.cache = {}
        self.owners = {}

    @staticmethod
    def valid_fields(fields):
        observed = connectors.stamp(fields.get('observed_at')) if isinstance(fields, dict) else None
        if (not isinstance(fields, dict) or set(fields) != {'pending', 'count', 'observed_at', 'verified'}
                or type(fields.get('pending')) is not bool or type(fields.get('verified')) is not bool
                or type(fields.get('count')) is not int or not 0 <= fields['count'] <= 50
                or fields['pending'] != (fields['count'] > 0) or observed is None
                or observed > datetime.now(timezone.utc)):
            return None
        return observed

    def decorate(self, agents):
        now = time.monotonic()
        result = []
        with self.lock:
            present = {tuple(agent[field] for field in ('id', 'server', 'pane', 'terminal', 'session'))
                       for agent in agents if agent.get('cli') == 'claude'}
            if getattr(agents, 'complete', True):
                for key in set(self.pending) - present:
                    self.pending.pop(key).cancel()
            for key, future in list(self.pending.items()):
                if future.done():
                    try:
                        observation, sampled = future.result()
                    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError, subprocess.SubprocessError):
                        observation, sampled = {'state': 'unknown', 'fields': {}}, now
                    previous = self.cache.get(key, ({}, now))[0]
                    owner = observation.get('owner')
                    if owner is not None:
                        self.owners[key] = owner
                    if observation.get('state') == 'reset':
                        fields = {}
                        if owner is None:
                            self.owners.pop(key, None)
                    elif observation.get('state') == 'observed' and self.valid_fields(observation.get('fields')) is not None:
                        fields = dict(observation['fields'])
                        # An explicit authoritative zero is removal evidence even
                        # when its observation is old; unavailable is never zero.
                    else:
                        fields = {**previous, 'verified': False} if previous else {}
                    self.cache[key] = (fields, sampled)
                    del self.pending[key]
            live, candidates = set(), []
            for agent in agents:
                row = dict(agent)
                row.pop('loop_status', None)
                result.append(row)
                if agent.get('cli') != 'claude':
                    continue
                key = tuple(agent[field] for field in ('id', 'server', 'pane', 'terminal', 'session'))
                live.add(key)
                fields, sampled = self.cache.get(key, ({}, float('-inf')))
                observed = self.valid_fields(fields)
                if observed is not None:
                    published = dict(fields)
                    published['verified'] = (fields['verified'] and 0 <= now - sampled < 6
                        and 0 <= (datetime.now(timezone.utc) - observed).total_seconds() <= 30)
                    row['loop_status'] = published
                if now - sampled >= 3 and key not in self.pending:
                    candidates.append((sampled, key, dict(agent)))
            for _, key, agent in sorted(candidates, key=lambda item: item[0])[:max(0, 16 - len(self.pending))]:
                self.pending[key] = self.pool.submit(self._sample, agent, self.owners.get(key))
            if getattr(agents, 'complete', True):
                self.cache = {key: value for key, value in self.cache.items() if key in live}
                self.owners = {key: value for key, value in self.owners.items() if key in live}
        return thread_registry.Discovery(result, complete=getattr(agents, 'complete', True))

    def has_cached_work(self, key):
        with self.lock:
            fields, _ = self.cache.get(key, ({}, None))
            return fields.get('pending') is True

    def _sample(self, agent, owner=None):
        sampled = time.monotonic()
        return live_loop_status(agent, self.state_dir, owner), sampled

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)


class BackgroundShellIndex:
    """Asynchronous, bounded, short-lived display hints; never changes readiness."""
    def __init__(self):
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='harken-footer')
        self.pending = {}
        self.cache = {}

    def decorate(self, agents):
        now = time.monotonic()
        result = []
        with self.lock:
            for key, future in list(self.pending.items()):
                if future.done():
                    try:
                        count, sampled = future.result()
                    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
                        count, sampled = None, now
                    self.cache[key] = (count, sampled)
                    del self.pending[key]
            live, candidates = set(), []
            for agent in agents:
                row = dict(agent)
                row.pop('background_shells', None)
                result.append(row)
                if agent.get('cli') != 'claude':
                    continue
                key = tuple(agent[field] for field in ('id', 'server', 'pane', 'terminal', 'session'))
                live.add(key)
                count, sampled = self.cache.get(key, (None, float('-inf')))
                if type(count) is int and 0 < count <= 999 and 0 <= now - sampled < 6:
                    row['background_shells'] = count
                if now - sampled >= 3 and key not in self.pending:
                    candidates.append((sampled, key, dict(agent)))
            # Never-sampled/oldest bindings go first, independent of sidebar order.
            for _, key, agent in sorted(candidates, key=lambda item: item[0])[:max(0, 32 - len(self.pending))]:
                self.pending[key] = self.pool.submit(self._sample, agent)
            self.cache = {key: value for key, value in self.cache.items() if key in live}
        return thread_registry.Discovery(result, complete=getattr(agents, 'complete', True))

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def has_cached_work(self, key):
        with self.lock:
            count, sampled = self.cache.get(key, (None, None))
            return type(count) is int and 0 < count <= 999 and 0 <= time.monotonic() - sampled < 6

    @staticmethod
    def _sample(agent):
        sampled = time.monotonic()
        return live_background_shell_count(agent), sampled


class ResponseIndex:
    """Bounded response summaries, never operational authorization.

    Unchanged Codex binding/file metadata reuse verification for at most 15
    seconds, without renewal on cache hits. Messages, sends and discovery still
    perform their own full live verification.
    """
    CODEX_VERIFY_SECONDS = 15

    def __init__(self):
        self.lock = threading.Lock()
        self.cache = {}
        self.codex_paths = {}

    def scan(self, agents, *, include_times=False):
        result, timestamps, budget = {}, {}, 32 * 1024 * 1024
        with self.lock:
            for agent in agents:
                if agent.get('cli') == 'codex' and not agent.get('capabilities', {}).get('structured_messages'):
                    self.codex_paths.pop(agent['id'], None)
                    self.cache.pop(agent['id'], None)
                    continue  # A terminal preview cannot prove a response exists.
                try:
                    binding = tuple(agent.get(key) for key in ('id', 'cli', 'server', 'pane', 'terminal',
                                                              'session', 'project', 'conversation', 'codex_home'))
                    verified = self.codex_paths.get(agent['id']) if agent.get('cli') == 'codex' else None
                    now = time.monotonic()
                    if (verified and verified[0] == binding and 0 <= now - verified[1] < self.CODEX_VERIFY_SECONDS):
                        path = verified[2]
                        before = path.stat()
                        current = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                        if current != verified[3]:
                            verified = None
                    else:
                        verified = None
                    if verified is None:
                        self.codex_paths.pop(agent['id'], None)
                        path = transcript(agent)
                        before = path.stat()
                        if agent.get('cli') == 'codex':
                            identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                            self.codex_paths[agent['id']] = (binding, now, path, identity)
                    stamp = (binding, str(path), before.st_dev, before.st_ino,
                             before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    cached = self.cache.get(agent['id'])
                    if cached and cached[0] == stamp:
                        result[agent['id']] = cached[1]
                        timestamps[agent['id']] = cached[2]
                        continue
                    if budget < min(before.st_size, 2 * 1024 * 1024):
                        continue
                    budget -= min(before.st_size, 2 * 1024 * 1024)
                    data = (codex_adapter.recent(path, display_text, agent['conversation'])
                            if agent.get('cli') == 'codex' else recent(path))
                    after = path.stat()
                    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                        self.codex_paths.pop(agent['id'], None)
                        self.cache.pop(agent['id'], None)
                        continue
                    fingerprint = response_fingerprint(data)
                    timestamp = response_timestamp(data)
                    self.cache[agent['id']] = (stamp, fingerprint, timestamp)
                    result[agent['id']] = fingerprint
                    timestamps[agent['id']] = timestamp
                except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                    self.codex_paths.pop(agent['id'], None)
                    self.cache.pop(agent['id'], None)
                    continue  # Unknown evidence never clears/rearms read state.
            live = {agent['id'] for agent in agents}
            self.cache = {key: value for key, value in self.cache.items() if key in live}
            self.codex_paths = {key: value for key, value in self.codex_paths.items() if key in live}
        return (result, timestamps) if include_times else result


def transcript(agent):
    if agent.get('cli') == 'codex':
        if not agent.get('conversation'):
            raise ValueError('Authoritative Codex conversation binding required')
        current = codex_adapter.verified(run, agent)
        path = codex_adapter.transcript(agent.get('conversation'), agent.get('codex_home'))
        info = path.stat()
        if current.get('_codex_rollout_identity') != (info.st_dev, info.st_ino):
            raise ValueError('Codex open rollout and saved conversation differ')
        return path
    paths = list((Path.home() / '.claude/projects').glob('*/' + agent['session'] + '.jsonl'))
    if len(paths) != 1:
        raise ValueError('Transcript unavailable or ambiguous')
    return paths[0]


# Search never uses recent()'s retention tail or persists transcript copies.
# Limits cover both search and temporary exchange reads. A partially scanned
# file yields no hits: its final active branch has not been established.
SEARCH_MAX_SESSIONS = 64
SEARCH_MAX_BYTES = 64 * 1024 * 1024
SEARCH_FILE_BYTES = 32 * 1024 * 1024
SEARCH_MAX_RECORDS = 200000
SEARCH_FILE_RECORDS = 100000
SEARCH_RECORD_BYTES = 1024 * 1024
SEARCH_SECONDS = 2.0  # Cooperative deadline, checked between bounded file reads.
SEARCH_TOKEN_SECONDS = 600
SEARCH_EXCHANGE_BYTES = 256 * 1024
SEARCH_EXCHANGE_MESSAGES = 100


class SearchError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


class ConversationSearch:
    """Read only authorized current sessions; tokens survive neither restart nor expiry."""
    def __init__(self, secret):
        self.secret = secret
        self.slot = threading.BoundedSemaphore(1)

    @staticmethod
    def parameters(raw, exchange=False):
        try:
            if len(raw) > 8192 or re.search(r'%(?![0-9a-fA-F]{2})', raw):
                raise ValueError()
            query = parse_qs(raw, keep_blank_values=True, strict_parsing=True,
                             errors='strict', max_num_fields=3)
            required, optional = ({'token'}, set()) if exchange else ({'q'}, {'offset', 'limit'})
            if not required <= set(query) or set(query) - required - optional or any(len(v) != 1 for v in query.values()):
                raise ValueError()
            if exchange:
                return query['token'][0]
            text = query['q'][0].strip()
            if not 1 <= len(text.encode('utf-8')) <= 256 or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text):
                raise ValueError()
            numbers = []
            for key, default, low, high in (('offset', '0', 0, 10000), ('limit', '20', 1, 50)):
                value = query.get(key, [default])[0]
                if not re.fullmatch(r'[0-9]{1,5}', value) or not low <= int(value) <= high:
                    raise ValueError()
                numbers.append(int(value))
            return text, *numbers
        except (ValueError, UnicodeError):
            raise SearchError(400, 'Invalid search parameters; use q (1-256 UTF-8 bytes), offset (0-10000), limit (1-50), or one exchange token') from None

    @staticmethod
    def visible(row):
        if row.get('type') not in ('user', 'assistant') or row.get('isMeta') or row.get('isCompactSummary'):
            return None
        message = row.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = '\n'.join(b['text'] for b in content if isinstance(b, dict)
                             and b.get('type') == 'text' and isinstance(b.get('text'), str))
        else:
            return None
        text = display_text(text)
        if (not text.strip() or parse_command_envelope(text)
                or re.match(r'<(?:task-notification|system-reminder|command-name|command-message|command-args|local-command-stdout|local-command-caveat)>', text.lstrip())):
            return None
        return text

    @staticmethod
    def budget():
        return {'deadline': time.monotonic() + SEARCH_SECONDS, 'bytes': 0, 'records': 0}

    @staticmethod
    def check(budget):
        if time.monotonic() >= budget['deadline']:
            raise SearchError(409, 'Search time limit reached')

    def read_chain(self, agent, budget):
        """Scan from byte zero, then follow the final non-sidechain parent chain."""
        self.check(budget)
        try:
            path = transcript(agent)  # Exact current SID only; no client path.
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise SearchError(409, 'Transcript is not a regular file')
                if info.st_size > SEARCH_FILE_BYTES or budget['bytes'] + info.st_size > SEARCH_MAX_BYTES:
                    raise SearchError(409, 'Search byte limit reached')
                nodes, identities, last, problem = {}, {}, None, None
                remaining, records = info.st_size, 0
                while remaining:
                    self.check(budget)
                    if records >= SEARCH_FILE_RECORDS or budget['records'] >= SEARCH_MAX_RECORDS:
                        raise SearchError(409, 'Search record limit reached')
                    line = stream.readline(min(remaining, SEARCH_RECORD_BYTES + 1))
                    budget['bytes'] += len(line)
                    budget['records'] += 1
                    records += 1
                    remaining -= len(line)
                    if not line or len(line) > SEARCH_RECORD_BYTES:
                        raise SearchError(409, 'Search record size limit reached')
                    if not line.endswith(b'\n'):
                        if remaining:
                            raise SearchError(409, 'Transcript changed during search')
                        break  # In-progress final JSONL record, as in recent().
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        problem = 'Transcript contains an unreadable record'
                        continue
                    if not isinstance(row, dict):
                        problem = 'Transcript contains an unreadable record'
                        continue
                    if agent.get('cli') == 'codex':
                        codex_adapter.history_guard(row)
                        payload = row.get('payload')
                        if (isinstance(payload, dict) and ((row.get('type') == 'session_meta' and payload.get('id') != agent.get('conversation'))
                                or (payload.get('thread_id') is not None and payload['thread_id'] != agent.get('conversation')))):
                            raise SearchError(409, 'Codex conversation changed during search')
                        node = codex_adapter.message(row)
                        if node is not None:
                            uid = node['id']
                            if uid in nodes:
                                raise SearchError(409, 'Codex message identity is ambiguous')
                            nodes[uid] = {**node, 'text': display_text(node['text']), 'parent': last,
                                          'digest': hashlib.sha256(line).hexdigest()}
                            last = uid
                        continue
                    if not row.get('uuid'):
                        if (row.get('type') == 'api-request-blob'
                                and 'uuid' not in row and 'parentUuid' not in row):
                            continue  # Request-log metadata, never a chain node.
                        if ('uuid' in row or 'parentUuid' in row or 'message' in row
                                or row.get('type') in ('user', 'assistant', 'system')):
                            problem = 'Transcript record identity is ambiguous'
                        continue  # Non-message metadata need not have a UUID.
                    uid, parent = row['uuid'], row.get('parentUuid')
                    if not isinstance(uid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', uid):
                        problem = 'Transcript record identity is ambiguous'
                        continue
                    # Compare every field, including raw message text and flags,
                    # not just visible text. Keep the first raw-line digest for
                    # token revalidation even if a replay has different spacing.
                    try:
                        identity = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                    except (ValueError, RecursionError):
                        problem = 'Transcript contains an unreadable record'
                        continue
                    if uid in identities:
                        if identities[uid] != identity:
                            problem = 'Transcript record identity is ambiguous'
                        continue  # A replay cannot move the leaf to an ancestor.
                    identities[uid] = identity
                    if parent is not None and not isinstance(parent, str):
                        problem = 'Transcript record identity is ambiguous'
                        continue
                    if row.get('isSidechain'):
                        continue  # Never select a sidechain leaf or traverse it.
                    if (row.get('type') == 'system' and row.get('subtype') == 'compact_boundary'
                            and 'parentUuid' in row and parent is None):
                        # Only an explicit new root proves all prior ambiguity
                        # irrelevant. Do not allow later links into its history.
                        nodes, last, problem = {}, None, None
                    stamp = row.get('timestamp')
                    if (not isinstance(stamp, str) or not re.fullmatch(
                            r'\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:[Zz]|[+-]\d{2}:\d{2})?', stamp)):
                        stamp = None
                    nodes[uid] = {'id': uid, 'parent': parent, 'role': row.get('type'),
                                  'text': self.visible(row), 'timestamp': stamp,
                                  'digest': hashlib.sha256(line).hexdigest()}
                    last = uid
                after = os.fstat(stream.fileno())
                current = path.stat(follow_symlinks=False)
                if ((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                        or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
                    raise SearchError(409, 'Transcript changed during search')
            if agent.get('cli') == 'codex':
                codex_adapter.verified(run, agent)
            if problem:
                raise SearchError(409, problem)
            chain, seen = [], set()
            while last is not None:
                self.check(budget)
                if last in seen:
                    raise SearchError(409, 'Transcript parent chain is ambiguous')
                if last not in nodes:
                    # A compaction can omit ancestors. Never invent their text.
                    raise SearchError(409, 'Transcript parent chain is incomplete')
                seen.add(last)
                node = nodes[last]
                chain.append(node)
                last = node['parent']
            return list(reversed(chain)), (info.st_dev, info.st_ino)
        except SearchError:
            raise
        except (OSError, ValueError, UnicodeError):
            raise SearchError(404, 'Current transcript unavailable or ambiguous') from None

    def session_binding(self, agent):
        return hmac.new(self.secret, ('search-session:' + agent['session']).encode(), hashlib.sha256).hexdigest()

    def sign(self, agent, node, identity, position):
        payload = {'v': 2, 'thread': agent['id'], 'binding': self.session_binding(agent), 'message': node['id'],
                   'digest': node['digest'], 'file': identity, 'at': position, 'issued': int(time.time())}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode()).rstrip(b'=').decode()
        return encoded + '.' + hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()

    def verify(self, token):
        try:
            if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,2048}\.[a-f0-9]{64}', token):
                raise ValueError()
            encoded, signature = token.split('.')
            if not hmac.compare_digest(signature, hmac.new(self.secret, encoded.encode(), hashlib.sha256).hexdigest()):
                raise ValueError()
            payload = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
            now = time.time()
            if payload['v'] != 2 or not 0 <= now - payload['issued'] < SEARCH_TOKEN_SECONDS:
                raise ValueError()
            return payload
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise SearchError(410, 'Invalid or expired search match token; search again') from None

    @staticmethod
    def excerpt(text, position, size=320):
        start = max(0, position - size // 3)
        start = min(start, max(0, len(text) - size))
        return text[start:start + size]

    def search(self, agents, query, offset=0, limit=20):
        budget, results, hits, scanned, reasons = self.budget(), [], 0, 0, set()
        ordered = sorted(agents, key=lambda a: (a['id'], a['session']))
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        for agent in ordered[:SEARCH_MAX_SESSIONS]:
            try:
                chain, identity = self.read_chain(agent, budget)
                pending = []
                for node in chain:
                    self.check(budget)
                    match = pattern.search(node['text']) if node['text'] is not None else None
                    if match:
                        if offset <= hits + len(pending) < offset + limit:
                            pending.append({**{k: node[k] for k in ('role', 'timestamp')},
                                            'thread': agent['id'],
                                            'message_id': node['id'], 'excerpt': self.excerpt(node['text'], match.start()),
                                            'match_token': self.sign(agent, node, identity, match.start())})
                        else:
                            pending.append(None)
                hits += len(pending)
                results.extend(item for item in pending if item is not None)
                scanned += 1
            except SearchError as exc:
                reasons.add(exc.detail)
            if time.monotonic() >= budget['deadline']:
                reasons.add('Search time limit reached')
                break
        if len(ordered) > SEARCH_MAX_SESSIONS:
            reasons.add('Search session limit reached')
        skipped = len(ordered) - scanned
        detail = ('Searched current authorized live sessions only; ordinary user and assistant text on each active parent chain. '
                  'Offset pages rescan live transcripts, not a snapshot; results can shift. ')
        detail += ('Coverage incomplete: ' + '; '.join(sorted(reasons)) + '.' if skipped else 'All current sessions scanned within limits.')
        return {'results': results, 'next_offset': offset + limit if hits > offset + limit and offset + limit <= 10000 else None,
                'coverage': {'complete': not skipped, 'scanned_sessions': scanned, 'total_sessions': len(ordered),
                             'skipped_sessions': skipped, 'detail': detail}}

    def exchange(self, agents, token):
        payload = self.verify(token)
        agent = next((a for a in agents if a['id'] == payload['thread']
                      and self.session_binding(a) == payload['binding']), None)
        if agent is None:
            raise SearchError(404, 'Session ended, changed, or not allowed')
        chain, identity = self.read_chain(agent, self.budget())
        if list(identity) != payload['file']:
            raise SearchError(409, 'Transcript file changed; search again')
        found = next((i for i, node in enumerate(chain) if node['id'] == payload['message'] and node['text'] is not None), None)
        if found is None:
            raise SearchError(404, 'Match is no longer on the active conversation chain')
        if chain[found]['digest'] != payload['digest']:
            raise SearchError(409, 'Matched message changed; search again')
        first = found
        while first > 0 and not (chain[first]['role'] == 'user' and chain[first]['text'] is not None):
            first -= 1
        last = found + 1
        while last < len(chain) and not (chain[last]['role'] == 'user' and chain[last]['text'] is not None):
            last += 1
        nodes = [node for node in chain[first:last] if node['text'] is not None]
        bounded = len(nodes) > SEARCH_EXCHANGE_MESSAGES
        if bounded:
            selected = nodes[:SEARCH_EXCHANGE_MESSAGES]
            if not any(node['id'] == payload['message'] for node in selected):
                selected[-1] = chain[found]
            nodes = selected
        result = {'thread': agent['id'], 'match_id': payload['message'],
                  'messages': [{k: node[k] for k in ('id', 'role', 'timestamp')} | {'text': ''} for node in nodes],
                  'bounded': bounded}
        remaining = SEARCH_EXCHANGE_BYTES - len(json.dumps(result).encode())
        for i, (node, message) in enumerate(zip(nodes, result['messages'])):
            allowance = max(0, remaining // (len(nodes) - i))
            text = node['text']
            if len(json.dumps(text).encode()) - 2 > allowance:
                # Keep the actual matched location, even in a very large answer.
                position = payload['at'] if node['id'] == payload['message'] else 0
                low, high = 0, min(len(text), allowance)
                while low < high:
                    middle = (low + high + 1) // 2
                    if len(json.dumps(self.excerpt(text, position, middle)).encode()) - 2 <= allowance:
                        low = middle
                    else:
                        high = middle - 1
                text = self.excerpt(text, position, low)
                result['bounded'] = True
            message['text'] = text
            remaining -= len(json.dumps(text).encode()) - 2
        return result


PR_ACTIONS = frozenset(('review', 'rereview', 'approve', 'post', 'show-comments', 'address-comments', 'commit-push', 'request-rereview', 'resolve-comments', 'resolve-conflicts', 'merge'))


def validate_pr_action(value):
    if (not isinstance(value, dict) or set(value) != {'generation', 'version', 'snapshot_id', 'number', 'action'}
            or type(value['number']) is not int or not 1 <= value['number'] <= 9999999999
            or not isinstance(value['action'], str) or value['action'] not in PR_ACTIONS
            or not isinstance(value['snapshot_id'], str) or not re.fullmatch(r'[a-f0-9]{64}', value['snapshot_id'])):
        raise ValueError('Invalid PR action metadata')
    connectors.change_tracking({key:value[key] for key in ('generation', 'version')})
    return value


def pr_action_matches(snapshot, action):
    section = connectors.action_snapshot(snapshot, action)
    if section is None or action['action'] != 'merge':
        return section is not None
    # The same snapshot can outlive its Merge report. Recheck at submission,
    # not at acknowledgment (a receipt only records that text was forwarded).
    row = next(item for item in section['items'] if item['number'] == action['number'])
    try:
        report = connectors.readiness_reports(row, datetime.now(timezone.utc)).get('merge_readiness')
    except ValueError:
        return False
    status = row.get('merge_status')
    return bool(report and report['state'] == 'ELIGIBLE' and report['executor']['state'] == 'SUPPORTED'
                and connectors.pr_url(row.get('url')) == (section['repository'], action['number'])
                and (status is None or (status['state'] != 'CONFLICTING'
                     and all(status[key] == report[key] for key in ('head_sha', 'base_sha', 'base_ref')))))


class SubmissionJournal:
    """At-most-once dispatch; observed is transcript evidence, not completion."""
    def __init__(self, directory):
        root = Path(directory)
        if not root.is_absolute() or root.is_symlink() or root.resolve().is_relative_to(Path.home().resolve()):
            raise ValueError('State directory must be absolute, outside HOME, and not a symlink')
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('State directory must be owned by this user with mode 0700')
        self.allowed_skills = load_allowed_skills(root)
        self.path = root / 'submissions.sqlite3'
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        info = os.fstat(fd)
        os.close(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError('Journal must be a private owner-only regular file')
        self.lock = threading.RLock()
        self.evidence_secret = secrets.token_bytes(32)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS requests (request_id TEXT PRIMARY KEY, thread TEXT, digest TEXT, state TEXT, detail TEXT, payload TEXT, source TEXT, dev INTEGER, inode INTEGER, offset INTEGER, observed_uuid TEXT)')
            columns = {r[1] for r in db.execute('PRAGMA table_info(requests)')}
            if 'session_key' not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN session_key TEXT NOT NULL DEFAULT ''")
            if 'created_at' not in columns:
                db.execute('ALTER TABLE requests ADD COLUMN created_at REAL NOT NULL DEFAULT 0')
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS pending_session ON requests(thread) WHERE state IN ('submitted','unknown')")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS pending_claude ON requests(session_key) WHERE state IN ('submitted','unknown') AND session_key != ''")

            # Older builds overstated same-process SID changes as proof of clear.
            db.execute("UPDATE requests SET state='context-changed',detail='Conversation changed after clear request; reset completion is not independently verified. Harken history retained.' WHERE state='context-cleared'")
            db.execute('CREATE TABLE IF NOT EXISTS interrupts (request_id TEXT PRIMARY KEY, thread TEXT NOT NULL, session_key TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL, created_at REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS clear_bindings (thread TEXT PRIMARY KEY, server TEXT, pane TEXT, terminal TEXT, session TEXT, generation TEXT, deadline REAL NOT NULL DEFAULT 0)')
            db.execute('CREATE TABLE IF NOT EXISTS queues (thread TEXT PRIMARY KEY, session_key TEXT NOT NULL, paused INTEGER NOT NULL, reason TEXT NOT NULL, heartbeat REAL NOT NULL)')
            columns = {r[1] for r in db.execute('PRAGMA table_info(queues)')}
            if 'last_request' not in columns:
                db.execute('ALTER TABLE queues ADD COLUMN last_request TEXT')
                db.execute('ALTER TABLE queues ADD COLUMN busy_seen INTEGER NOT NULL DEFAULT 0')
            if 'continue_when_disconnected' not in columns:
                db.execute('ALTER TABLE queues ADD COLUMN continue_when_disconnected INTEGER NOT NULL DEFAULT 1')
            db.execute('CREATE TABLE IF NOT EXISTS reconciliation_audit (id INTEGER PRIMARY KEY, request_id TEXT, thread TEXT, old_state TEXT, evidence_token TEXT, candidate_uuid TEXT, decision TEXT, reason TEXT, timestamp REAL, prompt_hash TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS queue_items (id TEXT PRIMARY KEY, thread TEXT NOT NULL, text TEXT NOT NULL, state TEXT NOT NULL)')
            if 'attachment_ids' not in {r[1] for r in db.execute('PRAGMA table_info(queue_items)')}:
                db.execute("ALTER TABLE queue_items ADD COLUMN attachment_ids TEXT NOT NULL DEFAULT '[]'")
            # Retain legacy queue contents for manual recovery only. No code in
            # this version can resume, dispatch, or automatically replay them.
            db.execute("UPDATE queues SET paused=1, reason='Legacy Harken queue retired; items retained, never dispatched', heartbeat=0")
            if 'forwarded_at' not in {r[1] for r in db.execute('PRAGMA table_info(requests)')}:
                db.execute('ALTER TABLE requests ADD COLUMN forwarded_at REAL NOT NULL DEFAULT 0')
            if 'command_ack' not in {r[1] for r in db.execute('PRAGMA table_info(requests)')}:
                db.execute("ALTER TABLE requests ADD COLUMN command_ack TEXT NOT NULL DEFAULT ''")
            columns = {r[1] for r in db.execute('PRAGMA table_info(requests)')}
            if 'provider' not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN provider TEXT NOT NULL DEFAULT 'claude'")
            if 'conversation_key' not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN conversation_key TEXT NOT NULL DEFAULT ''")
            if 'provider_home' not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN provider_home TEXT NOT NULL DEFAULT ''")
            db.execute('CREATE INDEX IF NOT EXISTS receipt_observed_uuid ON requests(observed_uuid)')
            db.execute('CREATE INDEX IF NOT EXISTS review_receipt_binding ON requests(thread,session_key,provider,state)')
            # Keep ordinary traffic out of the bounded review scan, including
            # existing journals. No payload text is stored in the index.
            db.execute('''CREATE INDEX IF NOT EXISTS review_action_binding
                          ON requests(thread,session_key,provider,state)
                          WHERE instr(payload, '"pr_action"') > 0''')

        self.attachments = attachments.Store(self)

    @staticmethod
    def process_generation(agent):
        """A terminal survives process replacement; require the same CLI process."""
        if agent.get('cli') == 'codex':
            key, current = codex_adapter.binding(run, agent['server'], agent['pane'], agent['terminal'])
            if not current.get('_codex_conversation'):
                raise ValueError('Verified Codex conversation required for clear continuation')
            return ':'.join(key.split(':')[:3])
        info = run('--session', agent['server'], 'pane', 'process-info', '--pane', agent['pane'])['process_info']
        processes = [p for p in info.get('foreground_processes', []) if p.get('name') == 'claude']
        if info.get('pane_id') != agent['pane'] or len(processes) != 1:
            raise ValueError('Unique Claude process required')
        pid = processes[0]['pid']
        if type(pid) is not int or pid <= 0:
            raise ValueError('Invalid Claude process')
        # Linux starttime prevents PID reuse from inheriting an old binding.
        start = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()[19]
        return str(pid) + ':' + start

    def bind_discovered(self, agents):
        """Follow only an acknowledged Harken /clear, never an arbitrary new SID."""
        agents = [dict(a) for a in agents]
        with self.lock, self.connect() as db:
            for row in db.execute('SELECT * FROM clear_bindings').fetchall():
                matches = [a for a in agents if (a['server'], a['pane'], a['terminal']) == (row['server'], row['pane'], row['terminal'])]
                if len(matches) != 1:
                    continue
                agent = matches[0]
                if agent['session'] != row['session']:
                    if row['deadline'] < time.time() or agent['status'] not in ('idle', 'done', 'working', 'running') or sum(a['session'] == agent['session'] for a in agents) != 1:
                        continue
                    try:
                        generation = self.process_generation(agent)
                    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                        continue
                    if generation != row['generation']:
                        continue
                    if agent.get('cli') == 'codex' and (not row['session'].startswith('codex:') or not agent.get('conversation')):
                        continue
                    db.execute('UPDATE clear_bindings SET session=?,deadline=0 WHERE thread=?', (agent['session'], row['thread']))
                    db.execute("UPDATE requests SET state='context-changed', detail='Conversation changed after clear request; reset completion is not independently verified. Harken history retained.' WHERE thread=? AND session_key=? AND state='context-clear-requested'", (row['thread'], row['session']))
                agent['id'] = row['thread']
        return agents

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        # Expire uncertainty, never replay it or label it as confirmed delivery.
        # Preserve request IDs/digests so duplicate submissions stay non-replayable.
        if 'created_at' in {r[1] for r in db.execute('PRAGMA table_info(requests)')}:
            db.execute("UPDATE requests SET state='discarded', detail='Unconfirmed receipt notification expired; not resent and delivery unproven' WHERE state IN ('accepted','submitted','unknown') AND created_at < ?", (time.time() - 30,))
            db.commit()
        return db

    @staticmethod
    def public(row):
        if not row:
            return None
        result = {k: row[k] for k in ('request_id', 'thread', 'state', 'detail', 'observed_uuid')}
        text = json.loads(row['payload']).get('text', '')
        if row['state'] in ('context-clear-requested', 'context-changed'):
            result['command'] = '/clear'
            result['created_at'] = row['created_at']
        if text.startswith('/model '):
            result.update(requested_model=text[7:], requested_model_at=row['created_at'],
                          model_change_state='confirmed' if row['state'] == 'observed' and row['detail'] == 'Matching Codex model settings observed' else 'unverified')
        name = rename_argument(text)
        if name is not None and row['state'] == 'observed' and row['command_ack'] == 'Session renamed to: ' + name:
            result['command_ack'] = row['command_ack']
        return result

    def reconcile(self, db, row):
        if row and row['state'] == 'accepted':
            # Polls usually request only the newest send. Assign earlier receipts
            # first, even when their baselines differ, so repeated text cannot
            # consume an older request's record.
            earlier = db.execute("SELECT * FROM requests WHERE session_key=? AND observed_uuid IS NULL AND state IN ('accepted','discarded') AND rowid<(SELECT rowid FROM requests WHERE request_id=?) ORDER BY rowid", (row['session_key'], row['request_id'])).fetchall()
            wanted = {json.loads(candidate['payload'])['text'].strip() for candidate in earlier if candidate['state'] == 'accepted'}
            wanted.add(json.loads(row['payload'])['text'].strip())
            for candidate in earlier:
                reserve = (candidate['state'] == 'discarded' and candidate['forwarded_at'] > 0
                           and json.loads(candidate['payload'])['text'].strip() in wanted)
                if candidate['state'] == 'accepted' or reserve:
                    self.reconcile_one(db, candidate, reserve_expired=reserve)
        return self.reconcile_one(db, row)

    def reconcile_one(self, db, row, *, reserve_expired=False):
        rename = rename_argument(json.loads(row['payload'])['text']) if row else None
        awaiting_rename_ack = row and row['state'] == 'observed' and rename is not None and not row['command_ack']
        if not row or (row['state'] not in ('accepted', 'submitted', 'unknown') and not reserve_expired and not awaiting_rename_ack):
            return row
        if row['provider'] == 'codex' and rename is not None:
            try:
                receipt = codex_adapter.rename_receipt(row['provider_home'], row['conversation_key'], json.loads(row['payload'])['text'])
                from datetime import datetime
                stamp = datetime.fromisoformat(receipt['updated_at'].replace('Z', '+00:00')).timestamp() if receipt else 0
                if stamp >= row['created_at']:
                    marker = 'codex-rename-' + hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()
                    db.execute("UPDATE requests SET state='observed',detail='Matching Codex rename metadata observed',observed_uuid=?,command_ack=? WHERE request_id=?", (marker, 'Session renamed to: ' + rename, row['request_id']))
                    return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
            except (OSError, ValueError, KeyError, TypeError):
                pass
            return row  # A model/user message cannot confirm a rename command.
        acknowledged = row['state'] == 'accepted' or reserve_expired
        reservations = []
        if acknowledged:
            # Expired acknowledged forwards still own their delayed records.
            # Without an older baseline, reserve one matching record after this
            # baseline rather than making every later identical send unprovable.
            unresolved = db.execute("SELECT * FROM requests WHERE session_key=? AND observed_uuid IS NULL AND state!='rejected' AND rowid<(SELECT rowid FROM requests WHERE request_id=?) ORDER BY rowid", (row['session_key'], row['request_id'])).fetchall()
            text = json.loads(row['payload'])['text'].strip()
            for candidate in unresolved:
                if json.loads(candidate['payload'])['text'].strip() != text:
                    continue
                if candidate['state'] != 'discarded':
                    return row  # Active uncertainty retains its first-turn rules.
                # Expired timeouts may still arrive. Reserve one exact UUID for
                # each, without reviving its state or claiming transport success.
                reservations.append(candidate)
        if not row['source']:
            return row  # First-turn transcript did not exist; timeout clears uncertainty.
        try:
            with open(row['source'], 'rb') as stream:
                info = os.fstat(stream.fileno())
                if (info.st_dev, info.st_ino) != (row['dev'], row['inode']) or info.st_size < row['offset']:
                    return row
                stream.seek(row['offset'])
                # Bounded scan fails closed if evidence is outside this window.
                for line in stream.read(4 * 1024 * 1024).splitlines(keepends=True):
                    if not line.endswith(b'\n'):
                        continue
                    try:
                        item = json.loads(line)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if row['provider'] == 'codex':
                        if not isinstance(item, dict):
                            continue
                        payload = item.get('payload')
                        if (isinstance(payload, dict) and payload.get('thread_id') is not None
                                and payload['thread_id'] != row['conversation_key']):
                            return row
                        expected = json.loads(row['payload'])['text']
                        if expected.startswith('/model '):
                            settings = payload.get('thread_settings') if isinstance(payload, dict) else None
                            if (item.get('type') == 'event_msg' and isinstance(payload, dict) and payload.get('type') == 'thread_settings_applied'
                                    and payload.get('thread_id') == row['conversation_key'] and isinstance(settings, dict)
                                    and settings.get('model') == expected[7:]):
                                marker = 'codex-model-' + hashlib.sha256(line).hexdigest()
                                if db.execute('SELECT 1 FROM requests WHERE session_key=? AND observed_uuid=? AND request_id!=?', (row['session_key'], marker, row['request_id'])).fetchone():
                                    continue
                                db.execute("UPDATE requests SET state='observed',detail='Matching Codex model settings observed',observed_uuid=? WHERE request_id=?", (marker, row['request_id']))
                                return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
                            if codex_adapter.message(item) is not None:
                                return row
                            continue
                        if expected == '/compact':
                            if item.get('type') == 'event_msg' and isinstance(payload, dict) and payload.get('type') == 'context_compacted':
                                marker = 'codex-compact-' + hashlib.sha256(line).hexdigest()
                                if db.execute('SELECT 1 FROM requests WHERE session_key=? AND observed_uuid=? AND request_id!=?', (row['session_key'], marker, row['request_id'])).fetchone():
                                    continue
                                db.execute("UPDATE requests SET state='observed',detail='Codex context compaction event observed',observed_uuid=? WHERE request_id=?", (marker, row['request_id']))
                                return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
                            if codex_adapter.message(item) is not None:
                                return row  # Do not attribute a later turn's auto-compaction.
                            continue
                        message = codex_adapter.message(item)
                        if not message or message['role'] != 'user':
                            continue
                        item = {'type': 'user', 'uuid': message['id'], 'message': {'content': message['text']}}
                    if not isinstance(item, dict) or item.get('type') != 'user' or item.get('isSidechain') or item.get('isCompactSummary'):
                        continue
                    if item.get('sessionId', row['session_key']) != row['session_key']:
                        return row
                    if item.get('uuid') and db.execute('SELECT 1 FROM requests WHERE session_key=? AND observed_uuid=? AND request_id!=?', (row['session_key'], item['uuid'], row['request_id'])).fetchone():
                        if acknowledged:
                            continue
                        return row
                    content = (item.get('message') or {}).get('content')
                    if item.get('isMeta'):
                        name = rename_argument(json.loads(row['payload'])['text'])
                        expected_notice = '<system-reminder>\nThe user named this session ' + json.dumps(name, ensure_ascii=False) + ". This may indicate the session's focus or intent.\n</system-reminder>" if name else None
                        if expected_notice and content == expected_notice and item.get('uuid'):
                            db.execute("UPDATE requests SET state='observed', detail='Matching session rename notification observed', observed_uuid=COALESCE(observed_uuid,?), command_ack=? WHERE request_id=?", (item['uuid'], 'Session renamed to: ' + name, row['request_id']))
                            return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
                        continue
                    if awaiting_rename_ack:
                        output = content
                        if isinstance(output, list) and output and all(isinstance(block, dict) and block.get('type') == 'text' for block in output):
                            output = '\n'.join(block.get('text', '') for block in output)
                        if (isinstance(output, str) and display_text(output).strip() == '<local-command-stdout>Session renamed to: ' + rename + '</local-command-stdout>'
                                and item.get('parentUuid') == row['observed_uuid']):
                            db.execute("UPDATE requests SET command_ack=?, detail='Matching CLI rename confirmation observed' WHERE request_id=?", ('Session renamed to: ' + rename, row['request_id']))
                            return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
                        # A command envelope proves receipt only. Continue past
                        # that exact row to await the CLI's metadata confirmation,
                        # but never cross another ordinary user turn.
                        if item.get('uuid') == row['observed_uuid']:
                            continue
                        return row
                    if isinstance(content, list) and content and all(isinstance(b, dict) and b.get('type') == 'text' for b in content):
                        content = '\n'.join(b.get('text', '') for b in content)
                    if not isinstance(content, str):
                        continue
                    # Claude may encode a pasted prompt in one complete transport wrapper.
                    # Unwrap only an exact, whole-record matching-ID envelope, never substrings.
                    pasted = re.fullmatch(r'\s*<pasted_content id="([A-Za-z0-9_-]{1,64})">\n([\s\S]*)\n</pasted_content id="\1">\s*', content)
                    if pasted:
                        content = pasted.group(2)
                    # Acknowledged forwards may trail other native buffered
                    # input. Unknown dispatches and commands keep first-turn-only
                    # matching; they must not gain stronger receipt evidence.
                    if acknowledged and content.lstrip().startswith(('<local-command-', '<system-reminder>', '<task-notification>')):
                        continue
                    payload = json.loads(row['payload'])
                    matches = command_envelope(content, payload['text'], allowed_skills=self.allowed_skills)
                    if payload['text'] not in ENVELOPE_ONLY_COMMANDS:
                        matches = matches or content.strip() == payload['text'].strip()
                    if matches and item.get('uuid'):
                        if reservations:
                            owner = reservations.pop(0)
                            db.execute("UPDATE requests SET observed_uuid=? WHERE request_id=? AND observed_uuid IS NULL", (item['uuid'], owner['request_id']))
                            continue  # Reserve for expired input, never revive it.
                        if reserve_expired:
                            db.execute('UPDATE requests SET observed_uuid=? WHERE request_id=?', (item['uuid'], row['request_id']))
                        else:
                            db.execute("UPDATE requests SET state='observed', detail='Exact user text observed; not proof of completion', observed_uuid=? WHERE request_id=?", (item['uuid'], row['request_id']))
                        return db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone()
                    if not acknowledged:
                        return row
        except OSError:
            pass
        return row

    def reconciliation_evidence(self, thread, agents, db=None):
        """Read only the pinned transcript and FIRST ordinary user turn. Never match loosely."""
        if not isinstance(thread, str) or not re.fullmatch('[a-f0-9]{64}', thread):
            raise ValueError('Invalid thread')
        if db is None:
            with self.lock, self.connect() as connection:
                return self.reconciliation_evidence(thread, agents, connection)
        agent = next((a for a in agents if a['id'] == thread), None)
        if not agent or sum(a['session'] == agent['session'] for a in agents) != 1:
            raise ValueError('Unique allowed session required')
        row = db.execute("SELECT * FROM requests WHERE thread=? AND state IN ('submitted','unknown') ORDER BY rowid DESC LIMIT 1", (thread,)).fetchone()
        if not row or row['session_key'] != agent['session'] or str(transcript(agent)) != row['source']:
            raise ValueError('Pending pinned session unavailable')
        candidates = []
        with open(row['source'], 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != (row['dev'], row['inode']) or info.st_size < row['offset']:
                raise ValueError('Transcript replaced or truncated')
            stream.seek(row['offset'])
            data = stream.read(4 * 1024 * 1024)
            for line in data.splitlines(keepends=True):
                if not line.endswith(b'\n'):
                    break
                try:
                    item = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(item, dict) or item.get('type') != 'user' or item.get('isSidechain') or item.get('isMeta'):
                    continue
                if item.get('sessionId', agent['session']) != agent['session']:
                    raise ValueError('Wrong transcript session')
                content = (item.get('message') or {}).get('content')
                if isinstance(content, list) and content and all(isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str) for b in content):
                    content = '\n'.join(b['text'] for b in content)
                if not isinstance(content, str):
                    continue
                pasted = re.fullmatch(r'\s*<pasted_content id="([A-Za-z0-9_-]{1,64})">\n([\s\S]*)\n</pasted_content id="\1">\s*', content)
                if pasted:
                    content = pasted.group(2)
                candidate_id = item.get('uuid')
                if not isinstance(candidate_id, str) or str(uuid.UUID(candidate_id)) != candidate_id or len(content.encode()) > 65536:
                    raise ValueError('Candidate invalid or too large')
                candidates.append(dict(uuid=candidate_id, text=content, timestamp=item.get('timestamp') if isinstance(item.get('timestamp'), str) else None))
                break  # Interleaving cannot be bypassed by choosing a later turn.
            after = os.fstat(stream.fileno())
            if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError('Transcript changed during review')
        evidence = dict(thread=thread, request_id=row['request_id'], state=row['state'], text=json.loads(row['payload'])['text'], candidates=candidates)
        binding = json.dumps([dict(row), evidence, info.st_size, info.st_mtime_ns, info.st_ctime_ns, agent['status'], hashlib.sha256(data).hexdigest()], sort_keys=True).encode()
        import hmac
        evidence['evidence_token'] = hmac.new(self.evidence_secret, binding, hashlib.sha256).hexdigest()
        return evidence

    def reconcile_submission(self, payload, agents):
        required = {'thread', 'request_id', 'evidence_token', 'decision', 'reason'}
        if not isinstance(payload, dict) or any(not isinstance(v, str) for v in payload.values()) or payload.get('decision') not in ('received', 'close-unresolved'):
            raise ValueError('Invalid reconciliation')
        received = payload['decision'] == 'received'
        if set(payload) != required | ({'candidate_uuid'} if received else set()):
            raise ValueError('Invalid reconciliation fields')
        reason = payload['reason']
        if not isinstance(reason, str) or not reason.strip() or len(reason.encode()) > 2000 or any(ord(c) < 32 for c in reason):
            raise ValueError('Explicit bounded reason required')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            agent = next((a for a in agents if a['id'] == payload['thread']), None)
            if not agent or agent['status'] not in ('idle', 'done'):
                raise ValueError('Wait for idle before resolving')
            evidence = self.reconciliation_evidence(payload['thread'], agents, db)
            if payload['request_id'] != evidence['request_id'] or not isinstance(payload['evidence_token'], str) or not secrets.compare_digest(payload['evidence_token'], evidence['evidence_token']):
                raise ValueError('Stale evidence; review again')
            chosen = payload.get('candidate_uuid')
            if received and chosen not in [c['uuid'] for c in evidence['candidates']]:
                raise ValueError('Choose the reviewed first receipt')
            row = db.execute('SELECT * FROM requests WHERE request_id=?', (payload['request_id'],)).fetchone()
            state = 'acknowledged' if received else 'closed-unresolved'
            detail = 'User explicitly acknowledged receipt; not automatic observation or completion' if received else 'User closed unresolved delivery without resending; receipt unproven'
            db.execute('INSERT INTO reconciliation_audit (request_id,thread,old_state,evidence_token,candidate_uuid,decision,reason,timestamp,prompt_hash) VALUES (?,?,?,?,?,?,?,?,?)', (row['request_id'], row['thread'], row['state'], evidence['evidence_token'], chosen, payload['decision'], reason, time.time(), hashlib.sha256(evidence['text'].encode()).hexdigest()))
            db.execute('UPDATE requests SET state=?,detail=?,observed_uuid=? WHERE request_id=?', (state, detail, chosen, row['request_id']))
            return self.public(db.execute('SELECT * FROM requests WHERE request_id=?', (row['request_id'],)).fetchone())

    def proceed_revision(self, agent):
        # A send on another client invalidates cached controls even before a
        # transcript echo. Do not expire receipts on a messages GET.
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            return db.execute('SELECT max(rowid) FROM requests WHERE thread=?', (agent['id'],)).fetchone()[0]
        finally:
            db.close()

    def silent_receipts(self, agent, path, info):
        """Bounded display-only proof. Never read prompt bodies or reconcile here."""
        if not response_status._uuid(agent.get('session')) or path.stem != agent['session']:
            return None, None
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            deadline = time.monotonic() + 0.1
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            # Match the indexed receipt binding and unique owner, not the latest
            # request or a text search. The dispatch digest covers the exact
            # canonical plain-text payload; commands and attachments stay out.
            rows = db.execute('''SELECT observed_uuid, request_id, digest, offset,
                    (SELECT min(created_at) FROM interrupts i WHERE i.session_key=r.session_key
                     AND i.created_at>=r.created_at AND i.state IN ('requested','unknown'))
                FROM requests r WHERE thread=? AND session_key=? AND provider='claude'
                AND state='observed' AND forwarded_at>0 AND source=? AND dev=? AND inode=?
                AND offset BETWEEN ? AND ? AND observed_uuid IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM requests other WHERE other.observed_uuid=r.observed_uuid
                                AND other.request_id!=r.request_id)
                ORDER BY r.rowid DESC LIMIT 128''',
                (agent['id'], agent['session'], str(path), info.st_dev, info.st_ino,
                 max(0, info.st_size - 2 * 1024 * 1024), info.st_size))
            receipts = {uid: (rid, agent['id'], digest, offset, interrupted)
                        for uid, rid, digest, offset, interrupted in rows
                        if response_status._uuid(uid) and response_status._uuid(rid)
                        and type(offset) is int and response_status._digest(digest)}
            # Peer inputs have no submission row. Include the last interrupt
            # in the revision and veto even an uncertain Escape since arrival.
            latest = db.execute('''SELECT max(created_at) FROM interrupts WHERE session_key=?
                                AND state IN ('requested','unknown')''', (agent['session'],)).fetchone()[0]
            return receipts, latest
        except sqlite3.Error:
            return None, None  # Optional evidence unavailable; no notice.
        finally:
            db.close()

    def offer_proceed(self, agent, result):
        messages = result.get('messages')
        if not messages or not result.get('final_response'):
            return
        ending = messages[-1]['text'].rstrip().rsplit('\n', 1)[-1]
        field, action = {RESTART_LINE: ('restart_id', RESTART_TEXT),
                         RAISE_PR_LINE: ('raise_pr_id', RAISE_PR_TEXT)}.get(ending, ('proceed_id', PROCEED_TEXT))
        rid = follow_up_id(agent, result, action)
        if not rid:
            return
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            if not db.execute('SELECT 1 FROM requests WHERE request_id=?', (rid,)).fetchone():
                result[field] = rid
        finally:
            db.close()

    def review_origins(self, agent, path):
        """Bounded read-only receipt candidates, not authorization or copied history.

        recent() must independently find the unique exact saved user turn in its
        existing byte window. Do not call connect(): even a read there expires
        pending receipts and writes the journal.
        """
        if (agent.get('cli', 'claude') != 'claude' or not isinstance(agent.get('id'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', agent['id'])
                or not isinstance(agent.get('session'), str)):
            return []
        try:
            info = path.stat()
            db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=1)
            db.row_factory = sqlite3.Row
            deadline = time.monotonic() + 0.1
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            try:
                # Only review requests compete for the ambiguity budget. The
                # journal serializes literal field names with json.dumps; narrow
                # the indexed scan before decoding, without requiring SQLite JSON1.
                rows = db.execute('''SELECT request_id,thread,session_key,source,dev,inode,offset,
                    observed_uuid,payload FROM requests
                    WHERE thread=? AND session_key=? AND provider='claude' AND state='observed'
                    AND forwarded_at>0 AND source=? AND dev=? AND inode=?
                    AND offset>=0 AND offset<=? AND length(payload)<=65536
                    AND observed_uuid IS NOT NULL AND instr(payload, '"pr_action"') > 0
                    ORDER BY rowid DESC''',
                    (agent['id'], agent['session'], str(path), info.st_dev, info.st_ino, info.st_size))
                unique = []
                candidates = 0
                for row in rows:
                    if time.monotonic() >= deadline:
                        return []
                    try:
                        payload = json.loads(row['payload'])
                        action = validate_pr_action(payload['pr_action'])
                    except (ValueError, TypeError, KeyError, RecursionError):
                        continue
                    if action['action'] not in ('review', 'rereview'):
                        continue
                    candidates += 1
                    if candidates > 128:
                        return []  # Never silently omit an older overlapping request.
                    owners = db.execute('SELECT request_id FROM requests WHERE observed_uuid=? LIMIT 2',
                                        (row['observed_uuid'],)).fetchall()
                    if len(owners) == 1:
                        unique.append((row, payload, action))
            finally:
                db.close()
        except (OSError, ValueError, sqlite3.Error):
            return []
        result, total = [], 0
        for row, payload, action in unique:
            try:
                if (not isinstance(row['request_id'], str) or str(uuid.UUID(row['request_id'])) != row['request_id']
                        or not isinstance(row['observed_uuid'], str)
                        or str(uuid.UUID(row['observed_uuid'])) != row['observed_uuid']
                        or type(row['offset']) is not int):
                    continue
                if (set(payload) != {'request_id', 'thread', 'text', 'pr_action'}
                        or payload['thread'] != agent['id'] or payload['request_id'] != row['request_id']):
                    continue
                text = payload['text']
                if (not isinstance(text, str)
                        or not 0 < len(text.encode('utf-8')) <= 32768
                        or any(ord(c) < 32 and c not in '\n\t' or 127 <= ord(c) < 160 for c in text)):
                    continue
                verb = 'Review' if action['action'] == 'review' else 'Re-review'
                # Generic identity check only. The client still requires the exact
                # fixed Harken prompt; journal text cannot invent that contract.
                target = re.match(re.escape(verb) + r' (https://[A-Za-z0-9.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/([1-9][0-9]{0,9})) using the PR skill and a read-only subagent\.', text)
                if not target or int(target.group(2)) != action['number']:
                    continue
                total += len(text.encode('utf-8'))
                if total > 256 * 1024:
                    return []
                result.append({key: row[key] for key in ('request_id', 'source', 'dev', 'inode', 'offset',
                                                        'session_key', 'observed_uuid')} |
                              {'text': text, 'action': action['action']})
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return result

    def status(self, thread, session_key=''):
        with self.lock, self.connect() as db:
            row = db.execute("SELECT * FROM requests WHERE thread=? OR ((session_key=? OR session_key='') AND state IN ('submitted','unknown')) ORDER BY (state IN ('submitted','unknown')) DESC, rowid DESC LIMIT 1", (thread, session_key)).fetchone()
            return self.public(self.reconcile(db, row))

    def context_clear_status(self, thread):
        """Retain the latest acknowledged clear independently of later prompts."""
        with self.lock, self.connect() as db:
            row = db.execute("SELECT * FROM requests WHERE thread=? AND state IN ('context-clear-requested','context-changed') ORDER BY rowid DESC LIMIT 1", (thread,)).fetchone()
            return self.public(row)

    def select_model(self, payload, agents):
        if not isinstance(payload, dict) or set(payload) != {'request_id', 'thread', 'model'}:
            raise ValueError('Exact model selection required')
        agent = next((a for a in agents if a['id'] == payload['thread']), None)
        model = payload['model']
        if not agent or not isinstance(model, str) or not MODEL_ID.fullmatch(model) or model not in {r['model'] for r in model_catalog(agent)['options']}:
            raise ValueError('Configured model and live identity required')
        return self.send({'request_id': payload['request_id'], 'thread': payload['thread'],
                          'text': '/model ' + model}, agents, _model_selection=True)

    def interrupt(self, payload, agents):
        """Pin a single Escape intent; never replay or claim native queue control."""
        if not isinstance(payload, dict) or set(payload) != {'thread', 'request_id'}:
            raise ValueError('Exact interrupt identifiers required')
        thread, rid = payload['thread'], payload['request_id']
        if (not isinstance(thread, str) or not re.fullmatch('[a-f0-9]{64}', thread)
                or not isinstance(rid, str) or str(uuid.UUID(rid)) != rid):
            raise ValueError('Invalid interrupt identifiers')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT * FROM interrupts WHERE request_id=?', (rid,)).fetchone()
            if prior:
                if prior['thread'] != thread:
                    raise ValueError('Interrupt request ID conflict')
                result = {k: prior[k] for k in ('request_id', 'thread', 'state', 'detail')}
            else:
                candidates = [a for a in agents if a['id'] == thread]
                agent = candidates[0] if len(candidates) == 1 else None
                session = agent['session'] if agent else ''
                detail = 'Session changed, ended, ambiguous, or not working; Escape not sent'
                ready = False
                if agent and (agent.get('cli') != 'codex' or agent.get('capabilities', {}).get('interrupt') is True) and agent['status'] in ('working', 'running') and sum(a['session'] == session for a in agents) == 1:
                    recent = db.execute("SELECT 1 FROM interrupts WHERE session_key=? AND state IN ('requested','unknown') AND created_at>?", (session, time.time() - 5)).fetchone()
                    if recent:
                        detail = 'Recent interrupt already attempted; Escape not repeated'
                    else:
                        try:
                            if agent.get('cli') == 'codex':
                                codex_adapter.verified(run, agent, ('working', 'running'))
                                data = codex_adapter.recent(transcript(agent), display_text, agent['conversation'])
                                ready = bool(data['turn']['id'] and not data['turn']['complete'])
                                codex_adapter.verified(run, agent, ('working', 'running'))
                            else:
                                current = run('--session', agent['server'], 'agent', 'get', agent['pane'])['agent']
                                identity = current.get('agent_session') or {}
                                ready = (current.get('agent') == 'claude' and current.get('pane_id') == agent['pane']
                                         and current.get('terminal_id') == agent['terminal'] and identity.get('kind') == 'id'
                                         and identity.get('value') == session and current.get('agent_status') in ('working', 'running'))
                        except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                            detail = 'Cannot verify current session; Escape not sent'
                result = dict(request_id=rid, thread=thread, state='unknown' if ready else 'rejected',
                              detail='Interrupt delivery unknown; never retry automatically' if ready else detail)
                db.execute('INSERT INTO interrupts VALUES (?,?,?,?,?,?)', (rid, thread, session, result['state'], result['detail'], time.time()))
                db.commit()  # Durable intent precedes the only key dispatch.
                if ready:
                    try:
                        run('--session', agent['server'], 'agent', 'send-keys', agent['pane'], 'esc')
                    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                        pass
                    else:
                        result.update(state='requested', detail='Interrupt requested (one Escape). Pending input remains under CLI control; work already done is not undone.')
                        db.execute('UPDATE interrupts SET state=?,detail=? WHERE request_id=?', (result['state'], result['detail'], rid))
                db.commit()
            db.commit()
            return {'interrupt': result}

    @contextmanager
    def paced_dispatch(self, session_key):
        # Release both locks before pacing. Recheck under BEGIN IMMEDIATE so
        # another client cannot consume the gap while this sender sleeps.
        while True:
            with self.lock, self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                prior = db.execute('SELECT MAX(forwarded_at) FROM requests WHERE session_key=?', (session_key,)).fetchone()[0] or 0
                delay = min(0.5, max(0, prior + 0.5 - time.time()))
                if not delay:
                    yield db
                    return
            time.sleep(delay)

    def send(self, payload, agents, *, _model_selection=False, input_waiting=None):
        if not isinstance(payload, dict):
            raise ValueError('Expected submission object')
        payload = dict(payload)
        ids = payload.get('attachment_ids')
        pr_action = payload.get('pr_action')
        if 'pr_action' in payload:
            validate_pr_action(pr_action)
            if ids is not None:
                raise ValueError('PR actions cannot include attachments')
        original_text = payload.get('text')
        rid = payload.get('request_id')
        follow_up = isinstance(rid, str) and rid[14:15] == '8' and rid[19:20] in ('8', '9', 'a', 'b')
        if original_text == RESTART_TEXT and not follow_up:
            raise ValueError('Restart action requires its current offer ID')
        if follow_up and (original_text not in (PROCEED_TEXT, RESTART_TEXT, RAISE_PR_TEXT) or ids is not None or pr_action is not None):
            raise ValueError('Follow-up requires its fixed prompt without attachments or other actions')
        if ids is not None:
            payload['text'] = self.attachments.prompt(payload.get('thread'), payload.get('text'), ids, agents)
        expected = {'request_id', 'thread', 'text'} | ({'attachment_ids'} if ids is not None else set()) | ({'pr_action'} if pr_action is not None else set())
        if set(payload) != expected:
            raise ValueError('Unexpected submission fields')
        rid, thread, text = (payload[k] for k in ('request_id', 'thread', 'text'))
        if not isinstance(rid, str) or not re.fullmatch(r'[a-f0-9-]{36}', rid):
            raise ValueError('Invalid request ID')
        uuid.UUID(rid)
        if not isinstance(thread, str) or not re.fullmatch(r'[a-f0-9]{64}', thread):
            raise ValueError('Invalid thread')
        if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 32768 or (text.lstrip().startswith('<') or (text.lstrip().startswith('/') and text not in SAFE_COMMANDS and not (_model_selection and text.startswith('/model ') and MODEL_ID.fullmatch(text[7:])) and rename_argument(text) is None and skill_invocation(text, self.allowed_skills) is None)) or any(ord(c) < 32 and c not in '\n\t' or 127 <= ord(c) < 160 for c in text):
            raise ValueError('Use plain text, at most 32 KiB; commands/control input are forbidden')
        if ids is not None:
            payload['original_text'] = original_text
        ordinary = not text.lstrip().startswith('/')
        allowed_states = ('idle', 'done', 'working', 'running') if ordinary and not follow_up else ('idle', 'done')
        encoded = json.dumps(payload, sort_keys=True)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        agent = next((a for a in agents if a['id'] == thread), None)
        with self.paced_dispatch(agent['session'] if agent else '') as db:
            existing = db.execute('SELECT * FROM requests WHERE request_id=?', (rid,)).fetchone()
            if existing:
                if existing['digest'] != digest:
                    raise ValueError('Request ID payload conflict')
                return self.public(self.reconcile(db, existing))
            agent = next((a for a in agents if a['id'] == thread), None)
            session_key = agent['session'] if agent else ''
            pending = None
            candidates = db.execute("SELECT * FROM requests WHERE (thread=? OR session_key=? OR session_key='') AND (state IN ('submitted','unknown') OR (state='accepted' AND ?)) ORDER BY rowid", (thread, session_key, not ordinary or follow_up)).fetchall()
            for candidate in candidates:
                candidate = self.reconcile(db, candidate)
                if candidate['state'] in ('accepted', 'submitted', 'unknown'):
                    pending = candidate
                    break
            detail = 'Session changed, ended, or not allowed'
            source, info = None, None
            dispatch_ready = False
            if pending and pending['state'] in ('accepted', 'submitted', 'unknown'):
                detail = 'Unresolved request blocks this session'
            elif agent and agent.get('cli') == 'codex':
                detail = 'Codex input requires a verified process and a supported input capability'
                clearing = db.execute("SELECT 1 FROM requests WHERE thread=? AND state='context-clear-requested'", (thread,)).fetchone()
                command = agent.get('conversation') and ((text.split(' ', 1)[0] in agent.get('capabilities', {}).get('commands', []) and codex_adapter.command_allowed(text))
                    or (_model_selection and agent.get('capabilities', {}).get('change_model') is True and text.startswith('/model ')))
                busy = ordinary and not follow_up and agent.get('conversation') and agent.get('capabilities', {}).get('send_while_busy') is True
                states = ('idle', 'done', 'working', 'running') if busy else ('idle', 'done')
                if clearing:
                    detail = 'Codex clear is awaiting a verified conversation transition; nothing sent'
                if not clearing and not codex_adapter.input_is_shell_escape(text) and (ordinary or command) and agent.get('codex_send') is True and (ids is None or agent.get('capabilities', {}).get('attachments') is True) and agent['status'] in states and sum(a['session'] == session_key for a in agents) == 1:
                    try:
                        codex_adapter.ready(run, agent, busy=bool(busy))
                        if agent.get('conversation'):
                            source = transcript(agent)
                            with source.open('rb') as baseline:
                                info = os.fstat(baseline.fileno())
                        dispatch_ready = True
                    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                        detail = 'Cannot verify Codex process/conversation readiness; nothing sent'
            elif agent and sum(a['session'] == session_key for a in agents) != 1:
                detail = 'Claude session has multiple live bindings'
            elif agent and agent['status'] in allowed_states:
                # Herdr schedules Enter 300ms after accepting text. The pacing
                # context waits without holding the interrupt/journal locks.
                # Requery exact pane AFTER pacing and before durable intent.
                # Herdr still provides no atomic identity/empty-draft guard.
                current = run('--session', agent['server'], 'agent', 'get', agent['pane'])['agent']
                identity = current.get('agent_session') or {}
                if current.get('agent') == 'claude' and current.get('pane_id') == agent['pane'] and current.get('terminal_id') == agent['terminal'] and identity.get('kind') == 'id' and identity.get('value') == agent['session'] and current.get('agent_status') in allowed_states and (not follow_up or current.get('cwd') == agent.get('project')):
                    try:
                        source = transcript(agent)
                    except ValueError:
                        paths = list((Path.home() / '.claude/projects').glob('*/' + agent['session'] + '.jsonl'))
                        if paths:
                            raise  # Ambiguous transcripts are not a fresh-session case.
                    if source is not None:
                        with source.open('rb') as baseline:
                            info = os.fstat(baseline.fileno())
                    dispatch_ready = True
                else:
                    detail = 'Identity changed or session not ready for this input'
            elif agent:
                detail = 'Agent is not ready; commands require idle/done'
            if follow_up and dispatch_ready:
                # Under the same paced dispatch lock as duplicate detection and
                # the durable intent. Never fall back to an ordinary busy send.
                dispatch_ready = False
                detail = 'Suggested step changed or could not be verified; nothing sent'
                if source and info and not agent.get('read_only') and not agent.get('pending_input'):
                    codex = agent.get('cli') == 'codex'
                    if not codex or agent.get('capabilities', {}).get('structured_messages') is True:
                        result = (codex_adapter.recent(source, display_text, agent['conversation']) if codex
                                  else recent(source, review_origins=self.review_origins(agent, source)))
                        after = source.stat()
                        dispatch_ready = (rid == follow_up_id(agent, result, original_text) and not (input_waiting and input_waiting(thread)) and
                            (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns) ==
                            (after.st_dev, after.st_ino, after.st_size, after.st_ctime_ns))
            state = 'unknown' if dispatch_ready else 'rejected'
            db.execute('INSERT INTO requests (request_id,thread,digest,state,detail,payload,source,dev,inode,offset,observed_uuid,session_key,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?,?)', (rid, thread, digest, state, 'Dispatch outcome unknown; never retry' if dispatch_ready else detail, encoded, str(source) if source else None, info.st_dev if info else None, info.st_ino if info else None, info.st_size if info else None, session_key, time.time()))
            db.execute('UPDATE requests SET provider=?,conversation_key=?,provider_home=? WHERE request_id=?', (agent.get('cli', 'claude') if agent else 'claude', (agent.get('conversation') or '') if agent else '', (agent.get('codex_home') or '') if agent else '', rid))
            db.commit()  # Durable unknown BEFORE subprocess, even if this process dies next.
            if dispatch_ready:
                generation = None
                if text == '/clear':
                    try:
                        generation = self.process_generation(agent)
                    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                        pass  # Claude clear still works; identity continuation fails closed.
                    if agent.get('cli') == 'codex' and generation is None:
                        db.execute("UPDATE requests SET state='rejected',detail='Cannot pin Codex process for clear continuation; nothing sent' WHERE request_id=?", (rid,))
                        return self.public(db.execute('SELECT * FROM requests WHERE request_id=?', (rid,)).fetchone())
                try:
                    run('--session', agent['server'], 'agent', 'prompt', agent['pane'], text)
                except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
                    pass  # Attempted dispatch is never a retryable rejection.
                else:
                    if text == '/clear':
                        db.execute("UPDATE requests SET state='context-clear-requested', detail='CLI accepted context clear; Harken history is unchanged',forwarded_at=? WHERE request_id=?", (time.time(), rid))
                        if generation:
                            db.execute('INSERT INTO clear_bindings (thread,server,pane,terminal,session,generation,deadline) VALUES (?,?,?,?,?,?,?) ON CONFLICT(thread) DO UPDATE SET session=excluded.session,generation=excluded.generation,deadline=excluded.deadline', (thread, agent['server'], agent['pane'], agent['terminal'], agent['session'], generation, time.time() + 120))
                    elif ordinary:
                        detail = ('Sent to Codex through Herdr; terminal receipt, execution and conversation identity are not confirmed' if agent.get('cli') == 'codex' else 'Sent to CLI through Herdr; native queue acceptance and execution are not confirmed')
                        db.execute("UPDATE requests SET state='accepted', detail=?,forwarded_at=? WHERE request_id=?", (detail, time.time(), rid))
                    else:
                        db.execute("UPDATE requests SET state='submitted', detail='Command forwarded; receipt and completion not confirmed',forwarded_at=? WHERE request_id=?", (time.time(), rid))
            return self.public(db.execute('SELECT * FROM requests WHERE request_id=?', (rid,)).fetchone())


def public_origin(value):
    """Accept one unambiguous HTTPS origin, never a URL or proxy header."""
    error = 'public origin must be https://hostname[:port] with no URL components'
    try:
        if not isinstance(value, str) or not value.isascii() or re.search(r'[\s%\\\\]', value):
            raise ValueError(error)
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not value.startswith('https://') or not parsed.netloc
                or parsed.path or parsed.query or parsed.fragment or '?' in value or '#' in value
                or parsed.username is not None or parsed.password is not None):
            raise ValueError(error)
        host = parsed.hostname
        if not host or parsed.netloc.endswith(':'):
            raise ValueError(error)
        try:
            address = ipaddress.ip_address(host)
            authority = '[' + address.compressed + ']' if address.version == 6 else str(address)
        except ValueError:
            if (len(host) > 253 or not re.fullmatch(r'[A-Za-z0-9.-]+', host)
                    or all(c.isdigit() or c == '.' for c in host)
                    or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in host.split('.'))):
                raise ValueError(error)
            authority = host.lower()
        port = parsed.port
        # urlsplit tolerates junk after an IPv6 closing bracket; reject it.
        if ':' in host and not re.fullmatch(r'\[[0-9A-Fa-f:.]+\](?::[0-9]+)?', parsed.netloc):
            raise ValueError(error)
        if port is not None and not 1 <= port <= 65535:
            raise ValueError(error)
        return 'https://' + authority + (':' + str(port) if port not in (None, 443) else '')
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(error) from exc


def terminal_qr(url, module):
    """Render locally using ASCII only; the QR contains the private token URL."""
    code = module.QRCode(border=4)
    code.add_data(url)
    code.make(fit=True)
    # ASCII avoids terminal-specific block glyphs; scan contrast depends on theme.
    for row in code.get_matrix():
        print(''.join('##' if cell else '  ' for cell in row), flush=True)


def save_qr_svg(url, module, destination):
    """Atomically replace a user-owned QR file, keeping token contents private."""
    code = module.QRCode(border=4, error_correction=module.constants.ERROR_CORRECT_L)
    code.add_data(url); code.make(fit=True)
    matrix = code.get_matrix(); size = len(matrix)
    cells = ''.join(f'M{x},{y}h1v1h-1z' for y, row in enumerate(matrix) for x, cell in enumerate(row) if cell)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="320" height="320" viewBox="0 0 {size} {size}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="white"/><path d="{cells}" fill="black"/></svg>'
    path = Path(destination)
    if not path.is_absolute() or path.is_symlink() or path.resolve().is_relative_to(Path.home().resolve()):
        raise ValueError('--qr-file must be an absolute path outside HOME, not a symlink')
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('--qr-file must be a user-owned regular file')
    import tempfile
    fd, temporary = tempfile.mkstemp(prefix='.harken-qr-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(svg)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def runtime_directory():
    # sshd resolves this name on every forwarded connection. It must stay
    # protected even when Harken (or the whole login session) is absent.
    for parent in (Path('/run'), Path('/run/user')):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Unsafe runtime directory hierarchy')
    return Path('/run/user') / str(os.getuid())


class PrivateHTTPServer(socketserver.ThreadingUnixStreamServer):
    """HTTP over a private Linux socket. The port is a client Host, not a TCP bind."""
    daemon_threads = True

    def __init__(self, port, handler):
        self.server_port = port
        self._owner = None
        self._identity = None
        try:
            directory = runtime_directory()
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o700):
                raise ValueError('Expected an owner-only 0700 runtime directory')
            path = directory / f'harken-{port}.sock'
            super().__init__(str(path), handler)
        except OSError as exc:
            raise ValueError('Cannot open private socket; check /run/user/<uid> and whether Harken is already running') from exc

    def server_bind(self):
        path = Path(self.server_address)
        # Keep the lock inode across restarts. A second start must not unlink
        # the first listener, even when using a different state directory.
        self._owner = os.open(str(path) + '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(self._owner)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError('Unsafe private listener lock')
        fcntl.flock(self._owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            existing = path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                raise ValueError('Refusing to replace a non-Harken socket path')
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(1)
                try:
                    probe.connect(str(path))
                except ConnectionRefusedError:
                    path.unlink()  # stale after an unclean exit
                else:
                    raise ValueError('Private listener is already in use')
        super().server_bind()
        self._identity = path.lstat()
        path.chmod(0o600)

    def server_close(self):
        try:
            super().server_close()
            if self._identity is not None:
                path = Path(self.server_address)
                try:
                    if os.path.samestat(path.lstat(), self._identity):
                        path.unlink()
                except FileNotFoundError:
                    pass
                self._identity = None
        finally:
            if self._owner is not None:
                os.close(self._owner)
                self._owner = None


UI_ASSETS = MappingProxyType({
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/favicon.svg': ('favicon.svg', 'image/svg+xml'),
    '/favicon.png': ('favicon.png', 'image/png'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/code-viewer.js': ('code-viewer.js', 'text/javascript; charset=utf-8'),
    '/vendor/highlight.min.js': ('vendor/highlight.min.js', 'text/javascript; charset=utf-8'),
    '/vendor/marked.js': ('vendor/marked.js', 'text/javascript; charset=utf-8'),
    '/vendor/purify.js': ('vendor/purify.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
})
UI_ASSET_MAX_BYTES = 4 * 1024 * 1024
UI_BUNDLE_MAX_BYTES = 16 * 1024 * 1024


def capture_ui_bundle(directory):
    """Capture a bounded startup snapshot, never a per-request checkout read.

    This pairs the running process with its captured UI, not a signed release or
    protection against a malicious process running as the same local user.
    """
    directory = Path(directory)
    assets, stamps, total = {}, {}, 0

    def stamp(path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    for route, (name, kind) in UI_ASSETS.items():
        path = directory / name
        before = stamp(path)
        stamps[path] = before
        if before is None or not stat.S_ISREG(before[2]):
            continue  # Absent/unavailable assets stay unavailable until restart.
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino, opened.st_mode, opened.st_size,
                        opened.st_mtime_ns, opened.st_ctime_ns) != before:
                    raise ValueError('Installed UI changed during startup; retry after edits finish')
                if before[3] > UI_ASSET_MAX_BYTES:
                    raise ValueError('Installed UI asset exceeds the startup size limit')
                content = stream.read(UI_ASSET_MAX_BYTES + 1)
                after = os.fstat(stream.fileno())
                if (after.st_dev, after.st_ino, after.st_mode, after.st_size,
                        after.st_mtime_ns, after.st_ctime_ns) != before:
                    raise ValueError('Installed UI changed during startup; retry after edits finish')
        except OSError:
            raise ValueError('Installed UI cannot be captured safely at startup') from None
        total += len(content)
        if len(content) > UI_ASSET_MAX_BYTES or total > UI_BUNDLE_MAX_BYTES:
            raise ValueError('Installed UI exceeds the startup bundle size limit')
        assets[route] = (content, kind)
    if any(stamp(path) != before for path, before in stamps.items()):
        raise ValueError('Installed UI changed during startup; retry after edits finish')

    digest = hashlib.sha256(b'harken-ui-bundle-v1\0')
    for route, (name, kind) in sorted(UI_ASSETS.items()):
        content = assets[route][0] if route in assets else None
        digest.update(json.dumps([route, name, kind, None if content is None else len(content)],
                                 separators=(',', ':')).encode() + b'\0')
        if content is not None:
            digest.update(content)
    revision = digest.hexdigest()
    if '/' in assets:
        try:
            index = assets['/'][0].decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Installed UI index is not valid UTF-8') from None
        if index.count('<head>') != 1:
            raise ValueError('Installed UI index requires one head element')
        index = index.replace('<head>', '<head><meta name="harken-ui-bundle" content="' + revision + '">', 1)
        for route, (name, _) in UI_ASSETS.items():
            if route == '/':
                continue
            pattern = r'\b(src|href)=([\'\"])((?:\./|/)?' + re.escape(name) + r')\2'
            index = re.sub(pattern, lambda match: match[1] + '=' + match[2] + match[3]
                           + '?bundle=' + revision + match[2], index)
        assets['/'] = (index.encode('utf-8'), assets['/'][1])
    return revision, MappingProxyType(assets)


def serve(port, allowed, discover_all=False, *, state_dir, public=None, qr=False, qr_file=None, connectors_config=None, rotate_token=False, show_token=False, relay_input=False):
    if not state_dir:
        raise ValueError('An explicit private state directory is required')
    ui_bundle_revision, ui_assets = capture_ui_bundle(ROOT / 'ui')
    if public is not None:
        public = public_origin(public)
    if qr_file:
        destination = Path(qr_file)
        # QR output must never replace persistent credentials, lock inodes,
        # journals, or configuration. Ordinary phone.svg destinations still work.
        resolved = destination.resolve()
        reserved = {'auth-token', 'auth-token.lock', 'config.json', 'thread-map.json', 'thread-map.lock', input_relay.NAME}
        reserved.update(name + suffix for name in ('submissions.sqlite3', 'thread-registry.sqlite3')
                        for suffix in ('', '-journal', '-wal', '-shm'))
        if (not destination.is_absolute() or destination.is_symlink()
                or (resolved.parent == Path(state_dir).resolve() and resolved.name in reserved)
                or resolved.is_relative_to(Path(state_dir).resolve() / 'music')
                or (connectors_config and resolved == Path(connectors_config).resolve())
                or (destination.exists() and not stat.S_ISREG(destination.lstat().st_mode))
                or resolved.is_relative_to(Path.home().resolve())):
            raise ValueError('Choose a private QR file that is not a credential, state, or configuration file')
    qr_module = None
    if qr or qr_file:
        try:
            import qrcode as qr_module
        except ImportError as exc:
            raise ValueError('--qr requires the optional harken-server[qr] extra') from exc
    project_prs = connectors.ProjectPRs(connectors_config)
    code_sources = code_viewer.Store(project_prs)
    journal = SubmissionJournal(state_dir)
    music = music_library.Store(journal)
    music_upload_slot = threading.BoundedSemaphore(1)
    registry = thread_registry.ThreadRegistry(state_dir)
    activity = thread_activity.Store(journal)
    names = thread_names.Store(journal)
    auto_titles = thread_names.AutoTitles()
    colors = project_colors.Store(journal)
    response_statuses = response_status.Store(state_dir)
    project_views = connector_views.Store(journal)
    response_index = ResponseIndex()
    silent_turns = SilentTurnTracker()
    background_shells = BackgroundShellIndex()
    loop_statuses = LoopStatusIndex(state_dir)
    dictation.configure_gateway(load_voice_gateway(state_dir))
    def live_agents():
        discovered = discover()
        agents = journal.bind_discovered(discovered)
        return thread_registry.Discovery((a for a in agents if discover_all or (a.get('cli') != 'codex' and (
            a['session'] in allowed or any(
                hashlib.sha256('\0'.join([a['server'], a['pane'], a['terminal'], sid]).encode()).hexdigest() == a['id']
                for sid in allowed)))), complete=getattr(discovered, 'complete', True))

    inputs = input_relay.Relay(lambda event, binding: resolve_input(event, binding, live_agents()))

    def quiet_binding(agent, discovered):
        if (not getattr(discovered, 'complete', True) or agent.get('cli') != 'claude'
                or not code_viewer.binding(agent) or inputs.waiting(agent['id'])):
            return False
        matches = [a for a in discovered if a['id'] == agent['id'] or a['session'] == agent['session']]
        if len(matches) != 1 or code_viewer.binding(matches[0]) != code_viewer.binding(agent):
            return False
        current = matches[0]
        # Reuse positive sidebar hints only as vetoes. Never sample the
        # terminal from a message read or treat a missing hint as proof.
        key = tuple(current[field] for field in ('id', 'server', 'pane', 'terminal', 'session'))
        return (current.get('status') in ('idle', 'done') and not current.get('pending_input')
                and not current.get('background_shells') and not current.get('read_only')
                and not background_shells.has_cached_work(key) and not loop_statuses.has_cached_work(key))

    def ordered_threads(reorder=None, rename=None):
        # Bind /clear and authorize before assigning/exporting. Discovery runs
        # under the registry's cross-process lock. Never route CLI work by number.
        def discover_ordered():
            agents = live_agents()
            current = [a for a in agents
                if a.get('status') not in ('ended', 'exited', 'stopped', 'dead', 'terminated', 'closed')]
            auto_titles.observe(current, complete=getattr(agents, 'complete', True))
            named = names.decorate(current)
            if rename is not None:
                agent = next((a for a in current if a['id'] == rename['thread']), None)
                if agent is None:
                    raise LookupError('Session ended, changed, or not allowed')
                fields = names.save(agent, rename['mode'], rename['title'], rename['revision'])
                next(a for a in named if a['id'] == agent['id']).update(fields)
            responses, response_times = response_index.scan(current, include_times=True)
            decorated = activity.observe(named, responses, response_times)
            sample_agents = thread_registry.Discovery(decorated, complete=getattr(agents, 'complete', True))
            hints = loop_statuses.decorate(background_shells.decorate(sample_agents))
            return thread_registry.Discovery(hints, complete=getattr(agents, 'complete', True))
        result = registry.lookup(discover_ordered, reorder=reorder, fresh=rename is not None)
        result['threads'] = colors.decorate(result['threads'])
        for row in result['threads']:
            if pending := inputs.waiting(row['id']):
                row['pending_input'] = pending
        pr_revisions = {}
        pr_counts, pr_updates = project_prs.summaries((a.get('project') for a in result['threads']),
                                                    project_views, revisions=pr_revisions)
        return {'voice_instance': voice_instance, 'attachments_enabled': attachments.enabled(), 'allowed_skills': sorted(journal.allowed_skills),
                'project_prs_enabled': project_prs.enabled, 'thread_activity_enabled': True, 'thread_names_enabled': True, 'order_revision': result['order_revision'],
                'discovery_complete': result['discovery_complete'],
                'project_pr_counts': pr_counts, 'project_pr_updates': pr_updates, 'project_pr_revisions': pr_revisions,
                'threads': [{k: v for k, v in a.items() if k not in ('session', 'terminal', 'conversation', 'codex_home', 'response_token')} for a in result['threads']]}

    # Load/create credentials only after the listener binds successfully below.
    # A failed duplicate-port start must never rotate the running server's token.
    token = None
    conversation_search = ConversationSearch(secrets.token_bytes(32))
    # Bind cloud requests to the provider listing for this server lifetime.
    # A restart can change the gateway without changing the URL or bearer.
    voice_instance = uuid.uuid4().hex
    dictation_slot = threading.BoundedSemaphore(1)
    speech_slot = threading.BoundedSemaphore(2)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log URLs, tokens, or conversation data.

        def reply(self, status, data, kind='application/json'):
            body = json.dumps(data).encode() if kind == 'application/json' else data
            try:
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Harken-UI-Bundle', ui_bundle_revision)
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Permissions-Policy', 'microphone=(self), camera=(), geolocation=()')
                self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionError, TimeoutError):
                # Navigation, suspended mobile tabs, and SSH tunnel changes can
                # close the socket mid-response. Never reply again or replay work.
                self.close_connection = True

        def valid_host(self):
            # Never derive trust from Host or forwarded headers.
            return self.headers.get_all('Host', []) in [[host] for host in allowed_hosts]

        def do_POST(self):
            if not self.valid_host():
                return self.reply(403, {'error': 'Host forbidden'})
            if not secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                return self.reply(401, {'error': 'Authentication required'})
            origin = self.headers.get('Origin')
            if (len(self.headers.get_all('Origin', [])) > 1
                    or (origin is not None and origin not in allowed_origins)
                    or (origin is None and self.headers.get('Sec-Fetch-Mode') in ('cors', 'same-origin', 'navigate'))):
                return self.reply(403, {'error': 'Cross-origin submission forbidden'})
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                return self.reply(403, {'error': 'Cross-site submission forbidden'})
            bundle_headers = self.headers.get_all('X-Harken-UI-Bundle', [])
            if bundle_headers and (len(bundle_headers) != 1
                    or not re.fullmatch(r'[a-f0-9]{64}', bundle_headers[0])
                    or bundle_headers[0] != ui_bundle_revision):
                # Reject stale browser work before reading any body or touching
                # discovery, receipts, acknowledgments, settings, or providers.
                self.close_connection = True
                return self.reply(409, {'error': 'UI bundle changed. Reload Harken before submitting; nothing sent or saved.'})
            music_path = urlsplit(self.path)
            if music_path.path in ('/api/music/upload', '/api/music/settings'):
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    maximum = music_library.MAX_FILE if music_path.path.endswith('/upload') else 65536
                    if (len(self.headers.get_all('Content-Length', [])) != 1 or not 0 < length <= maximum
                            or self.headers.get('Transfer-Encoding')):
                        self.close_connection = True
                        return self.reply(400, {'error': 'Bounded music request required'})
                    if music_path.path.endswith('/upload'):
                        if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/octet-stream':
                            self.close_connection = True
                            return self.reply(400, {'error': 'Raw audio upload required'})
                        query = parse_qs(music_path.query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
                        if set(query) != {'upload_id', 'name', 'mime'} or any(len(v) != 1 for v in query.values()):
                            raise ValueError('Exact music upload fields required')
                        if not music_upload_slot.acquire(blocking=False):
                            self.close_connection = True
                            return self.reply(429, {'error': 'A music upload is in progress; no retry was scheduled'})
                        try:
                            return self.reply(200, music.upload(self.rfile, length, query['upload_id'][0], query['name'][0], query['mime'][0], set_timeout=self.connection.settimeout))
                        finally:
                            music_upload_slot.release()
                    if music_path.query or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        raise ValueError('Music settings JSON required')
                    self.connection.settimeout(10)
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError('Incomplete music settings')
                    return self.reply(200, music.update(json.loads(raw)))
                except music_library.UploadTimeout:
                    self.close_connection = True
                    return self.reply(408, {'error': 'Music upload deadline exceeded; no automatic retry'})
                except music_library.Conflict:
                    return self.reply(409, {'error': 'Music library changed on another device; reload it before saving'})
                except (ValueError, UnicodeError):
                    self.close_connection = True
                    return self.reply(400, {'error': 'Invalid music request; audio must be supported and within the library limits'})
                except (OSError, sqlite3.Error, RuntimeError):
                    self.close_connection = True
                    return self.reply(503, {'error': 'Music storage unavailable; no automatic retry'})
            if self.path == '/api/project-prs/seen':
                self.close_connection = True
                return self.reply(409, {'error': 'View acknowledgment retired; only an accepted Harken PR action can clear updates'})
            if self.path == '/api/project-prs/action':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if (len(self.headers.get_all('Content-Length', [])) != 1 or not 0 < length <= 1024
                            or self.headers.get('Transfer-Encoding')
                            or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json'):
                        self.close_connection = True
                        return self.reply(400, {'error': 'Bounded project view JSON required'})
                    self.connection.settimeout(10)
                    payload = connectors.decode_json(self.rfile.read(length))
                    if (not isinstance(payload, dict) or set(payload) != {'thread', 'generation', 'version', 'snapshot_id', 'number', 'action', 'request_id'}
                            or not isinstance(payload['thread'], str) or not re.fullmatch(r'[a-f0-9]{64}', payload['thread'])
                            or not isinstance(payload['snapshot_id'], str) or not re.fullmatch(r'[a-f0-9]{64}', payload['snapshot_id'])):
                        raise ValueError('Invalid project view')
                    action = validate_pr_action({key:payload[key] for key in ('generation', 'version', 'snapshot_id', 'number', 'action')})
                    if not isinstance(payload['request_id'], str) or not re.fullmatch(r'[a-f0-9-]{36}', payload['request_id']) or str(uuid.UUID(payload['request_id'])) != payload['request_id']:
                        raise ValueError('Invalid PR action request')
                    agent = next((a for a in live_agents() if a['id'] == payload['thread']), None)
                    if agent is None:
                        return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                    snapshot = project_prs.read(agent.get('project'))
                    # Verify binding again before acknowledging private display
                    # state. Never modify the producer's file or infer a change.
                    if not any((a['id'], a['session'], a.get('project')) == (agent['id'], agent['session'], agent.get('project')) for a in live_agents()):
                        return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                    try:
                        with journal.lock, journal.connect() as db:
                            receipt = db.execute('SELECT * FROM requests WHERE request_id=?', (payload['request_id'],)).fetchone()
                            if (receipt is None or receipt['thread'] != agent['id'] or receipt['session_key'] != agent['session']
                                    or receipt['state'] not in ('accepted', 'observed') or receipt['forwarded_at'] <= 0
                                    or json.loads(receipt['payload']).get('pr_action') != action):
                                raise ValueError('Accepted matching Harken PR action receipt required')
                            selected = connectors.action_snapshot(snapshot, action)
                            if selected is None:
                                raise ValueError('Exact fresh PR repository section required')
                            result = project_views.acknowledge_action(selected, payload['generation'], payload['version'], payload['snapshot_id'], payload['number'])
                    except ValueError:
                        return self.reply(409, {'error': 'Project snapshot changed or is not fresh; refresh before acknowledging'})
                    row = next(item for item in result['items'] if item['number'] == payload['number'])
                    return self.reply(200, {'repository':result['repository'], 'change_tracking':result['change_tracking'],
                                           'ack_policy':'action', 'number':payload['number'], 'handled_version':row['handled_version'],
                                           'update_unseen':result['update_unseen']})
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Exact thread and producer view version required'})
                except (OSError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                    return self.reply(503, {'error': 'Project view acknowledgment unavailable; nothing retried'})
            if self.path == '/api/thread-name':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if (len(self.headers.get_all('Content-Length', [])) != 1
                            or not 0 < length <= thread_names.MAX_BODY or self.headers.get('Transfer-Encoding')
                            or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json'):
                        self.close_connection = True
                        return self.reply(400, {'error': 'Bounded thread name JSON required'})
                    self.connection.settimeout(10)
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError('Incomplete thread name request')
                    payload = thread_names.parse_payload(raw)
                    # Fresh discovery, shared display CAS and map export are serialized
                    # with listing/order exports. Never send /rename or agent input.
                    return self.reply(200, ordered_threads(rename=payload))
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Exact live thread, mode, bounded title and revision required'})
                except LookupError:
                    return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                except thread_names.TitleConflict:
                    return self.reply(409, {'error': 'Thread name changed; refresh before saving again'})
                except (OSError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                    return self.reply(503, {'error': 'Thread name save unconfirmed; refresh before trying again; nothing retried'})
            if self.path == '/api/thread-activity':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if (len(self.headers.get_all('Content-Length', [])) != 1
                            or not 0 < length <= 1024 or self.headers.get('Transfer-Encoding')
                            or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json'):
                        self.close_connection = True
                        return self.reply(400, {'error': 'Bounded thread activity JSON required'})
                    self.connection.settimeout(10)
                    def unique(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result:
                                raise ValueError('Duplicate field')
                            result[key] = value
                        return result
                    payload = json.loads(self.rfile.read(length), object_pairs_hook=unique)
                    if (not isinstance(payload, dict) or set(payload) != {'thread', 'response_token', 'visited'}
                            or not isinstance(payload['thread'], str) or not re.fullmatch(r'[a-f0-9]{64}', payload['thread'])
                            or type(payload['visited']) is not bool
                            or (payload['response_token'] is not None and (not isinstance(payload['response_token'], str)
                                or not re.fullmatch(r'[a-f0-9]{64}', payload['response_token'])))
                            or (not payload['visited'] and payload['response_token'] is None)):
                        raise ValueError('Invalid thread activity')
                    agent = next((a for a in live_agents() if a['id'] == payload['thread']), None)
                    if agent is None or agent.get('status') in ('ended', 'exited', 'stopped', 'dead', 'terminated', 'closed'):
                        return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                    # Exact tokens acknowledge only the response actually rendered,
                    # not anything arriving between listing, display and this POST.
                    result = activity.visit(agent, payload['response_token'], visited=payload['visited'])
                    return self.reply(200, {k:v for k,v in result.items() if k != 'response_token'} | {
                        'response_acknowledged': payload['response_token'] is not None
                            and payload['response_token'] == result['response_token'] and not result['unread_response']})
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Exact live thread, response token and visit flag required'})
                except (OSError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                    return self.reply(503, {'error': 'Thread activity unavailable; nothing retried'})
            if self.path == '/api/thread-order':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if (len(self.headers.get_all('Content-Length', [])) != 1
                            or not 0 < length <= thread_registry.MAX_ORDER_BODY
                            or self.headers.get('Transfer-Encoding')
                            or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json'):
                        return self.reply(400, {'error': 'Bounded thread order JSON required (80 KiB maximum)'})
                    self.connection.settimeout(10)
                    payload = thread_registry.parse_order_payload(self.rfile.read(length))
                    return self.reply(200, ordered_threads(payload))
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Exact unique thread_ids and current revision required'})
                except thread_registry.DiscoveryIncomplete:
                    return self.reply(503, {'code': 'discovery_incomplete', 'error': 'A Herdr server is unreachable or live discovery is incomplete. Thread order cannot be saved until discovery recovers.'})
                except thread_registry.OrderConflict:
                    return self.reply(409, {'error': 'Thread order changed; reload current threads before reordering'})
                except (OSError, KeyError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                    return self.reply(503, {'error': 'Thread order unavailable; reload current threads before reordering'})
            if self.path == '/api/dictation':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= dictation.MAX_BODY or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        return self.reply(400, {'error': 'Bounded JSON body required'})
                    self.connection.settimeout(15)
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError('Invalid dictation request')
                    if payload.get('provider') != 'local' and payload.pop('voice_instance', None) != voice_instance:
                        return self.reply(409, {'error': 'Voice configuration changed. Reconnect and review the provider.'})
                    if not dictation_slot.acquire(blocking=False):
                        return self.reply(429, {'error': 'A transcription is already in progress. No request queued.'})
                    try:
                        result = dictation.transcribe(payload)
                    finally:
                        dictation_slot.release()
                    return self.reply(200, result)
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Invalid dictation payload (10 MiB audio; vocabulary 1000 bytes / 80 words)'})
                except (dictation.Unavailable, OSError):
                    return self.reply(503, {'error': 'Transcription unavailable; check host configuration or provider status. No automatic retry.'})
            if self.path == '/api/speech':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= dictation.SPEECH_MAX_BODY or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        return self.reply(400, {'error': 'Bounded JSON body required'})
                    self.connection.settimeout(15)
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError('Invalid speech request')
                    if payload.pop('voice_instance', None) != voice_instance:
                        return self.reply(409, {'error': 'Voice configuration changed. Reconnect and review the provider.'})
                    if not speech_slot.acquire(blocking=False):
                        return self.reply(429, {'error': 'Read-back is busy. No request queued.'})
                    try:
                        result = dictation.speak(payload)
                    finally:
                        speech_slot.release()
                    return self.reply(200, result)
                except (ValueError, UnicodeError):
                    return self.reply(400, {'error': 'Invalid speech payload (1500 characters)'})
                except (dictation.Unavailable, OSError):
                    return self.reply(503, {'error': 'Read-back unavailable; check host configuration or gateway status. No automatic retry.'})
            if self.path == '/api/attachments':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= attachments.MAX_BODY or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        return self.reply(400, {'error': 'Bounded JSON required (5 MiB screenshot)'})
                    self.connection.settimeout(15)
                    payload = json.loads(self.rfile.read(length))
                    agents = live_agents()
                    if isinstance(payload, dict) and any(a['id'] == payload.get('thread') and a.get('cli') == 'codex' and a.get('capabilities', {}).get('attachments') is not True for a in agents):
                        return self.reply(403, {'error': 'Screenshots are unavailable for this Codex session'})
                    return self.reply(200, journal.attachments.upload(payload, agents))
                except (ValueError, UnicodeError) as exc:
                    return self.reply(400, {'error': str(exc)})
                except (OSError, sqlite3.Error, RuntimeError):
                    return self.reply(503, {'error': 'Screenshot storage unavailable; nothing sent'})
            if self.path == '/api/queue':
                return self.reply(410, {'error': 'Harken queue retired. Send directly to the CLI; legacy items are retained but never dispatched.'})
            if self.path not in ('/api/send', '/api/reconcile', '/api/model', '/api/interrupt', '/api/input'):
                return self.reply(404, {'error': 'Unknown endpoint'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 200000 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                    return self.reply(400, {'error': 'Bounded JSON body required'})
                self.connection.settimeout(10)
                if self.path == '/api/input':
                    if (length > 1024 or len(self.headers.get_all('Content-Length', [])) != 1
                            or (origin is not None and not bundle_headers)):
                        return self.reply(400, {'error': 'Bounded current input decision required'})
                    try:
                        return self.reply(200, inputs.reply(self.rfile.read(length)))
                    except (KeyError, TypeError, ValueError, RecursionError):
                        return self.reply(409, {'error': 'Input changed, expired or invalid'})
                payload = json.loads(self.rfile.read(length))
                agents = live_agents()
                if (self.path != '/api/reconcile' and isinstance(payload, dict)
                        and isinstance(payload.get('thread'), str) and inputs.waiting(payload['thread'])):
                    return self.reply(409, {'error': 'Waiting for input'})
                if self.path != '/api/send' and isinstance(payload, dict) and any(a['id'] == payload.get('thread') and a.get('cli') == 'codex' and not ((self.path == '/api/interrupt' and a.get('capabilities', {}).get('interrupt') is True) or (self.path == '/api/model' and a.get('capabilities', {}).get('change_model') is True)) for a in agents):
                    return self.reply(403, {'error': 'This operation is unavailable for Codex; no input sent'})
                if self.path == '/api/interrupt':
                    return self.reply(200, journal.interrupt(payload, agents))
                if self.path == '/api/model':
                    return self.reply(200, {'submission': journal.select_model(payload, agents)})
                if self.path == '/api/reconcile':
                    return self.reply(200, {'submission': journal.reconcile_submission(payload, agents)})
                if isinstance(payload, dict) and 'pr_action' in payload:
                    action = validate_pr_action(payload['pr_action'])
                    agent = next((row for row in agents if row['id'] == payload.get('thread')), None)
                    if agent is None or not pr_action_matches(project_prs.read(agent.get('project')), action):
                        raise ValueError('PR action snapshot changed or is not fresh and complete')
                return self.reply(200, {'submission': journal.send(payload, agents, input_waiting=inputs.waiting)})
            except (ValueError, UnicodeError):
                return self.reply(409, {'error': 'Invalid submission or request ID conflict; nothing retried'})
            except (OSError, KeyError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                return self.reply(503, {'error': 'Submission unavailable; inspect status, do not resend'})

        def do_GET(self):
            if not self.valid_host():
                return self.reply(403, {'error': 'Host forbidden'})
            parsed = urlsplit(self.path)
            if parsed.path.startswith('/api/'):
                if not secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                    return self.reply(401, {'error': 'Authentication required'})
                if parsed.path == '/api/music' and not parsed.query:
                    try:
                        return self.reply(200, music.list())
                    except (OSError, ValueError, sqlite3.Error):
                        return self.reply(503, {'error': 'Music library unavailable'})
                if parsed.path.startswith('/api/music/audio/'):
                    if parsed.query or parsed.fragment or len(self.headers.get_all('Range', [])) > 1:
                        return self.reply(400, {'error': 'Exact music track and one byte range required'})
                    fd, headers_started = None, False
                    try:
                        fd, track = music.open_track(parsed.path[len('/api/music/audio/'):])
                        size = track['size']; start, end = 0, size - 1
                        requested = self.headers.get('Range')
                        if requested:
                            match = re.fullmatch(r'bytes=([0-9]{1,12})-([0-9]{0,12})', requested)
                            if not match:
                                headers_started = True
                                return self.reply(416, {'error': 'Single bounded byte range required'})
                            start = int(match[1]); end = min(int(match[2]) if match[2] else end, end)
                            if start >= size or end < start:
                                headers_started = True
                                return self.reply(416, {'error': 'Music byte range unavailable'})
                        headers_started = True
                        self.send_response(206 if requested else 200)
                        self.send_header('Content-Type', track['mime'])
                        self.send_header('Content-Length', str(end - start + 1))
                        self.send_header('Accept-Ranges', 'bytes')
                        if requested:
                            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                        self.send_header('Cache-Control', 'no-store')
                        self.send_header('X-Content-Type-Options', 'nosniff')
                        self.send_header('Content-Disposition', 'attachment; filename="harken-music.audio"')
                        self.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
                        self.end_headers(); self.connection.settimeout(30)
                        os.lseek(fd, start, os.SEEK_SET)
                        remaining = end - start + 1
                        while remaining:
                            block = os.read(fd, min(1024 * 1024, remaining))
                            if not block:
                                break
                            self.wfile.write(block); remaining -= len(block)
                        self.close_connection = True
                        return
                    except (ValueError, FileNotFoundError):
                        self.close_connection = True
                        if not headers_started:
                            return self.reply(404, {'error': 'Music track unavailable'})
                        return
                    except (OSError, sqlite3.Error):
                        self.close_connection = True
                        if not headers_started:
                            return self.reply(503, {'error': 'Music storage unavailable'})
                        return  # A partial audio response must never get a second reply.
                    finally:
                        if fd is not None:
                            os.close(fd)
                if parsed.path == '/api/queue':
                    return self.reply(410, {'error': 'Harken queue retired. Legacy items are retained but never dispatched.'})
                if parsed.path == '/api/dictation/providers' and not parsed.query:
                    return self.reply(200, dict(dictation.providers(), voice_instance=voice_instance))
                if parsed.path == '/api/health':
                    return self.reply(200, {'status': 'ok', 'mode': 'coordinated', 'server_version': '0.5.0', 'protocol_version': 1, 'music_library': True, 'ui_bundle_revision': ui_bundle_revision})
                try:
                    if parsed.path == '/api/threads':
                        return self.reply(200, ordered_threads())
                    if parsed.path == '/api/input':
                        match = re.fullmatch(r'thread=([0-9a-f]{64})', parsed.query)
                        if not match:
                            return self.reply(400, {'error': 'Exact thread required'})
                        thread = match[1]
                        request_id = inputs.waiting(thread)
                        try:
                            result = inputs.handle(thread, request_id) if request_id else None
                        except ValueError:
                            result = None
                        return self.reply(200, {'input': result})
                    agents = live_agents()
                    if parsed.path in ('/api/search', '/api/search/exchange'):
                        try:
                            is_exchange = parsed.path.endswith('/exchange')
                            parameters = conversation_search.parameters(parsed.query, exchange=is_exchange)
                            if not conversation_search.slot.acquire(blocking=False):
                                return self.reply(429, {'error': 'A conversation search is already in progress. No request queued.'})
                            try:
                                result = (conversation_search.exchange(agents, parameters) if is_exchange
                                          else conversation_search.search(agents, *parameters))
                                if is_exchange:
                                    binding = conversation_search.verify(parameters)['binding']
                                    if not any(a['id'] == result['thread'] and conversation_search.session_binding(a) == binding for a in live_agents()):
                                        raise SearchError(404, 'Session ended, changed, or not allowed')
                            finally:
                                conversation_search.slot.release()
                            return self.reply(200, result)
                        except SearchError as exc:
                            return self.reply(exc.status, {'error': exc.detail})
                    if parsed.path == '/api/project-files':
                        try:
                            thread, relative = code_viewer.project_parameters(parsed.query, parsed.fragment)
                            matches = [a for a in agents if a.get('id') == thread]
                            if (len(matches) != 1 or code_viewer.binding(matches[0]) is None
                                    or matches[0].get('status') in ('ended', 'exited', 'stopped', 'dead', 'terminated', 'closed')):
                                raise code_viewer.ProjectFileError(404)
                            agent = matches[0]
                            pinned = code_viewer.binding(agent)
                            protected = [state_dir]
                            if qr_file:
                                protected.append(qr_file)
                            if connectors_config:
                                protected.append(connectors_config)
                            if project_prs.inbox:
                                protected.append(project_prs.inbox)
                            result = code_viewer.read_project(agent, relative, protected=protected)
                            current = [a for a in live_agents() if a.get('id') == thread]
                            if (len(current) != 1 or code_viewer.binding(current[0]) != pinned
                                    or current[0].get('status') in ('ended', 'exited', 'stopped', 'dead', 'terminated', 'closed')):
                                raise code_viewer.ProjectFileError(404)
                            return self.reply(200, result)
                        except code_viewer.ProjectFileError as exc:
                            return self.reply(exc.status, {'error': exc.detail})
                    if parsed.path == '/api/code':
                        try:
                            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                            if (parsed.fragment or set(query) != {'thread', 'source'}
                                    or any(len(values) != 1 or not re.fullmatch(r'[a-f0-9]{64}', values[0])
                                           for values in query.values())):
                                raise ValueError()
                        except ValueError:
                            return self.reply(400, {'error': 'Exact thread and source IDs required'})
                        agent = next((a for a in agents if a['id'] == query['thread'][0]), None)
                        if not agent or code_viewer.binding(agent) is None:
                            return self.reply(404, {'error': 'Code source unavailable'})
                        snapshot = code_sources.snapshot(agent)
                        result = code_sources.read_source(snapshot, query['source'][0])
                        if (result is None or not code_sources.is_current(snapshot)
                                or not any(code_viewer.binding(a) == code_viewer.binding(agent)
                                           for a in live_agents())):
                            return self.reply(404, {'error': 'Code source unavailable'})
                        return self.reply(200, result)
                    if parsed.path == '/api/project-prs':
                        try:
                            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                            if set(query) != {'thread'} or len(query['thread']) != 1 or not re.fullmatch(r'[a-f0-9]{64}', query['thread'][0]):
                                raise ValueError()
                        except ValueError:
                            return self.reply(400, {'error': 'Exact thread required'})
                        agent = next((a for a in agents if a['id'] == query['thread'][0]), None)
                        if not agent:
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        code_snapshot = code_sources.snapshot(agent)
                        result = project_views.decorate(project_prs.read(agent.get('project')))
                        result = code_sources.decorate_prs(code_snapshot, result)
                        if not code_sources.is_current(code_snapshot):
                            for row in result.get('items', []):
                                row.pop('code_sources', None)
                        # Project data remains bound to the complete live terminal identity.
                        if not any(code_viewer.binding(a) == code_viewer.binding(agent)
                                   and code_viewer.binding(a) is not None for a in live_agents()):
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        return self.reply(200, result)
                    if parsed.path == '/api/models':
                        query = parse_qs(parsed.query)
                        if set(query) != {'thread'} or len(query['thread']) != 1:
                            raise ValueError('Exact thread required')
                        agent = next((a for a in agents if a['id'] == query['thread'][0]), None)
                        if not agent:
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        return self.reply(200, model_catalog(agent))
                    if parsed.path == '/api/reconciliation':
                        query = parse_qs(parsed.query)
                        if set(query) != {'thread'} or len(query['thread']) != 1:
                            raise ValueError('Exact thread required')
                        return self.reply(200, {'evidence': journal.reconciliation_evidence(query['thread'][0], agents)})
                    if parsed.path == '/api/submission':
                        key = parse_qs(parsed.query).get('thread', [''])[0]
                        agent = next((a for a in agents if a['id'] == key), None)
                        if not agent:
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        if agent.get('cli') == 'codex':
                            return self.reply(200, {'submission': journal.status(key, agent['session']), 'context_clear': journal.context_clear_status(key), 'codex_send': agent.get('codex_send') is True})
                        return self.reply(200, {'submission': journal.status(key, agent['session']), 'context_clear': journal.context_clear_status(key)})
                    if parsed.path == '/api/messages':
                        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if (set(query) - {'thread', 'revision'} or 'thread' not in query
                                or any(len(values) != 1 for values in query.values())
                                or ('revision' in query and not re.fullmatch(r'[a-f0-9]{64}', query['revision'][0]))):
                            return self.reply(400, {'error': 'Exact thread and optional revision required'})
                        key = query['thread'][0]
                        agent = next((a for a in agents if a['id'] == key), None)
                        if not agent:
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        if agent.get('cli') == 'codex' and agent.get('capabilities', {}).get('structured_messages') is True:
                            path = transcript(agent)
                            info = path.stat()
                            result = codex_adapter.recent(path, display_text, agent['conversation'])
                            codex_adapter.verified(run, agent)
                            after = path.stat()
                            if (info.st_dev, info.st_ino) != (after.st_dev, after.st_ino) or after.st_size < info.st_size:
                                raise ValueError('Codex rollout replaced or truncated while reading')
                            if agent['status'] in ('blocked', 'unknown'):
                                screen, _ = codex_adapter.preview(run, agent)
                                result['terminal_preview'] = display_text(screen)
                                result['notice'] = 'Codex requires attention in its original terminal. This screen is display-only; no approval will be sent.'
                            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                                stamp = (key, agent['session'], agent.get('project'), agent['conversation'], info.st_dev,
                                         info.st_ino, info.st_size, info.st_mtime_ns, agent['status'],
                                         result.get('terminal_preview'), int(time.time() // 60), journal.proceed_revision(agent))
                                revision = hmac.new(conversation_search.secret, repr(stamp).encode(), hashlib.sha256).hexdigest()
                                if query.get('revision') == [revision]:
                                    return self.reply(200, {'unchanged': True, 'revision': revision})
                                result['revision'] = revision
                                journal.offer_proceed(agent, result)
                            result['response_token'] = activity.token_for(agent, response_fingerprint(result))
                            return self.reply(200, result)
                        if agent.get('cli') == 'codex':
                            text, bounded = codex_adapter.preview(run, agent)
                            text = display_text(text)
                            if not any((a['id'], a.get('project')) == (agent['id'], agent.get('project')) for a in live_agents()):
                                return self.reply(404, {'error': 'Codex terminal ended or changed'})
                            revision = hmac.new(conversation_search.secret, (key + '\0' + text).encode(), hashlib.sha256).hexdigest()
                            if query.get('revision') == [revision]:
                                return self.reply(200, {'unchanged': True, 'revision': revision})
                            return self.reply(200, {'messages': [], 'model': None, 'model_source': None,
                                'activity': None, 'bounded': bounded, 'read_only': agent.get('codex_send') is not True,
                                'terminal_preview': text, 'revision': revision,
                                'notice': ('Codex live terminal preview. ' + ('Ordinary text and screenshot file references can be sent only while idle; PR buttons send ordinary prompts and dictation edits your local draft. ' if agent.get('codex_send') is True else 'Sending is unavailable on this server. ') + 'Herdr acceptance is not receipt or execution proof. Conversation ID and terminal draft state are not exposed. Avoid simultaneous terminal input. Structured history, automatic readback, hands-free, commands, model changes and interruption remain unavailable.')})
                        paths = list((Path.home() / '.claude/projects').glob('*/' + agent['session'] + '.jsonl'))
                        if not paths:
                            return self.reply(200, {'messages': [], 'model': None, 'model_source': None, 'activity': None, 'bounded': False, 'notice': '', 'transcript_pending': True})
                        if len(paths) != 1:
                            return self.reply(409, {'error': 'Transcript ambiguous'})
                        info = paths[0].stat()
                        status_revision, status_mapping = response_statuses.snapshot(agent, paths[0])
                        code_snapshot = code_sources.snapshot(agent)
                        origin_candidates = journal.review_origins(agent, paths[0])
                        origin_revision = hashlib.sha256(json.dumps(origin_candidates, sort_keys=True).encode()).hexdigest()
                        receipts = journal.silent_receipts(agent, paths[0], info)
                        quiet = quiet_binding(agent, agents)
                        binding = code_viewer.binding(agent)
                        stamp = (key, agent['session'], info.st_dev, info.st_ino, info.st_size,
                                 info.st_mtime_ns, info.st_ctime_ns, int(time.time() // 60), status_revision,
                                 code_snapshot.revision, origin_revision, agent.get('project'), journal.proceed_revision(agent),
                                 receipts, quiet)
                        revision = hmac.new(conversation_search.secret, repr(stamp).encode(), hashlib.sha256).hexdigest()
                        if query.get('revision') == [revision]:
                            code_current = code_sources.snapshot(agent).revision == code_snapshot.revision
                            fresh = live_agents()
                            if not binding or not any(code_viewer.binding(a) == binding for a in fresh):
                                return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                            if (code_current and quiet == quiet_binding(agent, fresh)
                                    and response_status._stable(info, paths[0].stat())):
                                return self.reply(200, {'unchanged': True, 'revision': revision})
                        candidates = []
                        result = recent(paths[0], review_origins=origin_candidates,
                                        silent_receipts=receipts[0], latest_interrupt=receipts[1], silent_candidates=candidates)
                        result = response_statuses.decorate(agent, paths[0], result, status_mapping)
                        result['messages'] = code_sources.decorate_messages(code_snapshot, result.get('messages', []))
                        after = paths[0].stat()
                        code_current = code_sources.snapshot(agent).revision == code_snapshot.revision
                        if not code_current:
                            for message in result['messages']:
                                message.pop('code_references', None)
                        fresh = live_agents()
                        if not binding or not any(code_viewer.binding(a) == binding for a in fresh):
                            return self.reply(404, {'error': 'Session ended, changed, or not allowed'})
                        still_quiet = quiet_binding(agent, fresh)
                        same_receipts = not candidates or receipts == journal.silent_receipts(agent, paths[0], after)
                        if (code_current and same_receipts and response_status._stable(info, after)
                                and response_status._stable(info, paths[0].stat())):
                            settling, peer = silent_turns.decorate(binding, result['messages'], candidates, quiet and still_quiet)
                            if peer:
                                result['silent_peer_turn'] = True
                            if not settling and quiet == still_quiet:
                                result['revision'] = revision
                            journal.offer_proceed(agent, result)
                        else:
                            silent_turns.decorate(binding, (), (), False)
                        result['response_token'] = activity.token_for(agent, response_fingerprint(result))
                        return self.reply(200, result)
                    return self.reply(404, {'error': 'Unknown endpoint'})
                except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
                    return self.reply(503, {'error': 'Session data temporarily unavailable'})
            if parsed.path not in UI_ASSETS or parsed.path not in ui_assets:
                return self.reply(404, {'error': 'Not found'})
            if parsed.query or parsed.fragment:
                try:
                    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
                    if parsed.fragment or set(query) != {'bundle'} or len(query['bundle']) != 1:
                        raise ValueError()
                except ValueError:
                    return self.reply(400, {'error': 'Exact UI bundle revision required'})
                if query['bundle'] != [ui_bundle_revision]:
                    return self.reply(409, {'error': 'UI bundle changed. Reload Harken to load the running server UI.'})
            content, kind = ui_assets[parsed.path]
            return self.reply(200, content, kind)

    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Choose a client forward port between 1 and 65535')
    server = PrivateHTTPServer(port, Handler)
    try:
        token_store = auth_token.TokenStore(state_dir, rotate=rotate_token)
        token = token_store.token
    except ValueError:
        server.server_close()
        raise
    try:
        if relay_input:
            inputs.start(state_dir)
        allowed_hosts = {f'127.0.0.1:{server.server_port}', f'localhost:{server.server_port}'}
        allowed_origins = {'http://' + host for host in allowed_hosts}
        if public:
            allowed_hosts.add(urlsplit(public).netloc)
            allowed_origins.add(public)
        origin = public or f'http://127.0.0.1:{server.server_port}'
        private_url = f'{origin}/#token={token}'
        print(f'Private SSH/proxy destination: /run/user/{os.getuid()}/harken-{port}.sock (no TCP listener)', flush=True)
        print(f'Harken client URL (requires a forward or HTTPS proxy): {origin}/', flush=True)
        print('Security: persistent token grants coordinated session control; no read-only mode. Restart does not revoke it. If a token, pairing URL, or QR is shared outside your authorized users, restart with --rotate-token and pair every client again.', flush=True)
        if show_token:
            print(f'Private pairing URL: {private_url}', flush=True)
            if port == 4317:
                print(f'Private desktop pairing code: {os.getuid()}:{token}', flush=True)
        if qr_file:
            try:
                save_qr_svg(private_url, qr_module, qr_file)
            except (OSError, ValueError):
                raise ValueError('Cannot write private QR file; choose a user-owned regular file path outside HOME') from None
            print('Private QR image saved to: ' + str(qr_file), flush=True)
        elif qr_module:
            terminal_qr(private_url, qr_module)
        print(('Discovery enabled for this user: select a thread to read its transcript.' if discover_all else 'Only explicitly allowed sessions are exposed.') + ' Coordinated control: NOT fully safe; no atomic identity/draft guard. Avoid terminal typing and other controllers.', flush=True)
        if claude_integration_installed() is False:
            print('WARNING: the Herdr Claude integration is not installed, so Claude conversations will not be listed. Codex terminal previews are independent. '
                  'Run "herdr integration install claude", then restart or resume your Claude sessions.', file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    finally:
        inputs.close()
        server.server_close()
        background_shells.close()
        loop_statuses.close()
        token_store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='harken-server 0.5.0')
    parser.add_argument('--port', type=int, default=4317, help='Browser forward port and private socket suffix; desktop requires 4317. No TCP listener.')
    parser.add_argument('--public-origin', type=public_origin, help='Explicit HTTPS browser origin behind a VPN-only reverse proxy; proxy to the owner-only Unix socket')
    access = parser.add_mutually_exclusive_group(required=True)
    access.add_argument('--allow-session', action='append', default=[], help='Exact Claude session UUID; repeat to allow more')
    access.add_argument('--discover', action='store_true', help='Authorize discovery and coordinated control of this user\'s live Herdr Claude and Codex sessions')
    parser.add_argument('--state-dir', required=True, help='Durable private directory outside HOME for credentials and the submission journal; optional config.json sets allowed_skills and voice_gateway')
    parser.add_argument('--input-relay', action='store_true', help='Enable the private socket for explicitly configured native input hooks')
    parser.add_argument('--connectors-config', help='Private 0600 JSON with Harken inbox and project mappings; reads externally landed PR snapshots only')
    parser.add_argument('--rotate-token', action='store_true', help='Explicitly replace the persistent bearer token on this startup; all clients must pair again')
    parser.add_argument('--show-token', action='store_true', help='Print the private browser URL and (port 4317) desktop pairing code; never use in shared logs')
    parser.add_argument('--qr', action='store_true', help='Print a private URL QR (localhost for SSH forwarding, or --public-origin; requires qr extra)')
    parser.add_argument('--qr-file', help='Save/replace a private QR SVG at an absolute path outside HOME, instead of terminal QR')
    args = parser.parse_args()
    if any(not re.fullmatch(r'[a-f0-9-]{36}', s) for s in args.allow_session):
        parser.error('Invalid session UUID')
    try:
        serve(args.port, set(args.allow_session), args.discover, state_dir=args.state_dir,
              public=args.public_origin, qr=args.qr, qr_file=args.qr_file, connectors_config=args.connectors_config,
              rotate_token=args.rotate_token, show_token=args.show_token, relay_input=args.input_relay)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
