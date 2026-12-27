#!/usr/bin/env python3
"""Explicit, standalone producer for a private Harken code.json handoff.

Usage: python export_code.py --repo-dir /local/repo --repository host/owner/repo
           --revision FULL_COMMIT --path src/example.py [--path another/file]
           [--pr-number 123] [--message-id ID --message-text-file /saved/text]

Stdout contains only JSON, never working-tree contents or diagnostics. The caller
must review the selected files and atomically publish stdout as code.json through
its existing private inbox handoff (private directories and a mode-0600 file).
This helper never provisions an inbox, publishes, scans sessions, or runs itself.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import unicodedata

MAX_TEXT, MAX_LINES, MAX_MANIFEST = 256 * 1024, 20000, 2 * 1024 * 1024
LANGUAGES = {
    'py': 'python', 'c': 'c', 'h': 'c', 'cc': 'cpp', 'cpp': 'cpp', 'hpp': 'cpp',
    'cxx': 'cpp', 'js': 'javascript', 'jsx': 'javascript', 'mjs': 'javascript',
    'ts': 'typescript', 'tsx': 'typescript', 'sh': 'bash', 'bash': 'bash',
    'json': 'json', 'yaml': 'yaml', 'yml': 'yaml', 'md': 'markdown',
    'markdown': 'markdown', 'diff': 'diff', 'patch': 'diff', 'rs': 'rust',
    'go': 'go', 'java': 'java', 'css': 'css', 'xml': 'xml', 'sql': 'sql',
}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('ascii')


def valid_text(text, limit, multiline=False):
    return (len(text.encode('utf-8')) <= limit and not any(
        unicodedata.category(c).startswith('C') and
        (not multiline or c not in '\t\r\n') for c in text))


def valid_path(path):
    return (bool(path) and valid_text(path, 512) and not path.startswith('-')
            and not any(c in path for c in '\\:?#')
            and all(p not in ('', '.', '..') for p in path.split('/'))
            and not any(c.isspace() and c != ' ' for c in path))


class Git:
    """Only local, read-only builtins; bounded output, no shell or lazy fetch."""
    def __init__(self, directory):
        self.directory = Path(directory).resolve(strict=True)
        if not self.directory.is_dir():
            raise ValueError('repo-dir must be a repository directory')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1',
                        GIT_NO_LAZY_FETCH='1', GIT_LITERAL_PATHSPECS='1',
                        GIT_OPTIONAL_LOCKS='0')
        bare = self.read('rev-parse', '--is-bare-repository').strip() == b'true'
        root = self.read('rev-parse', '--absolute-git-dir' if bare else '--show-toplevel')
        if Path(os.fsdecode(root.rstrip(b'\n'))).resolve() != self.directory:
            raise ValueError('repo-dir must name the repository root')
        # Older Git versions lack GIT_NO_LAZY_FETCH: reject partial repositories.
        partial = self.read('config', '--get-regexp',
                            r'^(extensions\.partialclone|remote\..*\.promisor)$',
                            missing_ok=True)
        if partial:
            raise ValueError('Partial repositories are not supported; no fetching is allowed')

    def read(self, *args, limit=4096, missing_ok=False):
        command = ['git', '--no-pager', '-c', 'protocol.allow=never', *args]
        with subprocess.Popen(command, cwd=self.directory, env=self.env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            timer = threading.Timer(10, process.kill)
            timer.daemon = True
            timer.start()
            try:
                output = process.stdout.read(limit + 1)
                if len(output) > limit:
                    raise ValueError('Git output exceeds its size limit')
                code = process.wait(timeout=10)
                if code and not (missing_ok and code == 1):
                    raise ValueError('Git object read failed')
                return output
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
                process.wait()


def message_text(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MANIFEST:
            raise ValueError('Message text must be a bounded regular UTF-8 file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(MAX_MANIFEST + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_MANIFEST:
        raise ValueError('Message text exceeds its size limit')
    return data.decode('utf-8')


def export(repo_dir, repository, revision, paths, pr_number=None,
           message_id=None, message_text_file=None):
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?/[a-z0-9_.-]+/[a-z0-9_.-]+', repository):
        raise ValueError('repository must be canonical lowercase host/owner/repo')
    if any(p in ('.', '..') for p in repository.split('/')) or repository.endswith('.git'):
        raise ValueError('repository must omit .git and dot segments')
    if not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', revision):
        raise ValueError('revision must be a full lowercase commit ID')
    if not 1 <= len(paths) <= 32 or len(set(paths)) != len(paths) or not all(map(valid_path, paths)):
        raise ValueError('Supply 1-32 distinct normalized relative paths')
    if pr_number is not None and not 1 <= pr_number <= 9999999999:
        raise ValueError('Invalid PR number')
    if (message_id is None) != (message_text_file is None):
        raise ValueError('message-id and message-text-file must be supplied together')
    if message_id is not None and (not message_id or not valid_text(message_id, 256)):
        raise ValueError('Invalid message ID')
    git = Git(repo_dir)
    if git.read('cat-file', '-t', revision).strip() != b'commit':
        raise ValueError('revision must identify a commit object, not a tag, tree, or blob')
    sources = []
    for path in paths:
        entry = git.read('ls-tree', '-z', '--full-tree', revision, '--', path)
        header, separator, name = entry.partition(b'\t')
        metadata = header.split()
        if (not separator or name != path.encode('utf-8') + b'\0' or len(metadata) != 3
                or metadata[0] not in (b'100644', b'100755') or metadata[1] != b'blob'
                or not re.fullmatch(rb'(?:[a-f0-9]{40}|[a-f0-9]{64})', metadata[2])):
            raise ValueError('Selected path must be a regular file at the pinned commit')
        oid = metadata[2].decode('ascii')
        size = int(git.read('cat-file', '-s', oid, limit=32).strip())
        if not 0 <= size <= MAX_TEXT:
            raise ValueError('Source text exceeds 256 KiB')
        data = git.read('cat-file', '-p', oid, limit=size)
        if len(data) != size:
            raise ValueError('Git blob size changed')
        text = data.decode('utf-8')
        lines = text.count('\n') + int(bool(text) and not text.endswith('\n'))
        if not valid_text(text, MAX_TEXT, multiline=True) or lines > MAX_LINES:
            raise ValueError('Source must be UTF-8 text without controls, with at most 20000 lines')
        source = dict(path=path, revision=revision, language=LANGUAGES.get(
            Path(path).suffix.lower().lstrip('.'), 'plaintext'), text=text,
            start_line=1, total_lines=lines, complete=True)
        if pr_number is not None:
            source['pr_number'] = pr_number
        source['id'] = hashlib.sha256(canonical(source)).hexdigest()
        sources.append(source)
    references = []
    if message_id is not None:
        text = message_text(message_text_file)
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        for source in sources:
            pattern = r'(?:^|[\s`\'"(\[{])(' + re.escape(source['path']) + r':([1-9][0-9]{0,4}))(?=$|[\s`\'")\]},;.!])'
            seen = set()
            for match in re.finditer(pattern, text):
                line = int(match[2])
                if line <= source['total_lines'] and line not in seen:
                    seen.add(line)
                    references.append(dict(message_id=message_id, text_sha256=digest,
                                           label=match[1], line=line, source=source['id']))
                    if len(references) > 128:
                        raise ValueError('More than 128 eligible references')
    result = canonical(dict(schema_version=1, repository=repository,
                            sources=sources, references=references)) + b'\n'
    if len(result) > MAX_MANIFEST:
        raise ValueError('Manifest exceeds 2 MiB')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo-dir', required=True)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--path', dest='paths', action='append', required=True)
    parser.add_argument('--pr-number', type=int)
    parser.add_argument('--message-id')
    parser.add_argument('--message-text-file')
    args = parser.parse_args()
    try:
        result = export(**vars(args))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, 'export_code: ' + str(error).encode('ascii', 'backslashreplace').decode('ascii') + '\n')
    sys.stdout.buffer.write(result)


if __name__ == '__main__':
    main()
