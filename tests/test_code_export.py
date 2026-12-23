"""Standalone producer tests; every Git repository is synthetic and scratch-only."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'export_code.py'
SPEC = importlib.util.spec_from_file_location('standalone_code_export', SCRIPT)
producer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(producer)


@unittest.skipUnless(shutil.which('git'), 'Git required')
class ExportCodeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='harken-code-export-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'synthetic-repo'
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME='Example', GIT_COMMITTER_NAME='Example',
                        GIT_AUTHOR_EMAIL='example@example.invalid',
                        GIT_COMMITTER_EMAIL='example@example.invalid',
                        GIT_AUTHOR_DATE='2001-01-01T00:00:00+0000',
                        GIT_COMMITTER_DATE='2001-01-01T00:00:00+0000')
        self.git('init', '--quiet')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.hooksPath', str(self.base / 'no-hooks'))
        self.revision = self.commit({'src/a.py': b'first\nsecond\n',
                                     'data.unknown': b'plain text\n'})

    def git(self, *args, data=None):
        return subprocess.run(['git', *args], cwd=self.repo, env=self.env,
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=True, timeout=10).stdout.decode('ascii').strip()

    def commit(self, files):
        for name, data in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.git('add', '--all')
        self.git('commit', '--quiet', '-m', 'Synthetic fixture')
        return self.git('rev-parse', 'HEAD')

    def export(self, **changes):
        arguments = dict(repo_dir=self.repo, repository='example.invalid/owner/repo',
                         revision=self.revision, paths=['src/a.py'])
        arguments.update(changes)
        return json.loads(producer.export(**arguments))

    def cli(self, *extra):
        return subprocess.run([sys.executable, '-B', '-I', str(SCRIPT),
                               '--repo-dir', str(self.repo), '--repository',
                               'example.invalid/owner/repo', '--revision',
                               self.revision, '--path', 'src/a.py', *extra],
                              env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=30)

    def test_pinned_commit_not_dirty_working_tree(self):
        self.commit({'src/a.py': b'new committed text\n'})
        (self.repo / 'src/a.py').write_bytes(b'dirty uncommitted text\n')
        source = self.export()['sources'][0]
        self.assertEqual(source['text'], 'first\nsecond\n')
        self.assertEqual(source['revision'], self.revision)
        self.assertEqual(source['language'], 'python')
        self.assertEqual(source['start_line'], 1)
        self.assertEqual(source['total_lines'], 2)
        self.assertIs(source['complete'], True)
        self.assertEqual(self.export()['references'], [])

    def test_exact_contract_and_deterministic_ids(self):
        one = self.export(pr_number=42)
        self.assertEqual(set(one), {'schema_version', 'repository', 'sources', 'references'})
        self.assertEqual(one['schema_version'], 1)
        source = dict(one['sources'][0])
        identity = source.pop('id')
        self.assertEqual(set(source), {'path', 'revision', 'language', 'text', 'start_line',
                                       'total_lines', 'complete', 'pr_number'})
        canonical = json.dumps(source, ensure_ascii=True, sort_keys=True,
                               separators=(',', ':'), allow_nan=False).encode('ascii')
        self.assertEqual(identity, hashlib.sha256(canonical).hexdigest())
        self.assertEqual(one, self.export(pr_number=42))
        self.assertNotEqual(identity, self.export()['sources'][0]['id'])

    def test_unknown_language_and_exact_literal_pathspec(self):
        revision = self.commit({'[literal]*.odd': b'literal\n', 'l.odd': b'other\n',
                                'with space.rs': b'fn main() {}\n'})
        result = self.export(revision=revision, paths=['[literal]*.odd', 'with space.rs'])
        self.assertEqual(result['sources'][0]['text'], 'literal\n')
        self.assertEqual(result['sources'][0]['language'], 'plaintext')
        self.assertEqual(result['sources'][1]['language'], 'rust')
        self.assertEqual(self.export(paths=['data.unknown'])['sources'][0]['language'], 'plaintext')

    def test_paths_reject_traversal_options_and_ambiguous_forms(self):
        for path in ('', '/src/a.py', '../a.py', 'src/../a.py', './src/a.py',
                     'src//a.py', 'src/./a.py', 'src/a.py/', 'src\\a.py',
                     'src/a.py:1', 'src/a.py?x', 'src/a.py#x', '-option',
                     'src/\x00a.py', 'src/\na.py', 'src/\ta.py', 'a' * 513):
            with self.subTest(path=repr(path)), self.assertRaises(ValueError):
                self.export(paths=[path])
        for paths in ([], ['src/a.py'] * 2, ['file' + str(i) for i in range(33)],
                      ['missing.py'], ['src']):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.export(paths=paths)

    def test_symlink_and_submodule_sources_are_rejected(self):
        (self.repo / 'link.py').symlink_to('src/a.py')
        self.git('add', 'link.py')
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.revision + ',submodule')
        self.git('commit', '--quiet', '-m', 'Synthetic link and gitlink')
        revision = self.git('rev-parse', 'HEAD')
        for path in ('link.py', 'link.py/anything', 'submodule', 'submodule/src/a.py'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.export(revision=revision, paths=[path])

    def test_binary_controls_invalid_utf8_and_size_limits(self):
        fixtures = {'nul': b'x\0y', 'control': b'\x1b[31m', 'invalid': b'\xff',
                    'unicode_control': 'x\u200by'.encode('utf-8'),
                    'oversize': b'x' * (producer.MAX_TEXT + 1),
                    'too_many_lines': b'\n' * (producer.MAX_LINES + 1)}
        revision = self.commit(fixtures)
        for name in fixtures:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.export(revision=revision, paths=[name])

    def test_empty_crlf_unicode_and_boundary_limits(self):
        revision = self.commit({'empty': b'', 'crlf': b'a\r\nb\t\r\n',
                                'unicode': 'a\u2028b\nc'.encode('utf-8'),
                                'maxbytes': b'x' * producer.MAX_TEXT,
                                'maxlines': b'\n' * producer.MAX_LINES})
        result = self.export(revision=revision, paths=['empty', 'crlf', 'unicode',
                                                     'maxbytes', 'maxlines'])
        self.assertEqual([s['total_lines'] for s in result['sources']], [0, 2, 2, 1, 20000])
        self.assertEqual(result['sources'][1]['text'], 'a\r\nb\t\r\n')
        self.assertEqual(result['sources'][2]['text'], 'a\u2028b\nc')

    def test_noncommits_symbolic_and_uppercase_revisions_rejected(self):
        self.git('tag', '-a', 'synthetic-tag', '-m', 'Annotated fixture')
        for revision in ('HEAD', self.revision[:12], self.revision.upper(), '0' * 40,
                         self.git('rev-parse', 'HEAD^{tree}'),
                         self.git('rev-parse', 'HEAD:src/a.py'),
                         self.git('rev-parse', 'synthetic-tag')):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                self.export(revision=revision)

    def test_repository_and_pr_validation(self):
        for repository in ('https://example.invalid/owner/repo', 'Example.invalid/owner/repo',
                           'example.invalid/owner/repo.git', 'example.invalid/../repo',
                           'example.invalid/owner/repo/extra', 'example.invalid/owner/repo?x'):
            with self.subTest(repository=repository), self.assertRaises(ValueError):
                self.export(repository=repository)
        for number in (0, -1, 10000000000):
            with self.subTest(number=number), self.assertRaises(ValueError):
                self.export(pr_number=number)
        with self.assertRaises(ValueError):
            self.export(repo_dir=self.repo / 'src')

    def test_only_exact_explicit_saved_message_references(self):
        text = ('`src/a.py:1` and (src/a.py:2). src/a.py:1\n'
                'https://example.invalid/src/a.py:1 other/src/a.py:1 '
                'src/a.py:10 src/a.py:01 src/a.py:1abc src/a.py:1:2 '
                'src/a.py:0 src/a.py:3 src/a.py:2/path src/a.py:2#fragment')
        saved = self.base / 'saved-message.txt'
        saved.write_bytes(text.encode('utf-8'))
        result = self.export(message_id='assistant-message-7', message_text_file=saved)
        refs = result['references']
        self.assertEqual([r['label'] for r in refs], ['src/a.py:1', 'src/a.py:2'])
        for ref in refs:
            self.assertEqual(set(ref), {'message_id', 'text_sha256', 'label', 'line', 'source'})
            self.assertEqual(ref['message_id'], 'assistant-message-7')
            self.assertEqual(ref['text_sha256'], hashlib.sha256(text.encode('utf-8')).hexdigest())
            self.assertEqual(ref['source'], result['sources'][0]['id'])

    def test_message_arguments_file_safety_and_reference_limit(self):
        saved = self.base / 'saved-message.txt'
        saved.write_bytes(b'src/a.py:1')
        for changes in (dict(message_id='m'), dict(message_text_file=saved),
                        dict(message_id='', message_text_file=saved),
                        dict(message_id='bad\n', message_text_file=saved)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.export(**changes)
        link = self.base / 'message-link'
        link.symlink_to(saved)
        with self.assertRaises(OSError):
            self.export(message_id='m', message_text_file=link)
        with self.assertRaises(ValueError):
            self.export(message_id='m', message_text_file=self.base)
        revision = self.commit({'many.py': b'line\n' * 129})
        saved.write_text(' '.join('many.py:' + str(i) for i in range(1, 130)), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.export(revision=revision, paths=['many.py'], message_id='m', message_text_file=saved)

    def test_manifest_ascii_encoded_size_limit(self):
        payload = '\u20ac'.encode('utf-8') * (producer.MAX_TEXT // 3)
        revision = self.commit({str(i): payload for i in range(4)})
        with self.assertRaises(ValueError):
            self.export(revision=revision, paths=['0', '1', '2', '3'])

    def test_git_output_bounded_and_partial_repos_fail_closed(self):
        git = producer.Git(self.repo)
        with self.assertRaises(ValueError):
            git.read('cat-file', '-p', self.revision, limit=1)
        self.git('config', 'remote.origin.promisor', 'true')
        with self.assertRaises(ValueError):
            self.export()

    def test_no_hooks_filters_replacements_or_ambient_git_overrides(self):
        marker = self.base / 'unexpected-execution'
        self.git('config', 'filter.fixture.smudge', 'touch ' + str(marker))
        self.commit({'.gitattributes': b'*.py filter=fixture\n',
                     'src/a.py': b'replacement text\n'})
        self.git('replace', self.revision, self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.export()['sources'][0]['text'], 'first\nsecond\n')
        env = dict(self.env, GIT_DIR=str(self.base / 'not-a-repository'),
                   GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.bare', GIT_CONFIG_VALUE_0='true')
        result = subprocess.run([sys.executable, '-B', '-I', str(SCRIPT),
                                 '--repo-dir', str(self.repo), '--repository',
                                 'example.invalid/owner/repo', '--revision', self.revision,
                                 '--path', 'src/a.py'], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['sources'][0]['text'], 'first\nsecond\n')
        self.assertFalse(marker.exists())

    def test_cli_json_only_and_failures_do_not_emit_partial_exports(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), self.export())
        self.assertEqual(result.stderr, b'')
        result = self.cli('--path=../private')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b'')
        self.assertTrue(result.stderr.startswith(b'export_code:'))


if __name__ == '__main__':
    unittest.main()
