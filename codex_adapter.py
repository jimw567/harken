"""Pinned live Codex panes, without guessing saved conversations from cwd/title.

Pin the foreground process and terminal, plus the provider hook's exact
conversation ID when running without the shared daemon. Without that binding,
retain the bounded visible-terminal fallback and never guess a saved rollout.
"""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
try:
    import tomllib
except ImportError:  # Python 3.10 remains supported; configured picker unavailable.
    tomllib = None
from datetime import datetime, timedelta, timezone


SESSION_ID = re.compile(r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}')
RECORD_LIMIT = 1024 * 1024


PREVIEW_LINES = 160
MAX_PREVIEW_BYTES = 64 * 1024


def process_identity(pid):
    if type(pid) is not int or pid <= 0:
        raise ValueError('Invalid Codex process')
    root = Path('/proc') / str(pid)
    if root.stat().st_uid != os.getuid():
        raise ValueError('Codex process must belong to the server user')
    executable = (root / 'exe').readlink()
    if executable.name != 'codex':
        raise ValueError('Foreground executable is not Codex')
    # Process starttime prevents a reused PID/terminal from inheriting a binding.
    fields = (root / 'stat').read_text().rsplit(')', 1)[1].split()
    if fields[0] == 'Z':
        raise ValueError('Codex process ended')
    return str(pid) + ':' + fields[19]


def live_rollout(pid, session):
    """Pin the hook's main rollout; extra open files must prove child ancestry."""
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        raise ValueError('Authoritative Codex conversation ID required')
    paths = {}
    for count, entry in enumerate((Path('/proc') / str(pid) / 'fd').iterdir()):
        if count >= 4096:
            raise ValueError('Codex descriptor scan exceeds bounds')
        try:
            target = entry.readlink()
        except FileNotFoundError:
            continue  # An unrelated short-lived descriptor can close mid-scan.
        if target.name.startswith('rollout-') and target.name.endswith('.jsonl'):
            paths[target] = entry
            if len(paths) > 128:
                raise ValueError('Too many open Codex rollouts')
    if not paths:
        raise ValueError('Codex live rollout unavailable or ambiguous')
    records, budget = {}, 8 * RECORD_LIMIT
    for path, entry in paths.items():
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            opened = entry.stat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino)):
                raise ValueError('Codex open rollout identity changed')
            first = stream.readline(min(RECORD_LIMIT, budget) + 1)
            if len(first) > min(RECORD_LIMIT, budget) or not first.endswith(b'\n'):
                raise ValueError('Codex rollout metadata unavailable')
            budget -= len(first)
            metadata = json.loads(first)
        payload = metadata.get('payload') if isinstance(metadata, dict) else None
        identity = payload.get('id') if isinstance(payload, dict) else None
        if (not isinstance(metadata, dict) or metadata.get('type') != 'session_meta'
                or not isinstance(identity, str) or not SESSION_ID.fullmatch(identity)
                or not path.name.endswith('-' + identity + '.jsonl') or identity in records):
            raise ValueError('Codex rollout metadata mismatch or duplicate identity')
        records[identity] = (path, payload)
    if session not in records:
        raise ValueError('Codex live rollout differs from hook conversation')
    parents = {}
    for identity, (_, payload) in records.items():
        source = payload.get('source')
        if identity == session:
            if isinstance(source, dict) and 'subagent' in source:
                raise ValueError('Codex hook identifies a child, not the main conversation')
            continue
        subagent = source.get('subagent') if isinstance(source, dict) else None
        spawn = subagent.get('thread_spawn') if isinstance(subagent, dict) else None
        parent = spawn.get('parent_thread_id') if isinstance(spawn, dict) else None
        if (not isinstance(parent, str) or not SESSION_ID.fullmatch(parent)
                or type(spawn.get('depth')) is not int or spawn['depth'] < 1
                or any(payload[field] != parent for field in ('parent_thread_id', 'forked_from_id') if field in payload)):
            raise ValueError('Extra Codex rollout is not a verified child')
        parents[identity] = parent
    for identity in parents:
        visited = set()
        while identity != session:
            if identity in visited or identity not in parents:
                raise ValueError('Codex child ancestry is unrelated or ambiguous')
            visited.add(identity)
            identity = parents[identity]
    return records[session][0]


def binding(query, server, pane, terminal):
    current = query('--session', server, 'agent', 'get', pane)['agent']
    if (current.get('agent') != 'codex' or current.get('pane_id') != pane
            or current.get('terminal_id') != terminal):
        raise ValueError('Codex terminal changed')
    info = query('--session', server, 'pane', 'process-info', '--pane', pane)['process_info']
    processes = info.get('foreground_processes')
    if info.get('pane_id') != pane or not isinstance(processes, list) or len(processes) != 1:
        raise ValueError('Unique foreground Codex process required')
    process = processes[0]
    if not isinstance(process, dict) or process.get('name') != 'codex':
        raise ValueError('Foreground process is not Codex')
    key = 'codex:' + process_identity(process.get('pid'))
    current = dict(current)
    # The shared daemon can report another pane's inherited identity. Structured
    # reads require the provider hook AND a directly running no-daemon TUI.
    sid = conversation(current) if '--no-daemon' in process.get('argv', []) else None
    if sid:
        opened = live_rollout(process['pid'], sid)
        info = opened.stat()
        current['_codex_rollout_identity'] = (info.st_dev, info.st_ino)
        key += ':' + sid
        current['_codex_conversation'] = sid
        environment = (Path('/proc') / str(process['pid']) / 'environ').read_bytes()
        homes = [entry.split(b'=', 1)[1].decode() for entry in environment.split(b'\0') if entry.startswith(b'CODEX_HOME=')]
        current['_codex_home'] = str(Path(homes[0]) if homes and homes[0] else Path.home() / '.codex')
    return key, current


# Prompt-based conveniences share the existing journal; terminal snapshots do
# not support response attribution, automatic speech, or turn-completion gates.
CAPABILITIES = {
    'send': True, 'attachments': True, 'project_pr_actions': True,
    'dictation': True, 'handsfree': False, 'structured_messages': False,
    'interrupt': False, 'change_cli': False, 'change_model': False,
}


def conversation(current):
    """Accept only the installed provider hook's exact conversation report."""
    identity = current.get('agent_session') or {}
    if (identity.get('agent') == 'codex' and identity.get('kind') == 'id'
            and identity.get('source') == 'herdr:codex' and isinstance(identity.get('value'), str)
            and SESSION_ID.fullmatch(identity['value'])):
        return identity['value']
    return None


def transcript(session, home=None):
    """Resolve one exact ID under CODEX_HOME; never newest/cwd/title selection."""
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        raise ValueError('Authoritative Codex conversation ID required')
    home = Path(home or os.environ.get('CODEX_HOME') or Path.home() / '.codex').resolve()
    root = home / 'sessions'
    paths = list(root.glob('*/*/*/rollout-*-' + session + '.jsonl'))
    if len(paths) != 1 or paths[0].is_symlink() or not paths[0].resolve().is_relative_to(root.resolve()):
        raise ValueError('Exact Codex rollout unavailable or ambiguous')
    path = paths[0]
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('Codex rollout must be a same-user regular file')
        first = stream.readline(RECORD_LIMIT + 1)
        if len(first) > RECORD_LIMIT or not first.endswith(b'\n'):
            raise ValueError('Codex rollout metadata unavailable')
        metadata = json.loads(first)
        payload = metadata.get('payload') if isinstance(metadata, dict) else None
        if (not isinstance(metadata, dict) or metadata.get('type') != 'session_meta' or not isinstance(payload, dict)
                or payload.get('id') != session):
            raise ValueError('Codex rollout conversation mismatch')
    return path


def verified(query, agent, states=None):
    session, current = binding(query, agent['server'], agent['pane'], agent['terminal'])
    if session != agent['session'] or current.get('cwd') != agent.get('project'):
        raise ValueError('Codex process or workspace changed')
    expected = agent.get('conversation')
    if expected and conversation(current) != expected:
        raise ValueError('Codex conversation changed')
    if states is not None and current.get('agent_status') not in states:
        raise ValueError('Codex is not ready')
    return current


def message(row):
    """Provider records to public prose; never reasoning/tool/context records."""
    payload = row.get('payload')
    if not isinstance(payload, dict):
        return None
    if row.get('type') == 'event_msg' and payload.get('type') == 'item_completed':
        item = payload.get('item')
        if not isinstance(item, dict) or item.get('type') != 'UserMessage':
            return None
        uid, blocks, role = item.get('id'), item.get('content'), 'user'
        allowed = ('text',)
    elif (row.get('type') == 'response_item' and payload.get('type') == 'message' and payload.get('role') == 'assistant'
          and payload.get('phase') in (None, 'commentary', 'final_answer')
          and payload.get('channel') not in ('analysis', 'reasoning')):
        uid, blocks, role = payload.get('id'), payload.get('content'), 'assistant'
        allowed = ('output_text', 'text')
    else:
        return None
    if not isinstance(uid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', uid) or not isinstance(blocks, list):
        return None
    text = '\n'.join(block['text'] for block in blocks if isinstance(block, dict)
                     and block.get('type') in allowed and isinstance(block.get('text'), str))
    if not text.strip():
        return None
    timestamp = row.get('timestamp')
    return {'id': 'codex-' + uid, 'role': role, 'text': text,
            'timestamp': timestamp if isinstance(timestamp, str) else None}


def records(path, max_bytes=2 * 1024 * 1024):
    with path.open('rb') as stream:
        size = stream.seek(0, 2)
        start = max(0, size - max_bytes)
        stream.seek(start)
        if start:
            stream.readline(max_bytes)
        data = stream.read(max_bytes)
    result, complete_tail = [], True
    for line in data.splitlines(keepends=True):
        if not line.endswith(b'\n') or len(line) > RECORD_LIMIT:
            complete_tail = False
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            complete_tail = False
            continue
        if isinstance(row, dict):
            result.append(row)
        else:
            complete_tail = False
    return result, bool(start), complete_tail


def history_guard(row):
    payload = row.get('payload')
    kind = payload.get('type') if isinstance(payload, dict) else None
    # Native display history retains prior turns across compaction. The
    # replacement model context is never parsed as user/assistant conversation.
    # Rollback, unlike compaction, removes turns and needs explicit projection.
    if row.get('type') == 'history_replaced' or kind in ('thread_rolled_back', 'history_replaced'):
        raise ValueError('Codex history changed; unsupported rollback requires terminal inspection')


def model_catalog(agent):
    """Only an explicit native catalog; no provider requests or invented models."""
    result = {'options': [], 'source': None, 'replaces_builtins': False,
              'notice': 'No verified Codex catalog is configured. Model changes are unavailable; no model list is invented.'}
    if not agent.get('conversation') or not agent.get('codex_home') or tomllib is None:
        return result
    try:
        home = Path(agent['codex_home'])
        config = home / 'config.toml'
        with config.open('rb') as stream:
            raw = stream.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            return result
        settings = tomllib.loads(raw.decode())
        configured = settings.get('model_catalog_json')
        if not isinstance(configured, str) or not Path(configured).is_absolute():
            return result
        # Project/profile/CLI overrides are not exposed by Herdr. Catalog rows
        # are configured candidates, never a live availability guarantee.
        with Path(configured).open('rb') as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            return result
        catalog = json.loads(raw)
        models = catalog.get('models') if isinstance(catalog, dict) else None
        if not isinstance(models, list) or len(models) > 200:
            return result
        rows, seen = [], set()
        for model in models:
            if not isinstance(model, dict) or model.get('visibility') != 'list' or model.get('supported_in_api') is not True:
                continue
            slug = model.get('slug')
            if not isinstance(slug, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,199}', slug) or slug in seen:
                continue
            seen.add(slug)
            rows.append({'model': slug, 'label': str(model.get('display_name') or slug)[:200],
                         'description': str(model.get('description') or '')[:1000]})
        result.update(options=rows, source='configured-codex-catalog',
                      notice='Configured Codex catalog candidates. CLI/profile overrides, startup-only loading, provider availability and next-turn selection remain unverified.')
    except (OSError, ValueError, TypeError):
        pass
    return result


def input_is_shell_escape(text):
    # Codex's native ! prefix executes a host shell command, not an agent prompt.
    # Harken's host-terminal feature is separate and not authorized by Send.
    return isinstance(text, str) and text.lstrip().startswith('!')


def command_allowed(text):
    # Native Codex 0.179 inline rename and argument-free lifecycle commands.
    # Clear continuation and model-catalog validation live in the journal.
    if text in ('/clear', '/compact'):
        return True
    if not isinstance(text, str) or not text.startswith('/rename '):
        return False
    name = text[8:]
    return bool(name and name == name.strip() and len(name.encode()) <= 120
                and not any(ord(char) < 32 or 127 <= ord(char) < 160 for char in name))


def rename_receipt(home, session, text):
    """Exact-ID metadata index, not a loose terminal-title match."""
    if not isinstance(text, str) or not text.startswith('/rename ') or not command_allowed(text):
        return None
    path = Path(home or Path.home() / '.codex') / 'session_index.jsonl'
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('Invalid Codex session index')
        start = max(0, info.st_size - 256 * 1024)
        stream.seek(start)
        if start:
            stream.readline(256 * 1024)
        lines = stream.read(256 * 1024).splitlines(keepends=True)
    for line in reversed(lines):
        if not line.endswith(b'\n'):
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict) and row.get('id') == session:
            return row if row.get('thread_name') == text[8:] else None
    return None


def recent(path, clean, session=None):
    rows, bounded, complete_tail = records(path)
    messages, seen = [], {}
    candidate = final = None
    model, model_timestamp, activity = None, None, None
    turn, completed, turn_users = None, None, []
    for row in rows:
        history_guard(row)
        payload = row.get('payload')
        if not isinstance(payload, dict):
            continue
        if row.get('type') == 'session_meta' and session is None:
            session = payload.get('id')
        if session and payload.get('thread_id') is not None and payload['thread_id'] != session:
            raise ValueError('Codex rollout contains a different conversation')
        kind = payload.get('type')
        if row.get('type') == 'turn_context' and isinstance(payload.get('model'), str):
            model, model_timestamp = payload['model'], row.get('timestamp')
        # Completion for capture readiness includes aborts. A follow-up,
        # however, needs an explicit final answer AND successful turn end.
        if row.get('type') in ('response_item', 'compacted', 'turn_context') or kind in (
                'task_started', 'turn_started', 'turn_aborted', 'user_message', 'item_completed', 'error'):
            candidate = final = None
        if row.get('type') == 'event_msg':
            if kind in ('task_started', 'turn_started'):
                turn, completed, turn_users = payload.get('turn_id'), None, []
            elif kind in ('task_complete', 'turn_complete', 'turn_aborted'):
                if payload.get('turn_id') == turn:
                    if (turn and not completed and candidate and kind != 'turn_aborted'
                            and payload.get('last_agent_message', candidate['text']) == candidate['text']):
                        final = candidate['id']
                    completed = turn
                else:
                    final = None
                candidate = None
        item = message(row)
        if item and item['id'] in seen:
            if seen[item['id']] != item:
                raise ValueError('Codex message identity is ambiguous')
            continue
        if item:
            seen[item['id']] = dict(item)
            if (item['role'] == 'assistant' and payload.get('phase') == 'final_answer'
                    and turn and turn_users and not completed and payload.get('turn_id', turn) == turn
                    and clean(item['text']) == item['text'] and all(isinstance(block, dict)
                        and block.get('type') in ('output_text', 'text') for block in payload['content'])):
                candidate = item
            item['text'] = clean(item['text'])[:64000]
            messages.append(item)
            if item['role'] == 'user' and turn and payload.get('turn_id') == turn:
                turn_users.append(item['id'])
            if item['role'] == 'assistant':
                activity = {'id': item['id'], 'text': 'Assistant update: ' + item['text'][:180], 'timestamp': item['timestamp']}
        elif row.get('type') == 'response_item' and kind in ('function_call', 'custom_tool_call'):
            name = payload.get('name')
            if isinstance(name, str):
                activity = {'id': 'codex-tool-' + str(payload.get('id', 'unknown')), 'text': clean('Tool: ' + name)[:200], 'timestamp': row.get('timestamp')}
    anchors = [i for i, item in enumerate(messages) if item['role'] == 'user']
    if not anchors:
        anchors = list(range(len(messages)))
    protected = set(anchors[-20:])
    boundaries = ([0] if anchors and anchors[0] else []) + anchors + [len(messages)]
    selected, cutoff = [], datetime.now(timezone.utc) - timedelta(hours=24)
    for first, last in zip(boundaries, boundaries[1:]):
        group, fresh = messages[first:last], False
        for item in group:
            try:
                stamp = datetime.fromisoformat((item.get('timestamp') or '').replace('Z', '+00:00'))
                fresh = fresh or stamp.replace(tzinfo=stamp.tzinfo or timezone.utc) >= cutoff
            except (ValueError, OverflowError):
                pass
        if first in protected or fresh:
            selected.extend(group)
    return {'messages': selected, 'model': model, 'model_timestamp': model_timestamp,
            **({'final_response': final} if complete_tail and final else {}),
            'model_source': 'last-turn-context' if model else None, 'activity': activity,
            'bounded': bounded or len(selected) < len(messages), 'structured_messages': True,
            'turn': {'id': turn, 'complete': bool(turn and turn == completed), 'user_ids': turn_users},
            'notice': 'Saved Codex conversation; terminal delivery and execution remain separate.'}


def ready(query, agent, *, busy=False):
    """Best-effort process/terminal check, never a conversation/draft lock."""
    return verified(query, agent, ('idle', 'done', 'working', 'running') if busy else ('idle', 'done'))


def preview(query, agent):
    current = verified(query, agent)
    before = agent['session']
    # Visible reads never scroll or capture alternate-screen history. Recent
    # reads may need terminal interaction and fail while Codex is busy/blocked.
    # Use visible for every state: even a preflight idle state can change before
    # read, and a preview must never move the original terminal's viewport.
    # Herdr returns plain text here, not the JSON result of agent get.
    result = subprocess.run(['herdr', '--session', agent['server'], 'agent', 'read', agent['pane'],
                             '--source', 'visible', '--lines', str(PREVIEW_LINES), '--format', 'text'],
                            capture_output=True, timeout=8)
    if result.returncode:
        raise RuntimeError('Codex terminal preview unavailable')
    after, latest = binding(query, agent['server'], agent['pane'], agent['terminal'])
    if (after != before or latest.get('cwd') != current.get('cwd')
            or current.get('cwd') != agent.get('project')):
        raise ValueError('Codex terminal changed while reading')
    raw = result.stdout
    if not isinstance(raw, bytes):
        raise ValueError('Invalid Codex terminal preview')
    bounded = len(raw) > MAX_PREVIEW_BYTES
    # Keep a bounded tail, dropping a potentially split first line/UTF-8 sequence.
    if bounded:
        raw = raw[-MAX_PREVIEW_BYTES:]
        raw = raw.partition(b'\n')[2]
    return raw.decode('utf-8', errors='replace'), bounded
