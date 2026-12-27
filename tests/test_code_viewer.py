"""Synthetic private code exports only; no repository files are read."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('code_server', ROOT / 'server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
code = server.code_viewer


def source(**changes):
    item = dict(path='src/example.py', revision='a' * 40, language='python',
                text='one\ntwo\n', start_line=1, total_lines=2, complete=True, pr_number=42)
    item.update(changes)
    item['id'] = code.source_id(item)
    return item


def agent(**changes):
    item = dict(id='b' * 64, session='fixture-session', server='fixture', pane='p1',
                terminal='t1', project='/work/example', cli='claude')
    item.update(changes)
    return item


class CodeViewerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.inbox = self.root / 'inbox'
        self.inbox.mkdir(mode=0o700)
        self.project = self.inbox / 'example'
        self.project.mkdir(mode=0o700)
        self.path = self.project / 'code.json'
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps(dict(inbox=str(self.inbox), projects=[
            dict(root='/work/example', key='example', repository='github.com/example/project')])))
        self.config.chmod(0o600)
        self.mapping = server.connectors.ProjectPRs(self.config)
        self.store = code.Store(self.mapping)
        self.source = source()
        self.text = 'Review `src/example.py:2` before merging.'
        self.message = dict(id='answer-1', role='assistant', text=self.text, timestamp='2026-12-22',
                            response_status={})
        self.reference = dict(message_id='answer-1', text_sha256=hashlib.sha256(self.text.encode('utf-8')).hexdigest(),
                              label='src/example.py:2', line=2, source=self.source['id'])
        self.blob = dict(schema_version=1, repository='github.com/example/project',
                         sources=[self.source], references=[self.reference])
        self.publish()

    def publish(self, raw=None):
        temporary = self.project / 'next.json'
        temporary.write_bytes(json.dumps(self.blob).encode('utf-8') if raw is None else raw)
        temporary.chmod(0o600)
        os.replace(temporary, self.path)

    def snapshot(self, **changes):
        return self.store.snapshot(agent(**changes))

    def test_explicit_mapping_only_no_discovery_process_network_or_writes(self):
        original = self.path.read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No subprocess')), \
             patch.object(Path, 'glob', side_effect=AssertionError('No walk')):
            snapshot = self.snapshot()
            self.assertEqual(self.store.read_source(snapshot, self.source['id']), self.source)
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual(sorted(p.name for p in self.project.iterdir()), ['code.json'])
        with patch.object(code.os, 'open', side_effect=AssertionError('No source read')):
            self.assertFalse(code.Store(server.connectors.ProjectPRs()).snapshot(agent()).sources)
            self.assertFalse(self.snapshot(project='/work/unmapped').sources)
            self.assertFalse(self.snapshot(id='../path').sources)
        self.assertNotIn(str(self.inbox), snapshot.revision)

    def test_content_id_recipe_complete_record_and_no_mutation(self):
        record = dict(self.source)
        del record['id']
        expected = hashlib.sha256(json.dumps(record, ensure_ascii=True, sort_keys=True,
                                            separators=(',', ':'), allow_nan=False).encode('ascii')).hexdigest()
        self.assertEqual(expected, code.source_id(self.source))
        for key, value in [('text', 'changed\n'), ('path', 'src/other.py'), ('revision', 'b' * 40),
                           ('pr_number', 43), ('language', 'text'), ('complete', False),
                           ('start_line', 2), ('total_lines', 3)]:
            self.assertNotEqual(code.source_id(dict(self.source, **{key: value})), expected)
        snapshot = self.snapshot()
        returned = self.store.read_source(snapshot, expected)
        returned['text'] = 'client edit'
        self.assertEqual(self.store.read_source(snapshot, expected)['text'], self.source['text'])
        self.assertEqual(self.source['id'], expected)

    def test_missing_replaced_unsafe_exports_have_no_cached_fallback(self):
        snapshot = self.snapshot()
        self.assertTrue(self.store.is_current(snapshot))
        self.publish()  # Identical bytes but distinct export identity.
        self.assertNotEqual(snapshot.revision, self.snapshot().revision)
        self.assertIsNone(self.store.read_source(snapshot, self.source['id']))
        new = source(text='replacement\n', total_lines=1)
        self.blob.update(sources=[new], references=[])
        self.publish()
        self.assertIsNone(self.store.read_source(self.snapshot(), self.source['id']))
        self.path.unlink()
        self.assertFalse(self.snapshot().sources)
        self.assertIsNone(self.store.read_source(snapshot, self.source['id']))
        self.publish(b'{broken')
        self.assertFalse(self.snapshot().sources)
        self.assertIsNone(self.store.read_source(snapshot, self.source['id']))

    def test_private_modes_owner_hardlinks_symlinks_and_fifo(self):
        for path, unsafe, safe in [(self.inbox, 0o750, 0o700), (self.project, 0o755, 0o700),
                                   (self.path, 0o640, 0o600)]:
            path.chmod(unsafe)
            self.assertFalse(self.snapshot().sources)
            path.chmod(safe)
            self.assertTrue(self.snapshot().sources)
        with patch.object(code.os, 'getuid', return_value=os.getuid() + 1):
            self.assertFalse(self.snapshot().sources)
        linked = self.project / 'hardlink'
        os.link(self.path, linked)
        self.assertFalse(self.snapshot().sources)
        linked.unlink()
        actual = self.project / 'real.json'
        self.path.rename(actual)
        self.path.symlink_to(actual)
        self.assertFalse(self.snapshot().sources)
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        self.assertFalse(self.snapshot().sources, 'FIFO must fail without blocking')
        self.path.unlink()
        actual.rename(self.path)
        original_project = self.inbox / 'actual'
        self.project.rename(original_project)
        self.project.symlink_to(original_project, target_is_directory=True)
        self.assertFalse(self.snapshot().sources)
        self.project.unlink()
        original_project.rename(self.project)
        alias = self.root / 'alias'
        alias.symlink_to(self.inbox, target_is_directory=True)
        self.mapping.inbox = str(alias)
        self.assertFalse(self.snapshot().sources)
        self.mapping.inbox = str(alias / 'example' / '..')
        self.assertFalse(self.snapshot().sources)

    def test_symlink_ancestor_rejected_and_stable_read_and_project_recheck(self):
        alias = self.root / 'ancestor'
        alias.symlink_to(self.root, target_is_directory=True)
        self.mapping.inbox = str(alias / 'inbox')
        self.assertFalse(self.snapshot().sources)
        self.mapping.inbox = str(self.inbox)
        validate = code.validate_manifest
        def changed_file(data, repository):
            result = validate(data, repository)
            self.path.write_bytes(b'{}')
            return result
        with patch.object(code, 'validate_manifest', side_effect=changed_file):
            self.assertFalse(self.snapshot().sources)
        self.publish()
        def replaced_file(data, repository):
            result = validate(data, repository)
            self.publish()
            return result
        with patch.object(code, 'validate_manifest', side_effect=replaced_file):
            self.assertFalse(self.snapshot().sources)
        self.publish()
        def changed_directory(data, repository):
            result = validate(data, repository)
            self.project.chmod(0o750)
            return result
        with patch.object(code, 'validate_manifest', side_effect=changed_directory):
            self.assertFalse(self.snapshot().sources)
        self.project.chmod(0o700)
        self.assertTrue(self.snapshot().sources)

    def test_manifest_bounds_json_and_whole_export_validation(self):
        for raw in [b'[]', b'{}', b'\xff', b'\xef\xbb\xbf{}', b'{}\n{}',
                    b'{"schema_version":1,"schema_version":1}', b'{"value":NaN}',
                    b' ' * (code.MAX_MANIFEST + 1)]:
            with self.subTest(raw=raw[:60]):
                self.publish(raw)
                self.assertFalse(self.snapshot().sources)
        original = copy.deepcopy(self.blob)
        for key, value in [('schema_version', True), ('schema_version', 2), ('repository', 'github.com/other/project'),
                           ('sources', {}), ('sources', [self.source] * 33), ('references', {}),
                           ('references', [self.reference] * 129), ('extra', 'not allowed')]:
            self.blob = dict(original, **{key: value})
            self.publish()
            self.assertFalse(self.snapshot().sources, key)
        self.blob = copy.deepcopy(original)
        self.blob['sources'].append(dict(self.source, id='f' * 64))
        self.publish()
        self.assertFalse(self.snapshot().sources, 'One invalid record invalidates whole export')

    def test_source_validation_path_revision_language_text_limits_and_tampering(self):
        invalid = [('path', value) for value in ['', '/etc/passwd', '../file', 'a/../b', './x', 'a//b',
                   'a\\b', 'a?x', 'a#x', 'a:2', 'x\x00', 'x\t', 'x' * 513]]
        invalid += [('revision', value) for value in ['a' * 39, 'A' * 40, 'a' * 41, '../path', True]]
        invalid += [('language', value) for value in ['', 'a' * 33, 'c/../x', '<script>', None]]
        invalid += [('text', value) for value in ['x\x00', 'x\x1b', 'x\x7f', 'x\u0085', '\ud800',
                    'x' * (code.MAX_TEXT + 1), '\u00e9' * (code.MAX_TEXT // 2 + 1), '\n' * 20001]]
        invalid += [('start_line', value) for value in [0, True, -1, 1.5]]
        invalid += [('total_lines', value) for value in [0, 1, True, 3, -1]]
        invalid += [('complete', value) for value in [1, 'true', None]]
        invalid += [('pr_number', value) for value in [0, True, '42', 10000000000]]
        for key, value in invalid:
            with self.subTest(key=key, value=repr(value)[:80]):
                self.blob.update(sources=[source(**{key: value})], references=[])
                self.publish()
                self.assertFalse(self.snapshot().sources)
        self.blob.update(sources=[dict(self.source, text='edited')], references=[])
        self.publish()
        self.assertFalse(self.snapshot().sources)
        self.blob.update(sources=[dict(self.source, arbitrary='extra')], references=[])
        self.publish()
        self.assertFalse(self.snapshot().sources)

    def test_line_semantics_exact_text_partial_ranges_and_unicode(self):
        cases = [('', 0), ('\n', 1), ('a\n', 1), ('a\n\n', 2), ('a', 1),
                 ('a\rb', 1), ('a\r\nb\r\n', 2), ('a\u2028b', 1)]
        for text, count in cases:
            with self.subTest(text=text):
                item = source(text=text, total_lines=count)
                self.blob.update(sources=[item], references=[])
                self.publish()
                self.assertEqual(code.line_count(text), count)
                self.assertEqual(self.store.read_source(self.snapshot(), item['id'])['text'], text)
        item = source(text='eleven\ntwelve\n', complete=False, start_line=11, total_lines=30)
        self.blob.update(sources=[item], references=[])
        for line in [11, 12]:
            self.blob['references'] = [dict(self.reference, source=item['id'], line=line,
                                             label=item['path'] + ':' + str(line))]
            self.publish()
            self.assertTrue(self.snapshot().sources)
        for line in [10, 13, 30]:
            self.blob['references'] = [dict(self.reference, source=item['id'], line=line,
                                             label=item['path'] + ':' + str(line))]
            self.publish()
            self.assertFalse(self.snapshot().sources)
        for item in [source(complete=False, start_line=2, total_lines=2),
                     source(complete=True, start_line=2, total_lines=3),
                     source(text='', complete=False, start_line=1, total_lines=0),
                     source(text='', complete=False, start_line=1, total_lines=10),
                     source(text='', complete=False, start_line=11, total_lines=10)]:
            self.blob.update(sources=[item], references=[])
            self.publish()
            self.assertFalse(self.snapshot().sources)

    def test_exact_message_id_display_text_finality_and_literal_boundaries(self):
        snapshot = self.snapshot()
        original = copy.deepcopy(self.message)
        result = self.store.decorate_messages(snapshot, [self.message])
        self.assertEqual(result[0]['code_references'], [dict(label='src/example.py:2', line=2,
                         source=self.source['id'], path='src/example.py', revision='a' * 40)])
        self.assertEqual(self.message, original)
        result[0]['code_references'][0]['label'] = 'client edit'
        self.assertEqual(self.store.decorate_messages(snapshot, [self.message])[0]['code_references'][0]['label'], 'src/example.py:2')
        for changes in [dict(id='other'), dict(text=self.text + ' '), dict(role='user'), dict(kind='command'),
                        dict(response_status=None), dict(text=self.text.replace(':2', ':20'))]:
            self.assertNotIn('code_references', self.store.decorate_messages(snapshot, [dict(self.message, **changes)])[0])
        message = dict(self.message)
        del message['response_status']
        self.assertNotIn('code_references', self.store.decorate_messages(snapshot, [message])[0])
        for text, expected in [('src/example.py:2', True), ('(src/example.py:2).', True),
                               ('[src/example.py:2]', True), ('asrc/example.py:2', False),
                               ('/src/example.py:2', False), ('https://x/src/example.py:2', False),
                               ('src/example.py:20', False), ('src/example.py:2x', False),
                               ('src/example.py:2/other', False), ('src/example.py:2?x', False)]:
            self.assertEqual(code.Store._literal(text, self.reference['label']), expected, text)
        self.assertIsNone(self.store.read_source(snapshot, '../file'))
        self.assertIsNone(self.store.read_source(snapshot, 'a' * 64))
        self.assertFalse(code.Store(self.mapping).is_current(snapshot), 'Snapshots cannot cross stores')
        self.mapping.projects = [(Path('/work/elsewhere'), 'example', self.blob['repository'])]
        self.assertIsNone(self.store.read_source(snapshot, self.source['id']))
        self.assertNotIn('code_references', self.store.decorate_messages(snapshot, [self.message])[0])

    def test_reference_validation_exact_label_digest_and_delivered_source(self):
        for changes in [dict(label='renamed'), dict(line=True), dict(line=0), dict(line=3),
                        dict(source='f' * 64), dict(text_sha256='A' * 64), dict(message_id=''),
                        dict(extra='not allowed')]:
            self.blob['references'] = [dict(self.reference, **changes)]
            self.publish()
            self.assertFalse(self.snapshot().sources, changes)
        for changes in [dict(message_id='different'), dict(text_sha256='a' * 64)]:
            self.blob['references'] = [dict(self.reference, **changes)]
            self.publish()
            snapshot = self.snapshot()
            self.assertTrue(snapshot.sources)
            self.assertNotIn('code_references', self.store.decorate_messages(snapshot, [self.message])[0])

    def test_reference_label_cannot_choose_between_sources_or_revisions(self):
        older = source(revision='b' * 40)
        self.blob['sources'].append(older)
        self.blob['references'].append(dict(self.reference, source=older['id']))
        self.publish()
        self.assertFalse(self.snapshot().sources, 'One message literal must name one pinned source')
        self.blob['references'][1]['text_sha256'] = 'c' * 64
        self.publish()
        self.assertTrue(self.snapshot().sources, 'Different exact display text is a separate binding')
        self.blob['references'][1]['text_sha256'] = self.reference['text_sha256']
        self.blob['references'][1]['message_id'] = 'different-message'
        self.publish()
        self.assertTrue(self.snapshot().sources, 'Separate messages may refer to different revisions')

    def test_pr_metadata_exact_repository_number_head_no_text_and_copies(self):
        snapshot = self.snapshot()
        prs = dict(repository=self.blob['repository'], status='ok', items=[
            dict(number=42, head_sha='a' * 40), dict(number=43, head_sha='a' * 40),
            dict(number=42, head_sha='b' * 40), dict(number=42)])
        original = copy.deepcopy(prs)
        decorated = self.store.decorate_prs(snapshot, prs)
        self.assertEqual(prs, original)
        self.assertEqual(decorated['items'][0]['code_sources'], [{k: v for k, v in self.source.items()
                         if k not in ('text', 'pr_number')}])
        for row in decorated['items'][1:]:
            self.assertNotIn('code_sources', row)
        decorated['items'][0]['code_sources'][0]['path'] = 'client edit'
        self.assertEqual(self.store.decorate_prs(snapshot, prs)['items'][0]['code_sources'][0]['path'], self.source['path'])
        for changes in [dict(repository='github.com/other/project'), dict(status='unavailable')]:
            self.assertNotIn('code_sources', self.store.decorate_prs(snapshot, dict(prs, **changes))['items'][0])
        self.path.chmod(0o644)
        self.assertNotIn('code_sources', self.store.decorate_prs(snapshot, prs)['items'][0])
        self.assertIsNone(self.store.read_source(snapshot, self.source['id']))


class ProjectFilesTests(unittest.TestCase):
    """Only synthetic workspaces: no real project browsing or external calls."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / 'workspace'
        self.root.mkdir()
        self.live = agent(project=str(self.root))
        (self.root / 'src').mkdir()
        (self.root / 'src' / 'new file.py').write_bytes(b'one\r\ntwo\n')
        (self.root / 'empty.txt').write_bytes(b'')

    def read(self, path='', **kwargs):
        return code.read_project(self.live, path, **kwargs)

    def error(self, path, statuses=(403, 404, 415), **kwargs):
        with self.assertRaises(code.ProjectFileError) as raised:
            self.read(path, **kwargs)
        self.assertIn(raised.exception.status, statuses)
        self.assertNotIn(str(self.base), str(raised.exception))
        return raised.exception.status

    def test_directory_and_unreferenced_complete_file_digest_and_empty(self):
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('No subprocess')):
            self.assertEqual(self.read(), dict(kind='directory', path='', entries=[
                dict(name='src', path='src', kind='directory'),
                dict(name='empty.txt', path='empty.txt', kind='file')], truncated=False))
            item = self.read('src/new file.py')
        self.assertEqual(item, dict(kind='file', path='src/new file.py', language='python',
            text='one\r\ntwo\n', start_line=1, total_lines=2, complete=True,
            sha256=hashlib.sha256(b'one\r\ntwo\n').hexdigest()))
        self.assertNotIn('revision', item)
        self.assertEqual(self.read('empty.txt')['total_lines'], 0)
        self.assertEqual(self.read('empty.txt')['sha256'], hashlib.sha256(b'').hexdigest())
        (self.root / 'empty.txt').unlink()
        self.error('empty.txt', (404,))

    def test_exact_query_and_relative_name_bounds(self):
        identity = self.live['id']
        self.assertEqual(code.project_parameters('path=src%2Fnew%20file.py&thread=' + identity),
                         (identity, 'src/new file.py'))
        self.assertEqual(code.project_parameters('thread=' + identity + '&path='), (identity, ''))
        for tail in ['&path=../x', '&path=%2Fetc%2Fpasswd', '&path=src%5Cx', '&path=src%00x',
                     '&path=%252e%252e%252fx', '&path=%ZZ', '&path=%FF', '&path=src//x',
                     '&path=src/./x', '&path=src/../x', '&path=x#fragment', '&path=x?',
                     '&path=' + 'a' * 129, '&path=' + '/'.join(['a'] * 33),
                     '&path=' + '/'.join(['a' * 127] * 5), '&path=a%0Ax', '&path=a%7Fx',
                     '&path=foo&root=x', '&path=foo&path=bar', '&path=foo&thread=' + identity]:
            with self.subTest(tail=tail), self.assertRaises(code.ProjectFileError) as raised:
                code.project_parameters('thread=' + identity + tail)
            self.assertEqual(raised.exception.status, 400)
        for query in ['thread=' + identity, 'thread=' + identity + '&%70ath=x',
                      'thread=' + 'A' * 64 + '&path=', 'thread=%61' + identity[1:] + '&path=']:
            with self.assertRaises(code.ProjectFileError):
                code.project_parameters(query)

    def test_sensitive_roots_names_suffixes_and_runtime_paths_omitted(self):
        blocked = ['.env', 'env.prod.bak', 'client_secret.json.old', 'api-key.txt',
                   'settings.local.json', 'appSettings.json', 'directory.json.bak',
                   'credentials-backup.txt', 'id_ed25519.pub', 'serviceAccount.json',
                   'server.pem.old', 'dump.sqlite3-wal', 'events.jsonl.gz', 'trace.log.old',
                   'session-data.txt', 'token-cache.txt', 'people.json']
        for name in blocked:
            (self.root / name).write_text('synthetic private text')
            self.error(name, (400, 403))
        for name in ['node_modules', 'build-debug', 'cache', '.git', 'secrets', 'logs']:
            directory = self.root / name
            directory.mkdir()
            (directory / 'visible.py').write_text('synthetic')
            self.error(name + '/visible.py', (400, 403))
        selected = self.read()
        self.assertTrue(selected['truncated'])
        self.assertEqual({item['name'] for item in selected['entries']}, {'src', 'empty.txt'})
        for name in ['secrets', '.ssh', 'node_modules', 'state']:
            self.live['project'] = str(self.root / name)
            self.error('', (403,))
        self.live['project'] = str(self.root)
        custom = self.root / 'ordinary'
        custom.mkdir()
        (custom / 'visible.py').write_text('synthetic')
        self.error('ordinary/visible.py', (403,), protected=[custom])
        self.assertNotIn('ordinary', [e['name'] for e in self.read(protected=[custom])['entries']])
        self.live['project'] = str(custom)
        self.error('', (403,), protected=[custom])
        for root in ['/', '/etc', str(Path.home())]:
            self.live['project'] = root
            self.error('', (403,))

    def test_sibling_activity_during_open_and_read_does_not_invalidate_project(self):
        original_open, original_read = os.open, code._project_file
        def opening(name, *args, **kwargs):
            if name == self.base.name and args[0] & os.O_DIRECTORY:
                (self.base / 'other-workspace').mkdir()
            return original_open(name, *args, **kwargs)
        with patch.object(code.os, 'open', side_effect=opening):
            self.assertEqual(self.read('empty.txt')['text'], '')
        self.assertTrue((self.base / 'other-workspace').is_dir())

        def reading(*args, **kwargs):
            data = original_read(*args, **kwargs)
            (self.base / 'other-workspace').rmdir()
            return data
        with patch.object(code, '_project_file', side_effect=reading):
            self.assertEqual(self.read('src/new file.py')['text'], 'one\r\ntwo\n')
        self.assertFalse((self.base / 'other-workspace').exists())

    def test_root_alias_accepted_but_symlink_requests_and_hardlinks_blocked(self):
        alias = self.base / 'alias'
        alias.symlink_to(self.base, target_is_directory=True)
        self.live['project'] = str(alias / 'workspace')
        self.assertEqual(self.read('empty.txt')['text'], '')
        for name, target in [('internal.py', self.root / 'empty.txt'),
                             ('escape.py', self.base / 'outside.py'),
                             ('aliasdir', self.root / 'src')]:
            (self.root / name).symlink_to(target)
            self.error(name, (403,))
        self.error('aliasdir/new file.py')
        os.link(self.root / 'empty.txt', self.root / 'linked.txt')
        self.error('linked.txt', (403,))
        self.error('empty.txt', (403,))
        self.assertEqual(self.read()['entries'], [dict(name='src', path='src', kind='directory')])
        private = self.base / 'private'
        private.mkdir()
        other = self.base / 'other'
        other.symlink_to(private, target_is_directory=True)
        self.live['project'] = str(other)
        self.error('', (403,))

    def test_binary_control_text_size_line_and_read_budgets(self):
        target = self.root / 'sample.txt'
        for data in [b'\x00text', b'\xff', b'escape\x1b[0m', b'\x7f', '\u0085'.encode(),
                     '\u202e'.encode(), b'x' * (code.MAX_TEXT + 1), b'\n' * (code.MAX_LINES + 1)]:
            target.write_bytes(data)
            self.error('sample.txt', (415,))
        target.write_bytes(b'x' * code.MAX_TEXT)
        original = code.os.read
        lengths = []
        inode = target.stat().st_ino
        def counted(fd, size):
            data = original(fd, size)
            if os.fstat(fd).st_ino == inode:
                lengths.append(len(data))
            return data
        with patch.object(code.os, 'read', side_effect=counted):
            self.assertEqual(len(self.read('sample.txt')['text']), code.MAX_TEXT)
        self.assertLessEqual(sum(lengths), code.MAX_TEXT + 1)
        target.write_bytes(b'\n' * code.MAX_LINES)
        self.assertEqual(self.read('sample.txt')['total_lines'], code.MAX_LINES)
        with patch.object(code, 'PROJECT_RESPONSE_BYTES', 100):
            self.error('sample.txt', (415,))
        fifo = self.root / 'pipe'
        os.mkfifo(fifo)
        self.error('pipe', (415,))
        import socket
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(self.root / 'socket'))
        self.error('socket', (415,))

    def test_listing_scan_entries_names_response_budget_and_omissions(self):
        for index in range(510):
            (self.root / ('item%04d.txt' % index)).write_text('')
        result = self.read()
        self.assertEqual(len(result['entries']), code.PROJECT_LIST_ENTRIES)
        self.assertTrue(result['truncated'])
        with patch.object(code, 'PROJECT_SCAN_ENTRIES', 3):
            result = self.read()
            self.assertLessEqual(len(result['entries']), 3)
            self.assertTrue(result['truncated'])
        with patch.object(code, 'PROJECT_NAME_BYTES', 2):
            self.assertTrue(self.read()['truncated'])
        with patch.object(code, 'PROJECT_RESPONSE_BYTES', 50):
            self.error('', (415,))

    def test_changes_root_swap_rename_alias_swap_and_mount_identity_fail_closed(self):
        original = code._project_file
        def replaced(fd, path):
            result = original(fd, path)
            target = self.root / path
            target.rename(target.with_name('saved.txt'))
            target.write_text('replacement')
            return result
        with patch.object(code, '_project_file', side_effect=replaced):
            self.error('empty.txt', (404,))
        def swapped(fd, path):
            result = original(fd, path)
            self.root.rename(self.base / 'moved')
            self.root.mkdir()
            return result
        with patch.object(code, '_project_file', side_effect=swapped):
            self.error('empty.txt', (404,))
        self.root.rmdir()
        (self.base / 'moved').rename(self.root)
        alias = self.base / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        self.live['project'] = str(alias)
        def alias_swap(fd, path):
            result = original(fd, path)
            alias.unlink()
            alias.symlink_to(self.root, target_is_directory=True)
            return result
        with patch.object(code, '_project_file', side_effect=alias_swap):
            self.error('empty.txt', (404,))
        self.live['project'] = str(self.root)
        mount = code._mount_identity
        inode = (self.root / 'empty.txt').stat().st_ino
        with patch.object(code, '_mount_identity', side_effect=lambda fd: mount(fd) +
                          (1 if os.fstat(fd).st_ino == inode else 0)):
            self.error('empty.txt', (403,))
        with patch.object(code, '_mount_identity', side_effect=code.ProjectFileError(404)):
            self.error('', (404,))

    def test_missing_descriptor_platform_support_fails_closed(self):
        flag = code.os.O_PATH
        del code.os.O_PATH
        try:
            self.error('', (404,))
        finally:
            code.os.O_PATH = flag

    def test_final_path_mount_revalidation_detects_same_inode_rebinding(self):
        original_file, original_mount = code._project_file, code._mount_identity
        finished = False
        inode = (self.root / 'empty.txt').stat().st_ino
        def file_read(fd, path):
            nonlocal finished
            result = original_file(fd, path)
            finished = True
            return result
        def rebound_mount(fd):
            import fcntl
            value = original_mount(fd)
            # A new final pathname descriptor sees a bind-mount identity even
            # when stat inode/device are unchanged; the pinned file fd does not.
            if finished and os.fstat(fd).st_ino == inode and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH:
                return value + 1
            return value
        with patch.object(code, '_project_file', side_effect=file_read), \
             patch.object(code, '_mount_identity', side_effect=rebound_mount):
            self.error('empty.txt', (404,))

    def test_requested_symlink_type_swap_at_open_and_mutation_during_read(self):
        original_open, original_read = code.os.open, code.os.read
        target = self.root / 'empty.txt'
        def raced_open(path, flags, *args, **kwargs):
            if path == 'empty.txt' and kwargs.get('dir_fd') is not None:
                target.unlink()
                target.symlink_to(self.base / 'outside')
            return original_open(path, flags, *args, **kwargs)
        with patch.object(code.os, 'open', side_effect=raced_open):
            self.error('empty.txt', (403, 404))
        target.unlink()
        target.write_text('before')
        inode = target.stat().st_ino
        def raced_read(fd, size):
            data = original_read(fd, size)
            if os.fstat(fd).st_ino == inode:
                target.write_text('after!')
            return data
        with patch.object(code.os, 'read', side_effect=raced_read):
            self.error('empty.txt', (404,))


if __name__ == '__main__':
    unittest.main()
