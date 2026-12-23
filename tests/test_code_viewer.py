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


if __name__ == '__main__':
    unittest.main()
